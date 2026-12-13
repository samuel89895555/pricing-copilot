"""
RAG 检索层。

流程: 读文档 -> 按标题切块 -> 向量化 -> 检索 -> 按权限过滤 -> 返回带来源的片段

关于 embedding:
  这里默认用 TF-IDF (scikit-learn), 好处是完全离线、没有依赖、跑得快,
  缺点是它只看字面词汇, 换一种说法就可能搜不到。
  生产环境应该换成真正的 embedding 模型, 见 EMBEDDING_BACKEND 的说明。

关于权限:
  过滤发生在打分之前 (_candidates)。用户无权看的文档不会参与检索,
  也就不会进入模型的上下文。
"""

import re
from dataclasses import dataclass
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from . import i18n
from .auth import User

POLICY_DIR = Path(__file__).resolve().parent.parent / "data" / "policies"

# 相关度低于这个分数就认为"没找到", 宁可拒答也不要编
MIN_SCORE = 0.12

EMBEDDING_BACKEND = "tfidf"   # 换成真模型时, 在 PolicyIndex 里替换向量化方式

# ------------------------------------------------------------------
# 跨语言查询扩展
#
# TF-IDF 只比对字面词。中文或荷兰语提问对英文文档, 一个词都对不上,
# 所以用 data/strings.json 里的词表把它们翻成英文再去检索。
# 插件那边读的是同一张表。
#
# 这是 lexical search 的常规补丁, 不是正式方案:
# 换成多语言 embedding 模型就不需要这张表了。
# ------------------------------------------------------------------


def expand_query(query: str) -> str:
    """把查询里的中文 / 荷兰语术语补上英文同义词, 让字面检索也能跨语言。"""
    low = query.lower()
    extra = [en for term, en in i18n.lexicon()["glossary"].items()
             if not term.startswith("_") and i18n.word_in(term, low)]
    return query + " " + " ".join(extra) if extra else query


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    heading: str
    text: str
    countries: list
    audience: list
    updated: str

    def citation(self) -> str:
        return f"{self.doc_id} · {self.title} · {self.heading}"


def _parse_front_matter(raw: str):
    """解析文件开头 --- 之间的元数据。"""
    meta, body = {}, raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = parts[2]
    return meta, body


def _split_by_heading(body: str):
    """按 ## 标题切块。每块保留自己的标题, 这样引用时能说清在哪一节。"""
    blocks, heading, buf = [], "Introduction", []
    for line in body.splitlines():
        if line.startswith("## "):
            if "".join(buf).strip():
                blocks.append((heading, "\n".join(buf).strip()))
            heading = line[3:].strip()
            buf = []
        elif line.startswith("# "):
            continue
        else:
            buf.append(line)
    if "".join(buf).strip():
        blocks.append((heading, "\n".join(buf).strip()))
    return blocks


def load_chunks() -> list[Chunk]:
    chunks = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        meta, body = _parse_front_matter(path.read_text(encoding="utf-8"))
        countries = [c.strip() for c in meta.get("countries", "ALL").split(",")]
        audience = [a.strip() for a in meta.get("audience", "").split(",") if a.strip()]
        for i, (heading, text) in enumerate(_split_by_heading(body)):
            chunks.append(Chunk(
                chunk_id=f"{meta.get('doc_id', path.stem)}#{i}",
                doc_id=meta.get("doc_id", path.stem),
                title=meta.get("title", path.stem),
                heading=heading,
                text=text,
                countries=countries,
                audience=audience,
                updated=meta.get("updated", ""),
            ))
    return chunks


class PolicyIndex:
    def __init__(self):
        self.chunks = load_chunks()
        # 标题重复两次, 相当于给标题更高的权重 (常见做法)
        corpus = [f"{c.title} {c.heading} {c.heading} {c.text}" for c in self.chunks]
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            stop_words="english",
            ngram_range=(1, 2),
            sublinear_tf=True,
        )
        self.matrix = self.vectorizer.fit_transform(corpus)

    def _visible(self, user: User, countries: list[str]) -> list[int]:
        """先按权限筛出候选, 再打分。"""
        out = []
        for i, c in enumerate(self.chunks):
            if c.audience and user.role not in c.audience:
                continue
            if "ALL" not in c.countries and not set(c.countries) & set(countries):
                continue
            out.append(i)
        return out

    def search(self, user: User, query: str, countries: list[str],
               top_k: int = 3) -> list[dict]:
        candidates = self._visible(user, countries)
        if not candidates:
            return []

        q = self.vectorizer.transform([expand_query(query)])
        scores = cosine_similarity(q, self.matrix[candidates]).ravel()

        ranked = sorted(zip(candidates, scores), key=lambda t: -t[1])[:top_k]
        hits = []
        for idx, score in ranked:
            if score < MIN_SCORE:
                continue
            c = self.chunks[idx]
            hits.append({
                "chunk_id": c.chunk_id,
                "doc_id": c.doc_id,
                "title": c.title,
                "heading": c.heading,
                "updated": c.updated,
                "score": round(float(score), 3),
                "text": c.text,
                "citation": c.citation(),
            })
        return hits


_INDEX: PolicyIndex | None = None


def get_index() -> PolicyIndex:
    global _INDEX
    if _INDEX is None:
        _INDEX = PolicyIndex()
    return _INDEX


def search_policies(user: User, query: str, countries: list[str],
                    top_k: int = 3) -> list[dict]:
    return get_index().search(user, query, countries, top_k)
