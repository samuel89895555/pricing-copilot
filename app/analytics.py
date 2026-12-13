"""
分析工具。所有数字都在这里用 SQL 和 Python 算出来,
模型只负责把结果讲成人话, 不负责算数。

每个函数返回一个 dict, 里面带 evidence (用过的查询和数据范围),
方便在回答里标明来源。
"""

import statistics
from dataclasses import dataclass

from . import db
from .auth import User

# ---------- 规则阈值 (真实项目里应该和业务一起定) ----------
THRESHOLDS = {
    "large_price_change": 0.20,   # 价格变动超过 20%
    "cost_not_passed_on": 0.05,   # 成本涨超 5% 而价格没动
    "country_corridor": 0.15,     # 偏离各国中位数超过 15%
}

TIER_MIN_MARGIN = {
    "Genuine": 0.14,
    "A-brand": 0.20,
    "Third party": 0.24,
    "Own brand": 0.28,
}


@dataclass
class ToolResult:
    tool: str
    title: str
    rows: list
    summary: dict
    evidence: list          # [{"type": "query"/"doc", "ref": ..., "detail": ...}]
    note: str = ""

    def to_dict(self):
        return {
            "tool": self.tool,
            "title": self.title,
            "rows": self.rows,
            "summary": self.summary,
            "evidence": self.evidence,
            "note": self.note,
        }


# ------------------------------------------------------------------
# 1. 毛利分解 (margin bridge)
# ------------------------------------------------------------------

MARGIN_SQL = """
SELECT p.sku, pr.name, pr.category, pr.tier, p.country,
       p.net_price, p.unit_cost, p.qty
FROM pricing p
JOIN products pr ON pr.sku = p.sku
WHERE {country_filter} AND p.month = ?
  AND (? = '' OR pr.category = ?)
"""


def margin_bridge(user: User, countries: list[str], category: str | None,
                  month_from: str, month_to: str) -> ToolResult:
    """
    把两个月之间的毛利变化拆成 价格 / 成本 / 量与结构 三部分。

        价格效应   = Σ q1 * (p1 - p0)
        成本效应   = Σ q1 * (c0 - c1)
        量结构效应 = Σ (q1 - q0) * (p0 - c0)

    三项相加等于两期毛利之差 (只统计两期都有的 SKU)。
    新增和消失的 SKU 单独列出。
    """
    cat = category or ""
    base = {(r["sku"], r["country"]): r
            for r in db.run(user, MARGIN_SQL, (month_from, cat, cat), countries)}
    curr = {(r["sku"], r["country"]): r
            for r in db.run(user, MARGIN_SQL, (month_to, cat, cat), countries)}

    if not base or not curr:
        return ToolResult("margin_bridge", "毛利分解", [], {},
                          [], note="这个范围没有数据。")

    both = set(base) & set(curr)
    new_keys = set(curr) - set(base)
    lost_keys = set(base) - set(curr)

    price_eff = cost_eff = volmix_eff = 0.0
    gm0 = gm1 = rev0 = rev1 = 0.0
    per_sku = []

    for k in both:
        b, c = base[k], curr[k]
        p0, c0, q0 = b["net_price"], b["unit_cost"], b["qty"]
        p1, c1, q1 = c["net_price"], c["unit_cost"], c["qty"]

        pe = q1 * (p1 - p0)
        ce = q1 * (c0 - c1)
        ve = (q1 - q0) * (p0 - c0)

        price_eff += pe
        cost_eff += ce
        volmix_eff += ve
        gm0 += q0 * (p0 - c0)
        gm1 += q1 * (p1 - c1)
        rev0 += q0 * p0
        rev1 += q1 * p1

        per_sku.append({
            "sku": k[0], "country": k[1], "name": c["name"],
            "price_effect": round(pe, 2),
            "cost_effect": round(ce, 2),
            "volmix_effect": round(ve, 2),
            "total_effect": round(pe + ce + ve, 2),
        })

    gm_new = sum(curr[k]["qty"] * (curr[k]["net_price"] - curr[k]["unit_cost"])
                 for k in new_keys)
    gm_lost = sum(base[k]["qty"] * (base[k]["net_price"] - base[k]["unit_cost"])
                  for k in lost_keys)

    per_sku.sort(key=lambda r: r["total_effect"])

    summary = {
        "month_from": month_from,
        "month_to": month_to,
        "countries": countries,
        "category": category or "全部类别",
        "gross_margin_from": round(gm0, 2),
        "gross_margin_to": round(gm1, 2),
        "gross_margin_change": round(gm1 - gm0, 2),
        "margin_pct_from": round(gm0 / rev0 * 100, 2) if rev0 else None,
        "margin_pct_to": round(gm1 / rev1 * 100, 2) if rev1 else None,
        "price_effect": round(price_eff, 2),
        "cost_effect": round(cost_eff, 2),
        "volmix_effect": round(volmix_eff, 2),
        "new_products_effect": round(gm_new, 2),
        "lost_products_effect": round(-gm_lost, 2),
        "n_products": len(both),
    }

    evidence = [{
        "type": "query",
        "ref": "pricing + products",
        "detail": (f"{month_from} 与 {month_to} 两个月, 国家 {','.join(countries)}, "
                   f"类别 {category or '全部'}, 共 {len(both)} 个 SKU x 国家组合"),
    }]

    return ToolResult("margin_bridge", "毛利分解", per_sku[:10], summary, evidence)


# ------------------------------------------------------------------
# 2. 异常检测
# ------------------------------------------------------------------

# 注意参数顺序: {country_filter} 必须出现在其他 ? 之前,
# 因为 db.run 是把国家参数拼在最前面的。
ANOMALY_SQL = """
WITH scope AS (
    SELECT * FROM pricing p WHERE {country_filter}
)
SELECT s.sku, pr.name, pr.category, pr.tier, s.country,
       s.list_price, s.net_price, s.unit_cost, s.qty,
       prev.net_price AS prev_net_price,
       prev.unit_cost AS prev_unit_cost
FROM scope s
JOIN products pr ON pr.sku = s.sku
LEFT JOIN pricing prev
       ON prev.sku = s.sku AND prev.country = s.country AND prev.month = ?
WHERE s.month = ?
"""

CORRIDOR_SQL = """
SELECT p.sku, p.country, p.list_price
FROM pricing p
WHERE p.month = ?
"""


def _median_prices(month: str) -> dict:
    """各国中位数要看所有国家, 所以这里不加国家过滤 (只用于比较, 不返回他国明细)。"""
    conn = db.connect()
    try:
        cur = conn.execute(CORRIDOR_SQL, (month,))
        by_sku = {}
        for r in cur.fetchall():
            by_sku.setdefault(r["sku"], []).append(r["list_price"])
    finally:
        conn.close()
    return {sku: statistics.median(v) for sku, v in by_sku.items() if len(v) >= 3}


def find_anomalies(user: User, countries: list[str], month: str,
                   prev_month: str, limit: int = 15) -> ToolResult:
    if not user.can_see_cost:
        return ToolResult("find_anomalies", "价格异常", [], {},
                          [], note="异常检测需要成本数据, 你的角色没有这个权限。")

    rows = db.run(user, ANOMALY_SQL, (prev_month, month), countries)

    medians = _median_prices(month)
    # 整套 vs 配件: 同类别里最贵的那个当作 "整套"
    by_cat_country = {}
    for r in rows:
        by_cat_country.setdefault((r["category"], r["country"]), []).append(r)
    kit_price = {k: max(v, key=lambda x: x["net_price"])
                 for k, v in by_cat_country.items()}

    findings = []
    for r in rows:
        margin = r["net_price"] - r["unit_cost"]
        margin_pct = margin / r["net_price"] if r["net_price"] else 0
        impact = margin * r["qty"]
        flags = []

        if r["net_price"] < r["unit_cost"]:
            flags.append(("below cost", "卖价低于成本", "POL-002"))

        min_m = TIER_MIN_MARGIN.get(r["tier"])
        if min_m is not None and 0 <= margin_pct < min_m:
            flags.append((
                "below minimum margin",
                f"毛利率 {margin_pct*100:.1f}% 低于 {r['tier']} 的下限 {min_m*100:.0f}%",
                "POL-002"))

        if r["prev_net_price"]:
            chg = (r["net_price"] - r["prev_net_price"]) / r["prev_net_price"]
            if abs(chg) > THRESHOLDS["large_price_change"]:
                flags.append((
                    "large price change",
                    f"价格较上月变动 {chg*100:+.1f}%", "POL-003"))

        if r["prev_unit_cost"] and r["prev_net_price"]:
            cost_chg = (r["unit_cost"] - r["prev_unit_cost"]) / r["prev_unit_cost"]
            price_chg = (r["net_price"] - r["prev_net_price"]) / r["prev_net_price"]
            if cost_chg > THRESHOLDS["cost_not_passed_on"] and abs(price_chg) < 0.005:
                flags.append((
                    "cost not passed on",
                    f"成本涨 {cost_chg*100:+.1f}%, 价格未调整", "POL-003"))

        med = medians.get(r["sku"])
        if med:
            dev = (r["list_price"] - med) / med
            if abs(dev) > THRESHOLDS["country_corridor"]:
                flags.append((
                    "outside country corridor",
                    f"标价偏离各国中位数 {dev*100:+.1f}%", "POL-005"))

        kit = kit_price.get((r["category"], r["country"]))
        if kit and kit["sku"] != r["sku"] and r["net_price"] > kit["net_price"] * 0.9 \
                and r["unit_cost"] < kit["unit_cost"] * 0.5:
            flags.append((
                "range inconsistency",
                f"配件价格接近或超过同类最贵的整套 ({kit['sku']})", "POL-004"))

        for code, desc, policy in flags:
            findings.append({
                "sku": r["sku"],
                "name": r["name"],
                "category": r["category"],
                "country": r["country"],
                "flag": code,
                "detail": desc,
                "net_price": round(r["net_price"], 2),
                "unit_cost": round(r["unit_cost"], 2),
                "margin_pct": round(margin_pct * 100, 1),
                "qty": r["qty"],
                "impact_eur": round(impact, 2),
                "policy": policy,
            })

    # 按财务影响的绝对值排序: 先看最值钱的问题
    findings.sort(key=lambda f: -abs(f["impact_eur"]))

    by_flag = {}
    for f in findings:
        by_flag[f["flag"]] = by_flag.get(f["flag"], 0) + 1

    summary = {
        "month": month,
        "countries": countries,
        "total_findings": len(findings),
        "by_flag": by_flag,
        "thresholds": THRESHOLDS,
    }
    evidence = [{
        "type": "query",
        "ref": "pricing + products",
        "detail": f"{month} 对比 {prev_month}, 国家 {','.join(countries)}, 共检查 {len(rows)} 行",
    }]

    return ToolResult("find_anomalies", "价格异常", findings[:limit], summary, evidence)


# ------------------------------------------------------------------
# 3. 单个产品的价格概览
# ------------------------------------------------------------------

PRODUCT_SQL = """
SELECT p.sku, pr.name, pr.category, pr.brand, pr.tier, p.country, p.month,
       p.list_price, p.net_price, p.unit_cost, p.qty
FROM pricing p
JOIN products pr ON pr.sku = p.sku
WHERE {country_filter} AND p.sku = ? AND p.month = ?
"""

SEARCH_SQL = """
SELECT DISTINCT p.sku, pr.name, pr.category, pr.tier
FROM pricing p
JOIN products pr ON pr.sku = p.sku
WHERE {country_filter}
  AND (pr.sku LIKE ? OR LOWER(pr.name) LIKE ?)
LIMIT 10
"""


def product_overview(user: User, countries: list[str], sku: str,
                     month: str) -> ToolResult:
    rows = db.run(user, PRODUCT_SQL, (sku.upper(), month), countries)
    if not rows:
        return ToolResult("product_overview", "产品价格", [], {"sku": sku},
                          [], note=f"在你的权限范围内没有找到 {sku}。")

    for r in rows:
        if user.can_see_cost:
            m = r["net_price"] - r["unit_cost"]
            r["gross_margin"] = round(m, 2)
            r["margin_pct"] = round(m / r["net_price"] * 100, 1)
        r["list_price"] = round(r["list_price"], 2)
        r["net_price"] = round(r["net_price"], 2)

    summary = {"sku": sku.upper(), "month": month,
               "name": rows[0]["name"], "tier": rows[0]["tier"]}
    evidence = [{"type": "query", "ref": "pricing + products",
                 "detail": f"{sku.upper()}, {month}, 国家 {','.join(countries)}"}]
    return ToolResult("product_overview", "产品价格", rows, summary, evidence)


def search_products(user: User, countries: list[str], term: str) -> ToolResult:
    like = f"%{term.lower()}%"
    rows = db.run(user, SEARCH_SQL, (f"%{term.upper()}%", like), countries)
    return ToolResult("search_products", "产品搜索", rows,
                      {"term": term, "n": len(rows)},
                      [{"type": "query", "ref": "products", "detail": f"关键词 {term}"}])
