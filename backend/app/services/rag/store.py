"""分块存储层：向量化写入 + 稠密/关键词检索。

- 写入前先删除该文档的旧分块（幂等 upsert），并用 jieba 分词在 Python 侧生成
  ``tsvector`` 文本，避免依赖数据库方言差异；
- 稠密检索使用 pgvector 的余弦距离运算符 ``<=>``；
- 关键词检索使用 PostgreSQL 全文检索 ``to_tsquery('simple', ...)`` + ``ts_rank``。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import Float, cast, delete, func, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Chunk
from app.services.rag.chunking import TextChunk, tokenize_text

logger = get_logger(__name__)

#: 只保留字母、数字、下划线、小数点与中文的 token
#: （小数点必须保留：50.026 这类数值是尺寸判定问题的关键检索词）
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.一-鿿]+$")

#: 独立数值 token（如 50.026、0.001、25）
_NUMERIC_RE = re.compile(r"\d+(?:\.\d+)?")

#: 字母与数字混合的型号 token（如 h7、IT01、Ra1.6、2768）
_ALNUM_RE = re.compile(r"[A-Za-z]+\d[\d.]*")

#: 查询 token 最大数量（信息量排序后截断，避免高频虚词挤占额度）
MAX_QUERY_TOKENS = 16

#: 中文停用词：这些词几乎出现在每个制造业句子里，参与 OR 召回只会带来噪声
STOPWORDS: frozenset[str] = frozenset(
    """
    的 了 和 与 或 是 在 有 为 对 把 被 从 到 及 以及 等 哪些 什么 怎么 怎样 如何 是否 可以 需要 应该
    我们 你们 他们 这个 那个 这些 那些 一下 一个 一些 请问 请 帮我 告诉 知道 吗 呢 啊 吧 哦 嗯
    如果 因为 所以 但是 而且 然后 就是 还是 已经 没有 不是 的话 什么情况 什么样 怎么办 怎么样
    """.split()
)

#: 制造业常见符号与中文写法对照：原始符号会被正则丢弃，先归一化成中文词
SYMBOL_ALIASES: dict[str, str] = {
    "φ": "直径",
    "Φ": "直径",
    "⌀": "直径",
    "±": "正负",
    "℃": "温度",
    "°C": "温度",
    "μ": "微米",
    "µ": "微米",
    "um": "微米",
    "Ra": "粗糙度",
    "∥": "平行度",
    "⊥": "垂直度",
    "◎": "同轴度",
    "↗": "跳动",
}


def normalize_query(text: str) -> str:
    """把查询串里的符号与中文写法做归一化。

    jieba 分词与 tsquery 都无法处理 φ、±、℃ 这类符号，直接丢弃会让
    "φ50 h7" 只剩下 "50 h7"，检索精度明显下降，因此先做符号归一。

    :param text: 原始查询
    :return: 归一化后的查询
    """
    if not text:
        return ""
    result = text
    for symbol, alias in SYMBOL_ALIASES.items():
        if symbol in result:
            result = result.replace(symbol, alias)
    return result

#: 关键词检索默认返回的 rank_score 分母基数（与 RRF k 保持同量级）
RANK_SCORE_BASE = 60


def _build_tsv(content: str) -> str:
    """用 jieba 分词生成 tsvector 文本（空格连接）。"""
    return " ".join(tokenize_text(content or ""))


def _safe_tokens(query: str) -> list[str]:
    """把查询串切分成安全的 tsquery token。

    过滤掉 ``&|!():*`` 等 tsquery 语法字符，只保留字母数字下划线与中文，
    最多保留 :data:`MAX_QUERY_TOKENS` 个。
    """
    normalized = normalize_query(query or "")
    candidates: list[str] = []

    def _add(token: str) -> None:
        token = token.strip().strip(".")
        if not token or len(token) > 24:
            return
        if not _TOKEN_RE.match(token):
            return
        if token.lower() in STOPWORDS:
            return
        if token not in candidates:
            candidates.append(token)

    for raw in tokenize_text(normalized):
        _add(raw)
    # jieba 会把 50.026、Ra1.6 这类切碎，这里从原串补回数值与型号 token
    for raw in _NUMERIC_RE.findall(normalized):
        _add(raw)
    for raw in _ALNUM_RE.findall(normalized):
        _add(raw)

    # 信息量排序：含数字的优先、长度长的优先、纯汉字单字排最后
    def _weight(token: str) -> tuple[int, int]:
        has_digit = 1 if any(ch.isdigit() for ch in token) else 0
        return (has_digit, len(token))

    ordered = sorted(candidates, key=_weight, reverse=True)
    return ordered[:MAX_QUERY_TOKENS]


def upsert_document_chunks(
    db: Session,
    doc_id: str,
    kb_id: str,
    chunks: list[TextChunk],
    embeddings: list[list[float]],
) -> int:
    """删除该文档旧分块后批量写入，返回写入条数。

    同时用 jieba 分词生成 ``tsv``（tsvector）字段，供全文检索使用。
    """
    delete_document_chunks(db, doc_id)

    if not chunks:
        return 0

    rows: list[dict[str, Any]] = []
    for idx, chunk in enumerate(chunks):
        embedding = embeddings[idx] if idx < len(embeddings) else None
        rows.append(
            {
                "doc_id": doc_id,
                "kb_id": kb_id,
                "ordinal": chunk.ordinal,
                "section": chunk.section,
                "page": chunk.page,
                "content": chunk.content,
                "token_count": chunk.token_count,
                "embedding": embedding,
                "tsv": _build_tsv(chunk.content),
            }
        )

    db.bulk_insert_mappings(Chunk, rows)
    db.flush()
    logger.info("文档 %s 写入分块 %s 条（kb=%s）", doc_id, len(rows), kb_id)
    return len(rows)


def delete_document_chunks(db: Session, doc_id: str) -> None:
    """删除指定文档的所有分块。"""
    db.execute(delete(Chunk).where(Chunk.doc_id == doc_id))
    db.flush()


def dense_search(
    db: Session,
    embedding: list[float],
    kb_ids: list[str] | None,
    top_k: int,
    min_similarity: float = 0.0,
) -> list[tuple[Chunk, float]]:
    """余弦距离检索（``embedding <=> :vec``），返回 ``[(chunk, similarity=1-distance)]``。

    :param min_similarity: 最低相似度，低于该值的片段视为不相关直接丢弃
    """
    if not embedding or top_k <= 0:
        return []

    distance = Chunk.embedding.op("<=>")(list(embedding))
    # cast 成 Float，避免结果处理器按 vector 类型去解析距离值
    stmt = select(Chunk, cast(distance, Float).label("distance"))
    if kb_ids:
        stmt = stmt.where(Chunk.kb_id.in_(list(kb_ids)))
    stmt = stmt.order_by(distance.asc()).limit(top_k)

    rows = db.execute(stmt).all()
    # 相似度在 Python 侧换算，避免 1.0 - distance 让 SQLAlchemy 把常量按 vector 类型绑定
    results = [(row[0], 1.0 - float(row[1])) for row in rows]
    if min_similarity > 0:
        results = [item for item in results if item[1] >= min_similarity]
    return results


def keyword_search(
    db: Session,
    query: str,
    kb_ids: list[str] | None,
    top_k: int,
    min_match: int = 1,
) -> list[tuple[Chunk, float]]:
    """jieba 分词 -> ``to_tsquery('simple', 'tok1 | tok2 | ...')`` 检索 tsv。

    返回 ``[(chunk, rank_score=1/(60+rank))]``，``rank`` 从 1 开始。

    :param min_match: 片段至少要命中几个查询词才被召回，用于过滤只蹭到一个
        高频词的噪声片段
    """
    if top_k <= 0:
        return []

    tokens = _safe_tokens(query)
    if not tokens:
        return []

    tsquery = func.to_tsquery("simple", " | ".join(tokens))
    rank = func.ts_rank(Chunk.tsv, tsquery)

    stmt = select(Chunk, rank.label("rank"))
    if kb_ids:
        stmt = stmt.where(Chunk.kb_id.in_(list(kb_ids)))
    stmt = stmt.order_by(rank.desc()).limit(top_k)

    rows = db.execute(stmt).all()
    results: list[tuple[Chunk, float]] = []
    required = max(1, min_match)
    for rank, row in enumerate(rows, start=1):
        if required > 1 and not _hit_enough(row[0], tokens, required):
            continue
        results.append((row[0], 1.0 / (RANK_SCORE_BASE + rank)))
    return results


def _hit_enough(chunk: Chunk, tokens: list[str], required: int) -> bool:
    """判断分块命中的查询词数量是否达标。

    ts_rank 是加权得分而不是命中词数，直接用它做阈值判断会误杀；
    这里解析 tsvector 文本（形如 ``'直径':3 '50':2``）统计命中词数。

    :param chunk: 分块
    :param tokens: 查询词列表
    :param required: 至少要命中的词数
    :return: 是否达标
    """
    tsv_text = getattr(chunk, 'tsv', '') or ''
    if not tsv_text:
        return False
    lowered = tsv_text.lower()
    hits = 0
    for token in tokens:
        if f"'{token.lower()}'" in lowered:
            hits += 1
            if hits >= required:
                return True
    return False
