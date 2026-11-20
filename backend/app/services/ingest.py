"""文档入库流水线：解析 -> 切块 -> 向量化 -> 写入 pgvector。"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Document
from app.services import doc_parser
from app.services.rag.chunking import chunk_text
from app.services.rag.embedding import get_embedding_provider
from app.services.rag.store import upsert_document_chunks

logger = get_logger(__name__)


def compute_sha256(content: bytes | str) -> str:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(data).hexdigest()


def ingest_document(db: Session, document_id: str) -> int:
    """处理单个文档，返回写入的分块数量。失败时抛出异常并把状态置为 failed。"""
    document = db.get(Document, document_id)
    if document is None:
        raise ValueError(f"文档不存在: {document_id}")

    try:
        document.status = "parsing"
        document.error = ""
        db.commit()

        if document.raw_text:
            text = document.raw_text
        elif document.source_path:
            text = doc_parser.extract_text(document.source_path)
        else:
            raise ValueError("文档既没有原文也没有文件路径，无法解析")

        if not text.strip():
            raise ValueError("解析结果为空")

        document.status = "indexing"
        db.commit()

        chunks = chunk_text(text)
        if not chunks:
            raise ValueError("切块结果为空")

        provider = get_embedding_provider()
        embeddings = provider.embed([c.content for c in chunks])

        count = upsert_document_chunks(db, document.id, document.kb_id, chunks, embeddings)

        document.status = "ready"
        document.chunk_count = count
        document.indexed_at = datetime.now(timezone.utc)
        document.error = ""
        db.commit()
        logger.info("文档入库完成 doc_id=%s chunks=%s provider=%s", document.id, count, provider.name)
        return count
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        document = db.get(Document, document_id)
        if document is not None:
            document.status = "failed"
            document.error = str(exc)[:500]
            db.commit()
        logger.exception("文档入库失败 doc_id=%s", document_id)
        raise
