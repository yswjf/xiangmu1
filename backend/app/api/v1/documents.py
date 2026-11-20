'''文档接口：上传、文本入库、分块预览、状态轮询、删除。'''
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.v1.knowledge import document_out
from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import Chunk, Document, KnowledgeBase, User
from app.db.session import SessionLocal, get_db
from app.schemas.kb import DocumentOut, IngestStatus, TextDocumentCreate
from app.services.doc_parser import detect_source_type

logger = get_logger(__name__)
router = APIRouter(prefix='/documents', tags=['文档'])

ALLOWED_SUFFIX = {'.md', '.markdown', '.txt', '.csv', '.pdf', '.docx', '.doc'}


def dispatch_ingest(document_id: str) -> str:
    '''优先走 Celery 异步索引；队列不可用时退化为进程内同步索引。'''
    try:
        from app.workers.tasks import ingest_document_task

        ingest_document_task.delay(document_id)
        return 'queued'
    except Exception as exc:  # noqa: BLE001
        logger.warning('任务队列不可用，改为同步索引: %s', exc)
        from app.services.ingest import ingest_document

        with SessionLocal() as db:
            try:
                ingest_document(db, document_id)
            except Exception:  # noqa: BLE001
                logger.exception('同步索引失败 doc_id=%s', document_id)
        return 'sync'


@router.post('', response_model=DocumentOut, status_code=status.HTTP_201_CREATED, summary='上传文档')
async def upload_document(
    file: UploadFile = File(...),
    kb_id: str = Form(...),
    doc_no: str = Form(''),
    version: str = Form(''),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> DocumentOut:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识库不存在')
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in ALLOWED_SUFFIX:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅支持 md/txt/csv/pdf/docx 文件')
    content = await file.read()
    upload_dir = Path(settings.upload_dir) / kb_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / f'{uuid.uuid4().hex}{suffix}'
    target.write_bytes(content)

    document = Document(
        kb_id=kb_id,
        title=file.filename or target.name,
        filename=file.filename or target.name,
        source_type=detect_source_type(target),
        doc_no=doc_no,
        version=version,
        status='pending',
        source_path=str(target),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    dispatch_ingest(document.id)
    return DocumentOut.model_validate(document)


@router.post('/text', response_model=DocumentOut, status_code=status.HTTP_201_CREATED, summary='以纯文本新增文档')
def create_text_document(
    payload: TextDocumentCreate,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> DocumentOut:
    if db.get(KnowledgeBase, payload.kb_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识库不存在')
    if not payload.content.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='文档内容不能为空')
    document = Document(
        kb_id=payload.kb_id,
        title=payload.title or '未命名文档',
        filename=payload.title or '未命名文档',
        source_type='text',
        doc_no=payload.doc_no,
        version=payload.version,
        status='pending',
        raw_text=payload.content,
        sha256=hashlib.sha256(payload.content.encode('utf-8')).hexdigest(),
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    dispatch_ingest(document.id)
    return DocumentOut.model_validate(document)


@router.get('', summary='文档列表')
def list_documents(
    kb_id: str = '',
    status_filter: str = Query('', alias='status'),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    query = select(Document).order_by(Document.created_at.desc())
    if kb_id:
        query = query.where(Document.kb_id == kb_id)
    if status_filter:
        query = query.where(Document.status == status_filter)
    docs = db.scalars(query).all()
    names = {kb.id: kb.name for kb in db.scalars(select(KnowledgeBase)).all()}
    return [document_out(doc, names.get(doc.kb_id, '')) for doc in docs]


@router.get('/{document_id}', response_model=DocumentOut, summary='文档详情')
def get_document(
    document_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> DocumentOut:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文档不存在')
    return DocumentOut.model_validate(document)


@router.get('/{document_id}/chunks', summary='文档分块预览')
def get_document_chunks(
    document_id: str,
    limit: int = 200,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文档不存在')
    chunks = db.scalars(
        select(Chunk).where(Chunk.doc_id == document_id).order_by(Chunk.ordinal).limit(limit)
    ).all()
    return [
        {
            'id': chunk.id,
            'doc_id': chunk.doc_id,
            'doc_title': document.title,
            'ordinal': chunk.ordinal,
            'section': chunk.section,
            'page': chunk.page,
            'content': chunk.content,
            'token_count': chunk.token_count,
        }
        for chunk in chunks
    ]


@router.get('/{document_id}/status', response_model=IngestStatus, summary='索引状态轮询')
def get_document_status(
    document_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> IngestStatus:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文档不存在')
    return IngestStatus(
        document_id=document.id,
        status=document.status,
        chunk_count=document.chunk_count,
        error=document.error,
    )


@router.post('/{document_id}/reindex', summary='重建索引')
def reindex_document(
    document_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文档不存在')
    document.status = 'pending'
    db.commit()
    mode = dispatch_ingest(document.id)
    return {'ok': True, 'mode': mode, 'document_id': document.id}


@router.delete('/{document_id}', summary='删除文档')
def delete_document(
    document_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文档不存在')
    db.delete(document)
    db.commit()
    return {'ok': True}
