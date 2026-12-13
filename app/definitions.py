"""
指标定义层。

JD 的核心句是 "define the right context – the relevant data, definitions and
business logic – and let an LLM process that context"。这个模块就是 definitions
那一块。

一条原则: **一个指标只在一个地方被定义。**
  - analytics.py 算出来的每个数字字段, 在 context/definitions.json 里都有定义
  - 模型拿到数字的同时拿到对应的定义, 所以它不用猜 margin 是按净价还是标价算的
  - tests 里有一条检查: 没有定义的数字字段不允许出现在工具结果里

这样做解决的是一个真实问题: 定价团队最常吵的不是数字算错了,
而是两个人说的 "margin" 根本不是同一个东西。
"""

import json
from functools import lru_cache
from pathlib import Path

DEFINITIONS_PATH = (Path(__file__).resolve().parent.parent
                    / "context" / "definitions.json")

# 这些键是标识符或维度, 不是需要定义的指标
NON_METRIC_KEYS = {
    "sku", "name", "category", "brand", "tier", "country", "month",
    "flag", "detail", "policy", "citation", "doc_id", "heading", "updated",
    "supplier", "competitor", "effective_date", "announced_date",
    "collected_date", "status", "total_effect", "n_products",
    "month_from", "month_to", "countries", "total_findings", "by_flag",
    "thresholds", "as_of", "new_products_effect", "lost_products_effect",
    "gross_margin_from", "gross_margin_to",
}

# 这些字段里装的是计数或配置, 它们的键不是指标名, 不要往里钻
OPAQUE_CONTAINERS = {"by_flag", "thresholds", "evidence"}


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(DEFINITIONS_PATH.read_text(encoding="utf-8"))


def all_metrics() -> dict:
    return _data()["metrics"]


def get(metric: str) -> dict | None:
    return _data()["metrics"].get(metric)


def collect_keys(obj, found: set | None = None) -> set:
    """递归找出一个工具结果里出现过的所有字段名。"""
    if found is None:
        found = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(k)
            if k not in OPAQUE_CONTAINERS:
                collect_keys(v, found)
    elif isinstance(obj, list):
        for item in obj:
            collect_keys(item, found)
    return found


def describe(obj) -> dict:
    """
    给一份工具结果, 返回它用到的那些指标的定义。
    只返回用到的, 不是整本字典 —— 上下文要精准, 不是越多越好。
    """
    metrics = all_metrics()
    used = collect_keys(obj) & set(metrics)
    return {k: metrics[k] for k in sorted(used)}


def undefined_metrics(obj) -> set:
    """工具结果里出现了、但没有定义的数字字段。测试用。"""
    keys = collect_keys(obj)
    numeric = set()
    _walk_numeric(obj, numeric)
    return (numeric & keys) - set(all_metrics()) - NON_METRIC_KEYS


def _walk_numeric(obj, out: set) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in OPAQUE_CONTAINERS:
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.add(k)
            else:
                _walk_numeric(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _walk_numeric(item, out)
