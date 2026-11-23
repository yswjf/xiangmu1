'''知识闭环接口：质量事件沉淀为知识条目、问答反馈转评测用例。'''
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.models import KnowledgePublication, QaFeedback, User
from app.db.session import get_db
from app.schemas.alerts import FeedbackIn, FeedbackOut, PublicationOut, PublishIn

router = APIRouter(prefix='/loop', tags=['知识闭环'])


@router.get('/publications', summary='知识沉淀记录')
def list_publications(
    source_type: str = '',
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    '''列出已沉淀的知识条目与重复检测结果。'''
    from app.services.knowledge_loop import publication_to_dict

    query = select(KnowledgePublication).order_by(KnowledgePublication.created_at.desc())
    if source_type:
        query = query.where(KnowledgePublication.source_type == source_type)
    rows = db.scalars(query).all()
    return [publication_to_dict(item) for item in rows]


@router.post('/publish', summary='把质量事件沉淀为知识条目')
def publish(
    payload: PublishIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    '''生成案例 Markdown、去重并建立向量索引，之后可被问答检索引用。'''
    from app.services.knowledge_loop import publish_to_knowledge

    try:
        return publish_to_knowledge(
            db,
            payload.source_type,
            payload.source_id,
            payload.kb_id,
            title=payload.title,
            actor=user.username,
            allow_duplicate=payload.allow_duplicate,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post('/feedback', response_model=FeedbackOut, status_code=status.HTTP_201_CREATED, summary='提交问答反馈')
def submit_feedback(
    payload: FeedbackIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FeedbackOut:
    '''记录点赞点踩，作为评测集扩充的来源。'''
    feedback = QaFeedback(
        message_id=payload.message_id or None,
        conversation_id=payload.conversation_id or None,
        question=payload.question,
        answer=payload.answer,
        rating=payload.rating,
        comment=payload.comment,
        user=user.username,
        citations=payload.citations,
    )
    db.add(feedback)
    db.commit()
    db.refresh(feedback)
    return FeedbackOut.model_validate(feedback)


@router.get('/feedback', summary='问答反馈列表')
def list_feedback(
    rating: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    '''列出反馈记录。'''
    query = select(QaFeedback).order_by(QaFeedback.created_at.desc()).limit(limit)
    if rating:
        query = query.where(QaFeedback.rating == rating)
    return [
        {
            'id': item.id,
            'message_id': item.message_id,
            'conversation_id': item.conversation_id,
            'question': item.question,
            'answer': item.answer,
            'rating': item.rating,
            'comment': item.comment,
            'user': item.user,
            'converted_case_id': item.converted_case_id,
            'created_at': item.created_at,
        }
        for item in db.scalars(query).all()
    ]


@router.post('/feedback/{feedback_id}/to-eval-case', summary='反馈转评测用例')
def to_eval_case(
    feedback_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''把一条反馈转成评测用例，扩充评测集。'''
    from app.services.knowledge_loop import feedback_to_eval_case

    try:
        case = feedback_to_eval_case(db, feedback_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {
        'id': case.id,
        'question': case.question,
        'expected_answer': case.expected_answer,
        'expected_doc_ids': case.expected_doc_ids,
        'category': case.category,
        'enabled': case.enabled,
    }
