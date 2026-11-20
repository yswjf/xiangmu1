"""Celery 后台任务：文档解析与向量化入库。"""
from __future__ import annotations

from app.core.logging import get_logger
from app.db.session import SessionLocal
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="app.workers.tasks.ingest_document_task")
def ingest_document_task(document_id: str) -> dict:
    """解析并索引单个文档。

    :param document_id: 待入库的文档主键
    :return: 包含 document_id 与写入分块数量的字典
    :raises Exception: 入库失败时记录日志并向上抛出，交由 Celery 重试/记录
    """
    from app.services.ingest import ingest_document

    try:
        with SessionLocal() as db:
            chunks = ingest_document(db, document_id)
        logger.info("文档入库任务完成 document_id=%s chunks=%s", document_id, chunks)
        return {"document_id": document_id, "chunks": chunks}
    except Exception as exc:  # noqa: BLE001 - 记录后原样抛出，保留失败现场
        logger.exception("文档入库任务失败 document_id=%s: %s", document_id, exc)
        raise


__all__ = ["ingest_document_task"]
