"""
生成虚构的定价数据 (fictional data, not real company data).

产出:
  data/pricing.csv   每个 SKU x 国家 x 月份 的价格、成本、销量
  data/products.csv  产品主数据

数据里故意埋了几类异常, 用来演示异常检测:
  1. 成本涨了但价格没动  (cost not passed through)
  2. 卖价低于成本        (below cost)
  3. 价格突然大涨        (large price change)
  4. 配件比整套还贵      (range inconsistency)
  5. 某国价格远离各国中位数 (country outlier)
"""

import csv
import random
from pathlib import Path

SEED = 42
HERE = Path(__file__).parent

COUNTRIES = ["DE", "FR", "NL", "PL", "UK"]
MONTHS = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]

# 各国相对德国的价格水平 (虚构)
COUNTRY_FACTOR = {"DE": 1.00, "FR": 1.03, "NL": 0.98, "PL": 0.88, "UK": 1.06}

# 质量层级 -> 目标毛利率 (虚构的定价策略)
TIER_TARGET_MARGIN = {
    "Genuine": 0.22,
    "A-brand": 0.30,
    "Third party": 0.36,
    "Own brand": 0.42,
}

BRANDS = {
    "Genuine": ["OEM Direct"],
    "A-brand": ["Alpha Parts", "Beta Technik"],
    "Third party": ["Gamma Supply", "Delta Components"],
    "Own brand": ["Houseline"],
}

# (category, [(product name, base cost in EUR)])
CATALOGUE = [
    ("Camera kits and monitors", [
        ("Camera kit 7 inch monitor, wired", 128.0),
        ("Camera kit 9 inch monitor, wired", 186.0),
        ("Wireless camera set, 2 cameras", 240.0),
        ("Reversing camera 120 degrees", 62.0),
        ("Reversing camera 150 degrees heated", 94.0),
        ("Camera cable 10 m", 17.5),
        ("Camera cable 20 m", 24.0),
        ("Camera adapter 4-pin to 5-pin", 9.4),
        ("Monitor mounting bracket", 11.2),
        ("Camera sun shield", 6.8),
    ]),
    ("Horns", [
        ("Disc horn 12V 110 dB", 8.6),
        ("Disc horn 24V 110 dB", 9.9),
        ("Twin tone horn set 12V", 15.4),
        ("Horn relay 12V 30A", 4.2),
        ("Horn mounting bracket universal", 3.1),
    ]),
    ("Air horns", [
        ("Air horn single trumpet 500 mm", 44.0),
        ("Air horn twin trumpet chrome", 78.0),
        ("Air compressor 12V for air horn", 52.0),
        ("Air horn hose kit", 12.5),
    ]),
    ("Back-up alarms", [
        ("Back-up alarm 97 dB 12-24V", 21.0),
        ("Back-up alarm self-adjusting 82-107 dB", 38.0),
        ("Back-up alarm bracket", 5.4),
    ]),
    ("Vehicle protection", [
        ("Beacon LED amber, flexible pole", 46.0),
        ("Beacon LED amber, magnetic base", 39.0),
        ("Warning board 500x500 mm", 23.0),
        ("Mudflap set rear, 600 mm", 28.0),
        ("Side guard rail 2 m", 67.0),
        ("Corner protection strip", 14.0),
        ("Reflective tape roll 50 m", 19.0),
    ]),
    ("Video recorder", [
        ("Dashcam 2 channel 1080p", 112.0),
        ("DVR 4 channel with 1 TB disk", 310.0),
        ("Memory card 128 GB industrial", 34.0),
    ]),
    ("Work lighting", [
        ("LED work lamp 1500 lm flood", 29.0),
        ("LED work lamp 3000 lm combo", 48.0),
        ("LED work lamp 4500 lm spot", 71.0),
        ("Work lamp cable set 5 m", 8.9),
        ("Work lamp bracket adjustable", 6.2),
    ]),
    ("Hydraulic hoses", [
        ("Hydraulic hose 1SN DN10, 1 m", 11.4),
        ("Hydraulic hose 2SN DN12, 1 m", 16.8),
        ("Hose fitting BSP 1/2 inch", 4.6),
        ("Hose protection sleeve 1 m", 3.8),
    ]),
]


def build_products():
    """产品主数据: sku, name, category, brand, tier"""
    rng = random.Random(SEED)
    products = []
    n = 0
    for category, items in CATALOGUE:
        for name, base_cost in items:
            n += 1
            tier = rng.choices(
                ["Genuine", "A-brand", "Third party", "Own brand"],
                weights=[1, 3, 3, 3],
            )[0]
            brand = rng.choice(BRANDS[tier])
            products.append({
                "sku": f"KP-{10000 + n * 7}",
                "name": name,
                "category": category,
                "brand": brand,
                "tier": tier,
                "base_cost": base_cost,
            })
    return products



# ------------------------------------------------------------------
# 数据源 2: 供应商成本变更 (事件粒度, 来自采购系统)
#
# 和月度价格快照不是一个粒度: 一条记录是一次涨价公告, 有公告日和生效日。
# 价格表和这张表由同一批事件生成, 所以两边对得上 —— 真实世界里
# 这两个系统往往对不上, 对账本身就是这类项目的一大块工作量。
# ------------------------------------------------------------------

MONTH_START = {m: f"{m}-01" for m in MONTHS}

SUPPLIERS = ["Nordwerk GmbH", "Lumiparts BV", "Hydrofit Sp. z o.o.",
             "Castline Ltd", "Vista Optics"]

REASONS = ["raw material surcharge", "annual price list update",
           "freight surcharge", "currency adjustment", "tooling cost recovery"]


def build_cost_events(products):
    """
    返回 [(sku, country, month_index, pct, passed_on, supplier, reason)]
    pct 是成本变动比例; passed_on 表示当月是否同步调了价。
    """
    rng = random.Random(SEED + 2)
    by_cat = {}
    for p in products:
        by_cat.setdefault(p["category"], []).append(p)

    events = []

    def add(skus, country, i, pct, passed_on):
        for sku in skus:
            events.append({
                "sku": sku, "country": country, "month_index": i,
                "pct": pct, "passed_on": passed_on,
                "supplier": rng.choice(SUPPLIERS),
                "reason": rng.choice(REASONS),
            })

    cam = [p["sku"] for p in by_cat["Camera kits and monitors"][:6]]
    lights = [p["sku"] for p in by_cat["Work lighting"][:3]]
    hoses = [p["sku"] for p in by_cat["Hydraulic hoses"][:2]]
    horns = [p["sku"] for p in by_cat["Horns"][:2]]
    beacons = [p["sku"] for p in by_cat["Vehicle protection"][:2]]

    # 没传导的: 这就是 DE 摄像头毛利塌掉的原因
    add(cam, "DE", 3, 0.04, False)
    add(cam, "DE", 5, 0.09, False)
    # 传导了的: 证明检查不是把所有涨价都当问题
    add(lights, "FR", 2, 0.06, True)
    add(hoses, "NL", 4, 0.12, True)
    add(horns, "UK", 3, 0.05, True)
    # 降价: 按 POL-003 不强制传导
    add(beacons, "PL", 3, -0.05, False)
    return events


def build_pricing(products, events):
    """每个 SKU x 国家 x 月份一行"""
    rng = random.Random(SEED + 1)
    rows = []

    # 按 (sku, country) 把事件索引起来
    ev_by_key = {}
    for e in events:
        ev_by_key.setdefault((e["sku"], e["country"]), []).append(e)

    # 为演示准备的异常清单
    cam = [p for p in products if p["category"] == "Camera kits and monitors"]
    below_cost_sku = [p for p in products
                      if p["category"] == "Work lighting"][2]["sku"]  # 2. 低于成本
    price_jump_sku = [p for p in products
                      if p["category"] == "Air horns"][1]["sku"]      # 3. 突然大涨
    kit_sku = cam[0]["sku"]        # 4. 整套
    part_sku = cam[6]["sku"]       # 4. 配件 (20m 线), 让它在 PL 比整套贵
    outlier_sku = [p for p in products
                   if p["category"] == "Back-up alarms"][1]["sku"]    # 5. 国家离群

    for p in products:
        tier_margin = TIER_TARGET_MARGIN[p["tier"]]
        # 每个 SKU 的基础月销量
        base_qty = max(3, int(rng.gauss(90, 55)))

        for country in COUNTRIES:
            cf = COUNTRY_FACTOR[country]
            cost = p["base_cost"] * (1 + rng.uniform(-0.03, 0.03))
            list_price = round(cost / (1 - tier_margin) * cf * 1.25, 2)
            net_price = round(list_price / 1.25, 2)   # 经销商平均拿到 20% 折扣
            qty = max(1, int(base_qty * (0.6 + rng.random() * 0.9)))

            for i, month in enumerate(MONTHS):
                c = cost * (1 + 0.004 * i + rng.uniform(-0.01, 0.01))
                lp = list_price
                np_ = net_price
                q = max(1, int(qty * (0.85 + rng.random() * 0.3)))

                # --- 应用成本变更事件 (和 supplier_cost_changes.csv 同源) ---
                for e in ev_by_key.get((p["sku"], country), []):
                    if i >= e["month_index"]:
                        c = c * (1 + e["pct"])
                        if e["passed_on"]:
                            lp = lp * (1 + e["pct"])
                            np_ = np_ * (1 + e["pct"])

                # --- 埋异常 ---
                # 2. 一个工作灯在 NL 卖到低于成本
                if country == "NL" and p["sku"] == below_cost_sku and i >= 4:
                    np_ = round(c * 0.96, 2)
                    lp = round(np_ * 1.25, 2)
                # 3. 气喇叭在 FR 11 月涨 28%
                if country == "FR" and p["sku"] == price_jump_sku and i == 5:
                    lp = round(lp * 1.28, 2)
                    np_ = round(np_ * 1.28, 2)
                # 4. PL 的 20m 线缆比整套还贵
                if country == "PL" and p["sku"] == part_sku:
                    np_ = round(np_ * 9.5, 2)
                    lp = round(np_ * 1.25, 2)
                # 5. 自调节倒车蜂鸣器在 PL 比别国低很多
                if country == "PL" and p["sku"] == outlier_sku:
                    np_ = round(np_ * 0.55, 2)
                    lp = round(np_ * 1.25, 2)

                rows.append({
                    "sku": p["sku"],
                    "country": country,
                    "month": month,
                    "list_price": round(lp, 2),
                    "net_price": round(np_, 2),
                    "unit_cost": round(c, 2),
                    "qty": q,
                })

    meta = {
        "kit_sku": kit_sku,
        "part_sku": part_sku,
        "below_cost_sku": below_cost_sku,
        "price_jump_sku": price_jump_sku,
        "outlier_sku": outlier_sku,
        "cost_events": len(events),
    }
    return rows, meta



# ------------------------------------------------------------------
# 数据源 3: 竞品价格 (覆盖不全, 带匹配置信度)
#
# 真实世界里这种数据的问题不是"有没有", 而是:
#   - 只覆盖一部分 SKU
#   - 采集时间不一, 有的已经过期
#   - 产品匹配可能是错的 (包装规格、质量层级不同)
# 所以带上 match_confidence 和 collected_date, 让下游能判断能不能用。
# ------------------------------------------------------------------

COMPETITORS = ["AgriParts Direct", "FarmLine", "TracSpares"]


def build_competitor_prices(products, pricing_rows):
    rng = random.Random(SEED + 3)
    last_month = MONTHS[-1]
    latest = {(r["sku"], r["country"]): r for r in pricing_rows
              if r["month"] == last_month}

    out = []
    for (sku, country), row in latest.items():
        # 大约 45% 的组合有竞品数据
        if rng.random() > 0.45:
            continue
        for comp in rng.sample(COMPETITORS, rng.choice([1, 1, 2])):
            # 多数匹配可靠, 约 1/5 不可靠
            if rng.random() < 0.2:
                conf = round(rng.uniform(0.55, 0.79), 2)
                factor = rng.uniform(0.55, 1.6)     # 匹配不准, 价格也离谱
            else:
                conf = round(rng.uniform(0.82, 0.98), 2)
                factor = rng.uniform(0.86, 1.18)
            # 采集时间: 多数是近期的, 约 1/6 已经过期
            days_ago = rng.choice([2, 5, 9, 14, 21, 95, 130])
            out.append({
                "sku": sku,
                "country": country,
                "competitor": comp,
                "competitor_sku": f"{comp.split()[0][:3].upper()}-{rng.randint(10000, 99999)}",
                "competitor_price": round(row["net_price"] * factor, 2),
                "collected_date": _days_before("2026-12-01", days_ago),
                "match_confidence": conf,
            })
    return out


def _days_before(iso_date: str, days: int) -> str:
    from datetime import date, timedelta
    y, m, d = (int(x) for x in iso_date.split("-"))
    return (date(y, m, d) - timedelta(days=days)).isoformat()


def main():
    products = build_products()
    events = build_cost_events(products)
    rows, meta = build_pricing(products, events)
    competitors = build_competitor_prices(products, rows)

    with open(HERE / "products.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["sku", "name", "category", "brand", "tier"])
        w.writeheader()
        for p in products:
            w.writerow({k: p[k] for k in w.fieldnames})

    with open(HERE / "pricing.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "sku", "country", "month", "list_price", "net_price", "unit_cost", "qty"])
        w.writeheader()
        w.writerows(rows)

    # 数据源 2: 供应商成本变更
    with open(HERE / "supplier_cost_changes.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "change_id", "supplier", "sku", "country", "old_cost", "new_cost",
            "pct_change", "announced_date", "effective_date", "reason"])
        w.writeheader()
        cost_lookup = {(r["sku"], r["country"], r["month"]): r["unit_cost"]
                       for r in rows}
        for n, e in enumerate(events, 1):
            i = e["month_index"]
            eff_month = MONTHS[i]
            prev_month = MONTHS[i - 1] if i > 0 else MONTHS[0]
            old_c = cost_lookup.get((e["sku"], e["country"], prev_month))
            new_c = cost_lookup.get((e["sku"], e["country"], eff_month))
            if old_c is None or new_c is None:
                continue
            w.writerow({
                "change_id": f"CC-{2000 + n}",
                "supplier": e["supplier"],
                "sku": e["sku"],
                "country": e["country"],
                "old_cost": old_c,
                "new_cost": new_c,
                "pct_change": round(e["pct"], 4),
                "announced_date": _days_before(MONTH_START[eff_month], 18),
                "effective_date": MONTH_START[eff_month],
                "reason": e["reason"],
            })

    # 数据源 3: 竞品价格
    with open(HERE / "competitor_prices.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "sku", "country", "competitor", "competitor_sku",
            "competitor_price", "collected_date", "match_confidence"])
        w.writeheader()
        w.writerows(competitors)

    print(f"products.csv              : {len(products)} 行")
    print(f"pricing.csv               : {len(rows)} 行")
    print(f"supplier_cost_changes.csv : {len(events)} 行 (事件粒度)")
    print(f"competitor_prices.csv     : {len(competitors)} 行 (覆盖不全)")
    print("埋入的异常:", meta)


if __name__ == "__main__":
    main()
