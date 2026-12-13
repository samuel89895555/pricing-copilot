"""
分析工具。所有数字都在这里用 SQL 和 Python 算出来,
模型只负责把结果讲成人话, 不负责算数。

每个函数返回一个 dict, 里面带 evidence (用过的查询和数据范围),
方便在回答里标明来源。
"""

import statistics
from dataclasses import dataclass

from . import db, i18n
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
                  month_from: str, month_to: str,
                  lang: str = "zh") -> ToolResult:
    """
    把两个月之间的毛利变化拆成 价格 / 成本 / 量与结构 三部分。

        价格效应   = Σ q1 * (p1 - p0)
        成本效应   = Σ q1 * (c0 - c1)
        量结构效应 = Σ (q1 - q0) * (p0 - c0)

    三项相加等于两期毛利之差 (只统计两期都有的 SKU)。
    新增和消失的 SKU 单独列出。
    """
    # 没有成本就算不出毛利。权限层已经把 unit_cost 列删掉了,
    # 这里不挡住就会 KeyError -> 500。失败要失败得清楚。
    if not user.can_see_cost:
        return ToolResult("margin_bridge", "毛利分解", [], {}, [],
                          note=i18n.t(lang, "no_cost_permission"))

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
        "category": category,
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
                   prev_month: str, limit: int = 15,
                   lang: str = "zh") -> ToolResult:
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


# ------------------------------------------------------------------
# 4. 调价积压 —— 需要 join 两个数据源
#
# 采购系统说"成本从这天起涨了", 定价系统说"价格当时变没变"。
# 单看任何一边都答不了"哪些涨价还没传导、拖了多久、每年损失多少"。
# POL-003 规定成本上涨后 30 天内必须复审价格。
# ------------------------------------------------------------------

BACKLOG_SQL = """
WITH scope AS (
    SELECT * FROM pricing p WHERE {country_filter}
),
latest AS (
    SELECT s.sku, s.country, s.net_price, s.unit_cost, s.qty
    FROM scope s
    WHERE s.month = ?
)
SELECT cc.change_id, cc.supplier, cc.sku, pr.name, pr.category, pr.tier,
       cc.country, cc.old_cost, cc.new_cost, cc.pct_change,
       cc.announced_date, cc.effective_date, cc.reason,
       l.net_price, l.unit_cost, l.qty,
       before_p.net_price AS price_before_change
FROM cost_changes cc
JOIN latest l   ON l.sku = cc.sku AND l.country = cc.country
JOIN products pr ON pr.sku = cc.sku
LEFT JOIN pricing before_p
       ON before_p.sku = cc.sku AND before_p.country = cc.country
      -- 每条变更各自取生效日的前一个月, 不能用一个固定月份:
      -- 否则生效当月的价格会被当成"涨价前", 已传导的也会被误判
      AND before_p.month = strftime('%Y-%m', date(cc.effective_date, '-1 day'))
WHERE cc.effective_date <= ?
"""

REPRICE_DEADLINE_DAYS = 30      # POL-003


def _days_between(a: str, b: str) -> int:
    from datetime import date
    ya, ma, da = (int(x) for x in a.split("-"))
    yb, mb, db_ = (int(x) for x in b.split("-"))
    return (date(yb, mb, db_) - date(ya, ma, da)).days


def repricing_backlog(user: User, countries: list[str], month: str,
                      as_of: str, lang: str = "zh") -> ToolResult:
    """哪些已生效的成本上涨还没反映到售价里, 拖了多久, 每年损失多少。"""
    if not user.can_see_cost:
        return ToolResult("repricing_backlog", "调价积压", [], {}, [],
                          note=i18n.t(lang, "no_cost_permission"))

    rows = db.run(user, BACKLOG_SQL, (month, as_of), countries)

    findings = []
    for r in rows:
        # 价格从涨价前到现在有没有动过
        before = r["price_before_change"]
        moved = before is not None and abs(r["net_price"] - before) / before > 0.005
        days = _days_between(r["effective_date"], as_of)
        overdue = (not moved) and r["pct_change"] > 0 and days > REPRICE_DEADLINE_DAYS
        if not overdue:
            continue
        at_risk = (r["new_cost"] - r["old_cost"]) * r["qty"] * 12
        findings.append({
            "change_id": r["change_id"],
            "sku": r["sku"],
            "name": r["name"],
            "category": r["category"],
            "country": r["country"],
            "supplier": r["supplier"],
            "pct_change": round(r["pct_change"] * 100, 1),
            "effective_date": r["effective_date"],
            "days_since_effective": days,
            "annual_margin_at_risk": round(at_risk, 2),
            "reason": r["reason"],
            "policy": "POL-003",
        })

    findings.sort(key=lambda f: -f["annual_margin_at_risk"])
    total = round(sum(f["annual_margin_at_risk"] for f in findings), 2)

    summary = {
        "as_of": as_of,
        "countries": countries,
        "deadline_days": REPRICE_DEADLINE_DAYS,
        "total_findings": len(findings),
        "total_annual_margin_at_risk": total,
        "cost_changes_checked": len(rows),
    }
    evidence = [{
        "type": "query",
        "ref": "cost_changes + pricing + products",
        "detail": (f"采购系统的成本变更 {len(rows)} 条 (生效日 <= {as_of}), "
                   f"与 {month} 的售价比对, 国家 {','.join(countries)}"),
    }]
    return ToolResult("repricing_backlog", "调价积压", findings[:15],
                      summary, evidence)


# ------------------------------------------------------------------
# 5. 竞争力 —— 需要 join 第三个数据源
#
# 竞品数据的难点不是算, 是它覆盖不全、可能过期、匹配可能是错的。
# 所以这里把覆盖率和低置信度匹配一起报出来, 而不是只给一个漂亮的指数。
# ------------------------------------------------------------------

COMPETITIVE_SQL = """
WITH scope AS (
    SELECT * FROM pricing p WHERE {country_filter}
),
latest AS (
    SELECT s.sku, s.country, s.net_price FROM scope s WHERE s.month = ?
)
SELECT l.sku, pr.name, pr.category, pr.tier, l.country, l.net_price,
       cp.competitor, cp.competitor_price, cp.collected_date,
       cp.match_confidence
FROM latest l
JOIN products pr ON pr.sku = l.sku
LEFT JOIN competitor_prices cp
       ON cp.sku = l.sku AND cp.country = l.country
WHERE (? = '' OR pr.category = ?)
"""

MIN_MATCH_CONFIDENCE = 0.80
STALE_AFTER_DAYS = 60


def competitive_position(user: User, countries: list[str], category: str | None,
                         month: str, as_of: str) -> ToolResult:
    cat = category or ""
    rows = db.run(user, COMPETITIVE_SQL, (month, cat, cat), countries)

    skus = {(r["sku"], r["country"]) for r in rows}
    with_match, usable, stale, low_conf = set(), [], 0, 0

    for r in rows:
        if r["competitor"] is None:
            continue
        with_match.add((r["sku"], r["country"]))
        if r["match_confidence"] < MIN_MATCH_CONFIDENCE:
            low_conf += 1
            continue
        if _days_between(r["collected_date"], as_of) > STALE_AFTER_DAYS:
            stale += 1
            continue
        usable.append({
            "sku": r["sku"], "name": r["name"], "category": r["category"],
            "country": r["country"], "competitor": r["competitor"],
            "net_price": round(r["net_price"], 2),
            "competitor_price": round(r["competitor_price"], 2),
            "price_index": round(r["net_price"] / r["competitor_price"] * 100, 1),
            "match_confidence": r["match_confidence"],
            "collected_date": r["collected_date"],
        })

    usable.sort(key=lambda x: -x["price_index"])
    indices = [u["price_index"] for u in usable]
    median_index = round(statistics.median(indices), 1) if indices else None

    summary = {
        "month": month,
        "countries": countries,
        "category": category,
        "skus_in_scope": len(skus),
        "skus_with_any_match": len(with_match),
        "coverage_pct": round(len(with_match) / len(skus) * 100, 1) if skus else 0,
        "usable_comparisons": len(usable),
        "dropped_low_confidence": low_conf,
        "dropped_stale": stale,
        "median_price_index": median_index,
        "min_match_confidence": MIN_MATCH_CONFIDENCE,
        "stale_after_days": STALE_AFTER_DAYS,
    }
    evidence = [{
        "type": "query",
        "ref": "pricing + products + competitor_prices",
        "detail": (f"{month} 的售价与竞品采集价比对, 国家 {','.join(countries)}, "
                   f"类别 {category or '全部'}; 覆盖 {len(with_match)}/{len(skus)} 个组合, "
                   f"剔除低置信度 {low_conf} 条、过期 {stale} 条"),
    }]
    return ToolResult("competitive_position", "竞争力", usable[:12], summary,
                      evidence)
