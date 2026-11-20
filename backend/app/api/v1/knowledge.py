'''知识库接口：知识库的增删查。'''
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.models import Chunk, Document, KnowledgeBase, User
from app.db.session import get_db
from app.schemas.kb import KnowledgeBaseCreate, KnowledgeBaseOut, KnowledgeBaseUpdate

router = APIRouter(prefix='/knowledge-bases', tags=['知识库'])


def _to_out(db: Session, kb: KnowledgeBase) -> KnowledgeBaseOut:
    doc_count = db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb.id)) or 0
    chunk_count = db.scalar(select(func.count()).select_from(Chunk).where(Chunk.kb_id == kb.id)) or 0
    return KnowledgeBaseOut(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        domain=kb.domain,
        document_count=doc_count,
        chunk_count=chunk_count,
        created_at=kb.created_at,
    )


@router.get('', response_model=list[KnowledgeBaseOut], summary='知识库列表')
def list_kbs(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[KnowledgeBaseOut]:
    kbs = db.scalars(select(KnowledgeBase).order_by(KnowledgeBase.created_at.desc())).all()
    return [_to_out(db, kb) for kb in kbs]


@router.post('', response_model=KnowledgeBaseOut, status_code=status.HTTP_201_CREATED, summary='新建知识库')
def create_kb(
    payload: KnowledgeBaseCreate,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> KnowledgeBaseOut:
    exists = db.scalar(select(KnowledgeBase).where(KnowledgeBase.name == payload.name))
    if exists:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='知识库名称已存在')
    kb = KnowledgeBase(
        name=payload.name,
        description=payload.description,
        domain=payload.domain,
    )
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return _to_out(db, kb)


@router.get('/{kb_id}', response_model=KnowledgeBaseOut, summary='知识库详情')
def get_kb(
    kb_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> KnowledgeBaseOut:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识库不存在')
    return _to_out(db, kb)


@router.put('/{kb_id}', response_model=KnowledgeBaseOut, summary='更新知识库')
def update_kb(
    kb_id: str,
    payload: KnowledgeBaseUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> KnowledgeBaseOut:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识库不存在')
    for field in ('name', 'description', 'domain'):
        value = getattr(payload, field)
        if value is not None:
            setattr(kb, field, value)
    db.commit()
    db.refresh(kb)
    return _to_out(db, kb)


@router.delete('/{kb_id}', summary='删除知识库及其文档')
def delete_kb(
    kb_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识库不存在')
    db.delete(kb)
    db.commit()
    return {'ok': True}


@router.get('/{kb_id}/documents', summary='知识库下的文档列表')
def list_kb_documents(
    kb_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识库不存在')
    docs = db.scalars(select(Document).where(Document.kb_id == kb_id).order_by(Document.created_at.desc())).all()
    return [document_out(doc, kb.name) for doc in docs]


def document_out(doc: Document, kb_name: str = '') -> dict:
    '''把 Document 实体转成接口输出结构。'''
    return {
        'id': doc.id,
        'kb_id': doc.kb_id,
        'kb_name': kb_name,
        'title': doc.title,
        'filename': doc.filename,
        'source_type': doc.source_type,
        'doc_no': doc.doc_no,
        'version': doc.version,
        'status': doc.status,
        'error': doc.error,
        'chunk_count': doc.chunk_count,
        'created_at': doc.created_at,
        'indexed_at': doc.indexed_at,
    }
