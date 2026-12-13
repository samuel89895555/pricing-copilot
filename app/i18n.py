"""
多语言。文案和词表的唯一来源是 data/strings.json,
插件那边读的是同一个文件 (通过 extension/build_data.py 打包进 data.js)。
这样翻译不会两边不同步。
"""

import json
import re
from functools import lru_cache
from pathlib import Path

STRINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "strings.json"
DEFAULT_LANG = "zh"


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(STRINGS_PATH.read_text(encoding="utf-8"))


def languages() -> list[dict]:
    return _data()["languages"]


def lang_codes() -> list[str]:
    return [x["code"] for x in languages()]


def norm(lang: str | None) -> str:
    return lang if lang in _data()["template"] else DEFAULT_LANG


def t(lang: str, key: str, **params) -> str:
    """取一条模板文案并填入 {占位符}。"""
    s = _data()["template"][norm(lang)].get(key)
    if s is None:
        return key
    for k, v in params.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def ui(lang: str, key: str) -> str:
    return _data()["ui"].get(norm(lang), {}).get(key, key)


def examples(lang: str) -> list[str]:
    return _data()["examples"].get(norm(lang), _data()["examples"][DEFAULT_LANG])


def lexicon() -> dict:
    return _data()["lexicon"]


# ------------------------------------------------------------------
# 词表相关的小工具, rag.py 和 agent.py 共用
# ------------------------------------------------------------------

_LATIN = re.compile(r"^[\u0000-ɏ ]+$")


def is_latin(s: str) -> bool:
    return bool(_LATIN.match(s))


def word_in(needle: str, haystack_lower: str) -> bool:
    """
    拉丁字母的词用词边界匹配, 避免 "set" 命中 "opzetten";
    中日韩字符不分词, 用子串匹配。
    """
    if is_latin(needle):
        return bool(re.search(rf"(?<![a-z]){re.escape(needle)}(?![a-z])",
                              haystack_lower))
    return needle in haystack_lower
