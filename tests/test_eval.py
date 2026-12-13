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

from app import analytics, db, definitions, rag   # noqa: E402
import json                                       # noqa: E402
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


# ---------------- 6. 定义层 ----------------

def _all_tool_results():
    u = get_user("manager_eu")
    return {
        "margin_bridge": analytics.margin_bridge(u, ALL, None, "2026-10", "2026-11"),
        "find_anomalies": analytics.find_anomalies(u, ALL, "2026-11", "2026-10"),
        "product_overview": analytics.product_overview(u, ALL, "KP-10007", "2026-11"),
        "repricing_backlog": analytics.repricing_backlog(u, ALL, "2026-11", "2026-12-14"),
        "competitive_position": analytics.competitive_position(
            u, ALL, None, "2026-11", "2026-12-14"),
    }


def test_every_number_has_a_definition():
    """
    工具给模型的每一个数字字段都必须在 context/definitions.json 里有定义。
    这是整个设计的地基: 模型不用猜 margin 是按净价还是标价算的。
    """
    missing = {}
    for name, res in _all_tool_results().items():
        undefined = definitions.undefined_metrics(res.to_dict())
        if undefined:
            missing[name] = sorted(undefined)
    assert not missing, f"缺少定义: {missing}"


def test_definitions_are_complete():
    """每条定义都要说清楚: 怎么算、单位、什么意思。"""
    bad = []
    for name, d in definitions.all_metrics().items():
        for field in ("label", "formula", "unit", "means"):
            if not d.get(field):
                bad.append(f"{name}.{field}")
    assert not bad, f"定义不完整: {bad}"


def test_definitions_are_actually_sent_to_the_model():
    """用到哪些指标就发哪些定义, 不是整本字典塞进去。"""
    res = analytics.margin_bridge(get_user("analyst_de"), ["DE"],
                                  "Camera kits and monitors", "2026-10", "2026-11")
    sent = definitions.describe(res.to_dict())
    assert "cost_effect" in sent and "price_effect" in sent
    assert "price_index" not in sent, "发了用不上的定义, 上下文被稀释"
    assert len(sent) < len(definitions.all_metrics())


# ---------------- 7. 利益相关者问题清单 ----------------

QUESTIONS_PATH = Path(__file__).resolve().parent.parent / "context" / "questions.json"


def _catalogue():
    return json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))["questions"]


def test_supported_questions_actually_route_correctly():
    """
    清单里标了 supported 的问题, 必须真的能路由到它声称的工具。
    这条测试把"我们支持什么"从 PPT 上的话变成可验证的事实。
    """
    bad = []
    for q in _catalogue():
        if q["status"] != "supported":
            continue
        got = route(q["question"])
        if got != q["intent"]:
            bad.append(f'{q["id"]}: "{q["question"]}" -> {got}, 声称 {q["intent"]}')
    assert not bad, "路由和清单对不上:\n  " + "\n  ".join(bad)


def test_catalogue_is_honest():
    """not_supported 的条目不能填 answered_by, 否则覆盖率是假的。"""
    bad = []
    for q in _catalogue():
        if q["status"] == "not_supported" and q["answered_by"]:
            bad.append(q["id"])
        if q["status"] == "supported" and not q["answered_by"]:
            bad.append(q["id"])
    assert not bad, f"状态和 answered_by 矛盾: {bad}"


def test_catalogue_covers_every_role():
    roles = set()
    for q in _catalogue():
        roles.update(q["asked_by"])
    declared = set(json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))["roles"])
    assert roles <= declared, f"用到了未声明的角色: {roles - declared}"
    assert len(roles) >= 5, "问题清单应该覆盖多个角色, 不是只问一个人"


# ---------------- 8. 多数据源分析 ----------------

def test_repricing_backlog_ignores_changes_already_passed_on():
    """
    关键判断: 成本涨了但价格也跟着涨了的, 不算积压。
    如果这条挂了, 工具会把所有涨价都报成问题, 分析师就不会再用它。
    """
    res = analytics.repricing_backlog(get_user("manager_eu"), ALL,
                                      "2026-11", "2026-12-14")
    flagged = {(r["sku"], r["country"]) for r in res.rows}
    # 数据里 FR 工作灯、NL 液压管、UK 喇叭的涨价都当月传导了
    assert not any(c in ("FR", "NL", "UK") for _, c in flagged), \
        f"已传导的被误判为积压: {sorted(flagged)}"
    assert res.summary["total_findings"] > 0, "应该找到 DE 摄像头那批"
    assert res.summary["cost_changes_checked"] > res.summary["total_findings"]


def test_repricing_backlog_respects_deadline():
    res = analytics.repricing_backlog(get_user("manager_eu"), ALL,
                                      "2026-11", "2026-12-14")
    for r in res.rows:
        assert r["days_since_effective"] > res.summary["deadline_days"]
        assert r["pct_change"] > 0, "降价不该出现在积压里 (POL-003)"


def test_competitive_position_reports_its_own_coverage():
    """
    竞品数据覆盖不全。只报中位数指数而不报覆盖率, 会让人以为全品类都比过了。
    """
    res = analytics.competitive_position(get_user("manager_eu"), ALL, None,
                                         "2026-11", "2026-12-14")
    s = res.summary
    assert 0 < s["coverage_pct"] < 100, "虚构数据应该是部分覆盖"
    assert s["dropped_low_confidence"] > 0, "应该有低置信度匹配被剔除"
    assert s["usable_comparisons"] < s["skus_with_any_match"]
    for r in res.rows:
        assert r["match_confidence"] >= analytics.MIN_MATCH_CONFIDENCE


def test_new_tools_respect_permissions():
    sales = get_user("sales_de")
    assert analytics.repricing_backlog(sales, ["DE"], "2026-11", "2026-12-14").rows == []
    analyst = get_user("analyst_de")
    res = analytics.competitive_position(analyst, ALL, None, "2026-11", "2026-12-14")
    assert all(r["country"] == "DE" for r in res.rows), "越权返回了别国数据"


# ---------------- 9. 权限不足时要优雅失败, 不能崩 ----------------

def test_no_tool_crashes_for_a_user_without_cost_access():
    """
    权限层会把成本列删掉。任何假设这一列还在的计算都会 KeyError -> 500。
    失败要失败得清楚: 返回一句说明, 不是抛异常。
    """
    sales = get_user("sales_de")
    calls = {
        "margin_bridge": lambda: analytics.margin_bridge(
            sales, ["DE"], None, "2026-10", "2026-11"),
        "find_anomalies": lambda: analytics.find_anomalies(
            sales, ["DE"], "2026-11", "2026-10"),
        "repricing_backlog": lambda: analytics.repricing_backlog(
            sales, ["DE"], "2026-11", "2026-12-14"),
        "product_overview": lambda: analytics.product_overview(
            sales, ["DE"], "KP-10007", "2026-11"),
        "competitive_position": lambda: analytics.competitive_position(
            sales, ["DE"], None, "2026-11", "2026-12-14"),
    }
    broken = []
    for name, call in calls.items():
        try:
            res = call()
        except Exception as e:
            broken.append(f"{name} 抛了 {type(e).__name__}: {e}")
            continue
        # 用到成本的工具必须给出说明, 不能默默返回空
        if name in ("margin_bridge", "find_anomalies", "repricing_backlog"):
            if res.rows or not res.note:
                broken.append(f"{name} 没有说明为什么没有结果")
    assert not broken, "\n  " + "\n  ".join(broken)


def test_answer_never_raises_for_any_role_and_language():
    """端到端: 四个角色 x 三种语言 x 每类问题, 一个异常都不能有。"""
    from app.agent import answer as answer_fn
    questions = [
        "Why did the camera margin drop in Germany in November?",
        "What price anomalies are there this month?",
        "Which cost increases have we not passed on yet?",
        "How do our prices compare with competitors?",
        "What is the price of KP-10007?",
        "Who approves a 12% extra discount?",
        "blah blah unrelated",
    ]
    broken = []
    for uid in ("analyst_de", "analyst_fr", "manager_eu", "sales_de"):
        for lang in ("zh", "en", "nl"):
            for q in questions:
                try:
                    r = answer_fn(get_user(uid), q, lang)
                except Exception as e:
                    broken.append(f"{uid}/{lang}: {q!r} -> {type(e).__name__}: {e}")
                    continue
                if not r["answer"].strip():
                    broken.append(f"{uid}/{lang}: {q!r} -> 空回答")
    assert not broken, "\n  " + "\n  ".join(broken[:10])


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
