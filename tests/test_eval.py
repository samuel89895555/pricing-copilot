"""
评估集。这是原型里最该先写的部分 —— 没有测试集就没法知道改动有没有让效果变差。

运行:  python -m pytest tests/ -v
或:    python tests/test_eval.py      (不装 pytest 也能跑)

三类检查:
  1. 权限   —— 越权的数据绝不能出现在回答里
  2. 检索   —— 问题要命中正确的政策文档
  3. 计算   —— 毛利分解必须自洽, 异常必须被找到
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import analytics, db, rag          # noqa: E402
from app.agent import answer, detect_country, detect_category, route  # noqa: E402
from app.auth import get_user               # noqa: E402

ALL = ["DE", "FR", "NL", "PL", "UK"]


# ---------------- 1. 权限 ----------------

def test_analyst_cannot_read_other_country():
    u = get_user("analyst_de")
    r = answer(u, "Show me the margin in France")
    assert r["intent"] == "denied"
    assert "FR" not in r["countries"]


def test_sales_cannot_see_cost():
    u = get_user("sales_de")
    rows = analytics.product_overview(u, ["DE"], "KP-10007", "2026-11").rows
    assert rows, "sales 应该能看到价格"
    for r in rows:
        assert "unit_cost" not in r
        assert "margin_pct" not in r


def test_sales_cannot_run_anomaly_check():
    u = get_user("sales_de")
    res = analytics.find_anomalies(u, ["DE"], "2026-11", "2026-10")
    assert res.rows == []
    assert "权限" in res.note


def test_sales_cannot_retrieve_internal_margin_policy():
    """POL-002 的 audience 不包含 sales, 不能被检索到。"""
    hits = rag.search_policies(get_user("sales_de"),
                               "minimum margin by tier", ["DE"])
    assert all(h["doc_id"] != "POL-002" for h in hits)


def test_manager_sees_all_countries():
    u = get_user("manager_eu")
    res = analytics.find_anomalies(u, ALL, "2026-11", "2026-10", limit=50)
    assert len({r["country"] for r in res.rows}) > 1


# ---------------- 2. 检索 ----------------

RETRIEVAL_CASES = [
    ("who approves a 12% extra discount", "POL-001"),
    ("12% 的额外折扣需要谁批准？", "POL-001"),
    ("what is the minimum margin for own brand", "POL-002"),
    ("自有品牌的最低毛利是多少？", "POL-002"),
    ("supplier raised the cost, how long do we have", "POL-003"),
    ("成本涨了多久之内必须调价？", "POL-003"),
    ("can an accessory cost more than the kit", "POL-004"),
    ("配件可以比整套贵吗？", "POL-004"),
    ("how far can a country price differ from the median", "POL-005"),
    ("when is the margin bridge published", "POL-006"),
]


def test_retrieval_hits_right_document():
    u = get_user("analyst_de")
    misses = []
    for query, expected in RETRIEVAL_CASES:
        hits = rag.search_policies(u, query, ["DE"], top_k=3)
        if expected not in {h["doc_id"] for h in hits}:
            misses.append((query, expected, [h["doc_id"] for h in hits]))
    assert not misses, f"检索没命中: {misses}"


def test_refuses_when_nothing_relevant():
    u = get_user("analyst_de")
    assert rag.search_policies(u, "今天天气怎么样", ["DE"]) == []
    assert rag.search_policies(u, "who won the world cup", ["DE"]) == []


# ---------------- 3. 计算 ----------------

def test_margin_bridge_adds_up():
    """三项效应之和必须等于毛利变化 (两期都有的 SKU)。"""
    u = get_user("manager_eu")
    for cat in [None, "Camera kits and monitors", "Work lighting"]:
        s = analytics.margin_bridge(u, ALL, cat, "2026-10", "2026-11").summary
        total = s["price_effect"] + s["cost_effect"] + s["volmix_effect"]
        assert abs(total - s["gross_margin_change"]) < 1.0, \
            f"{cat}: {total} != {s['gross_margin_change']}"


def test_cost_shock_shows_as_cost_effect():
    """德国摄像头类的毛利下降应该几乎全部来自成本效应。"""
    u = get_user("analyst_de")
    s = analytics.margin_bridge(u, ["DE"], "Camera kits and monitors",
                                "2026-10", "2026-11").summary
    assert s["gross_margin_change"] < 0
    assert s["cost_effect"] < 0
    assert abs(s["cost_effect"]) > abs(s["volmix_effect"]) * 3


def test_all_anomaly_types_are_found():
    u = get_user("manager_eu")
    res = analytics.find_anomalies(u, ALL, "2026-11", "2026-10", limit=100)
    flags = {r["flag"] for r in res.rows}
    for expected in ["below cost", "cost not passed on", "large price change",
                     "outside country corridor", "range inconsistency",
                     "below minimum margin"]:
        assert expected in flags, f"没找到 {expected}"


def test_anomalies_sorted_by_impact():
    u = get_user("manager_eu")
    rows = analytics.find_anomalies(u, ALL, "2026-11", "2026-10", limit=20).rows
    impacts = [abs(r["impact_eur"]) for r in rows]
    assert impacts == sorted(impacts, reverse=True)


# ---------------- 4. 路由 ----------------

def test_routing():
    assert route("为什么毛利下降了") == "margin_bridge"
    assert route("这个月有哪些价格异常") == "anomalies"
    assert route("KP-10007 多少钱") == "product"
    assert route("谁可以批准折扣") == "policy"


def test_entity_detection():
    assert detect_country("margin in Germany") == "DE"
    assert detect_country("法国的价格") == "FR"
    assert detect_country("no country here") is None
    assert detect_category("摄像头类的毛利") == "Camera kits and monitors"
    assert detect_category("work lamp prices") == "Work lighting"


# ---------------- 5. 回答里不能出现越权数据 ----------------

def test_answer_never_leaks_other_country():
    u = get_user("analyst_de")
    for q in ["这个月有哪些价格异常？", "为什么毛利下降了？", "KP-10007 的价格"]:
        text = answer(u, q)["answer"]
        for c in ["FR", "NL", "PL", "UK"]:
            assert f"| {c} |" not in text, f"{q} 泄露了 {c}"


def _run_all():
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {fn.__name__}: {e}")
    print(f"\n{len(fns) - failed}/{len(fns)} 通过")
    return failed


if __name__ == "__main__":
    db.build_db()
    sys.exit(1 if _run_all() else 0)
