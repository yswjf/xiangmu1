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

#: 只保留字母、数字、下划线与中文的 token
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_一-鿿]+$")

#: 查询 token 最大数量
MAX_QUERY_TOKENS = 30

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
    tokens: list[str] = []
    for raw in tokenize_text(query or ""):
        token = raw.strip()
        if not token or not _TOKEN_RE.match(token):
            continue
        if token not in tokens:
            tokens.append(token)
        if len(tokens) >= MAX_QUERY_TOKENS:
            break
    return tokens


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
) -> list[tuple[Chunk, float]]:
    """余弦距离检索（``embedding <=> :vec``），返回 ``[(chunk, similarity=1-distance)]``。"""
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
    return [(row[0], 1.0 - float(row[1])) for row in rows]


def keyword_search(
    db: Session,
    query: str,
    kb_ids: list[str] | None,
    top_k: int,
) -> list[tuple[Chunk, float]]:
    """jieba 分词 -> ``to_tsquery('simple', 'tok1 | tok2 | ...')`` 检索 tsv。

    返回 ``[(chunk, rank_score=1/(60+rank))]``，``rank`` 从 1 开始。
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
    return [(row[0], 1.0 / (RANK_SCORE_BASE + i)) for i, row in enumerate(rows, start=1)]
