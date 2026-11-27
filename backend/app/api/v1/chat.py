"""智能问答接口：同步问答、SSE 流式问答与会话管理。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import json
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.logging import get_logger
from app.db.models import ChatMessage, Conversation, User
from app.db.session import SessionLocal, get_db
from app.schemas.chat import ChatAnswer, ChatMessageOut, ChatRequest, ConversationOut

logger = get_logger(__name__)

chat_router = APIRouter(prefix="/chat", tags=["智能问答"])
conversation_router = APIRouter(prefix="/conversations", tags=["会话"])

router = APIRouter()
router.include_router(chat_router)
router.include_router(conversation_router)

#: 参与多轮上下文的最近消息条数
HISTORY_LIMIT = 10


def _sse(event: dict) -> str:
    """把事件字典序列化为 SSE 报文。

    :param event: 事件数据
    :return: ``event: message\\ndata: {...}\\n\\n`` 形式的文本
    """
    return f"event: message\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


def _resolve_conversation(db: Session, user: User, payload: ChatRequest) -> Conversation:
    """获取或创建会话。

    :param db: 数据库会话
    :param user: 当前登录用户
    :param payload: 问答请求
    :return: 会话实体
    :raises HTTPException: 指定会话不存在时抛出 404
    """
    if payload.conversation_id:
        conversation = db.get(Conversation, payload.conversation_id)
        if conversation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
        # 会话作用域：请求未指定时沿用会话已保存的知识库范围，
        # 请求指定时以请求为准（用户切换了检索范围）。
        if payload.kb_ids:
            if list(conversation.kb_ids or []) != list(payload.kb_ids):
                conversation.kb_ids = list(payload.kb_ids)
                db.commit()
        return conversation
    conversation = Conversation(
        title=(payload.question or "")[:30],
        kb_ids=list(payload.kb_ids or []),
        created_by=user.username,
    )
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


def _load_history(db: Session, conversation_id: str) -> list[dict]:
    """读取会话的历史消息，供大模型作为上下文。

    :param db: 数据库会话
    :param conversation_id: 会话主键
    :return: ``[{'role': ..., 'content': ...}]`` 列表
    """
    messages = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .limit(HISTORY_LIMIT)
    ).all()
    history = [{"role": m.role, "content": m.content or ""} for m in messages]
    return history


def _persist_messages(
    db: Session,
    conversation_id: str,
    question: str,
    answer: str,
    citations: list[dict] | None = None,
) -> ChatMessage:
    """把用户提问与助手回答写入会话。

    :param db: 数据库会话
    :param conversation_id: 会话主键
    :param question: 用户提问
    :param answer: 助手回答
    :param citations: 引用列表
    :return: 助手消息实体
    """
    # 显式写入时间戳：数据库端 now() 是事务时间戳，同一事务里的两条消息
    # 时间戳完全相同，会导致历史消息顺序不确定（用户问与助手答可能颠倒）。
    now = datetime.now(timezone.utc)
    db.add(
        ChatMessage(
            conversation_id=conversation_id,
            role="user",
            content=question,
            created_at=now,
        )
    )
    assistant = ChatMessage(
        conversation_id=conversation_id,
        role="assistant",
        content=answer,
        citations=list(citations or []),
        created_at=now + timedelta(microseconds=1),
    )
    db.add(assistant)
    db.commit()
    db.refresh(assistant)
    return assistant


@chat_router.post("", response_model=ChatAnswer, summary="智能问答")
def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChatAnswer:
    """基于知识库检索生成回答，并把问答写入会话。

    :param payload: 问答请求
    :param db: 数据库会话
    :param user: 当前登录用户
    :return: 问答结果
    """
    from app.services.rag.pipeline import answer_question

    conversation = _resolve_conversation(db, user, payload)
    history = _load_history(db, conversation.id)
    if payload.history:
        # 请求显式带了历史：以请求为准，并与库内历史合并去重
        merged = list(history) + list(payload.history)
        history = merged[-HISTORY_LIMIT:]
    answer = answer_question(
        db,
        payload.question,
        kb_ids=list(payload.kb_ids or conversation.kb_ids or []) or None,
        history=history,
        top_k=payload.top_k,
        use_rerank=payload.use_rerank,
        temperature=payload.temperature,
    )
    citations = [dict(c) for c in (answer.citations or [])]
    message = _persist_messages(db, conversation.id, payload.question, answer.answer or "", citations)
    return ChatAnswer(
        answer=answer.answer or "",
        citations=citations,
        conversation_id=conversation.id,
        message_id=message.id,
        elapsed_ms=answer.elapsed_ms,
        llm_model=answer.llm_model,
        prompt_tokens=answer.prompt_tokens,
        completion_tokens=answer.completion_tokens,
        mock=answer.mock,
    )


@chat_router.post("/stream", summary="流式问答（SSE）")
def chat_stream(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """以 SSE 推送检索引用、增量文本与结束事件，并落库完整回答。

    :param payload: 问答请求
    :param db: 数据库会话（用于创建会话）
    :param user: 当前登录用户
    :return: SSE 流式响应
    """
    from app.services.rag.pipeline import stream_answer

    conversation = _resolve_conversation(db, user, payload)
    conversation_id = conversation.id
    history = _load_history(db, conversation_id)

    def event_source() -> Iterator[str]:
        """产出 SSE 事件并在结束后落库。"""
        answer_parts: list[str] = []
        citations: list[dict] = []
        final_answer = ""
        try:
            with SessionLocal() as sdb:
                for event in stream_answer(
                    sdb,
                    payload.question,
                    kb_ids=list(payload.kb_ids or []) or None,
                    history=history,
                    top_k=payload.top_k,
                    use_rerank=payload.use_rerank,
                    temperature=payload.temperature,
                ):
                    event_type = event.get("type", "")
                    if event_type == "citations":
                        citations = [dict(c) for c in (event.get("citations") or [])]
                        out = {
                            "type": "citations",
                            "citations": citations,
                            "conversation_id": conversation_id,
                        }
                    elif event_type == "delta":
                        content = event.get("content", "") or ""
                        answer_parts.append(content)
                        out = {"type": "delta", "content": content}
                    else:
                        out = dict(event)
                        if event_type == "done":
                            final_answer = event.get("answer", "") or "".join(answer_parts)
                            out["answer"] = final_answer
                            out["conversation_id"] = conversation_id
                    yield _sse(out)
                if not final_answer:
                    final_answer = "".join(answer_parts)
                if final_answer:
                    _persist_messages(sdb, conversation_id, payload.question, final_answer, citations)
        except Exception as exc:  # noqa: BLE001 - 流式异常以 error 事件告知前端
            logger.exception("流式问答失败 conversation_id=%s: %s", conversation_id, exc)
            yield _sse({"type": "error", "message": str(exc)})

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@conversation_router.get("", response_model=list[ConversationOut], summary="会话列表")
def list_conversations(
    limit: int = 50,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[ConversationOut]:
    """列出最近的会话。

    :param limit: 返回条数上限
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 会话列表
    """
    conversations = db.scalars(
        select(Conversation).order_by(Conversation.created_at.desc()).limit(limit)
    ).all()
    return [ConversationOut.model_validate(c) for c in conversations]


@conversation_router.get(
    "/{conversation_id}/messages",
    response_model=list[ChatMessageOut],
    summary="会话消息列表",
)
def list_messages(
    conversation_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[ChatMessageOut]:
    """返回指定会话的全部消息。

    :param conversation_id: 会话主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 消息列表
    :raises HTTPException: 会话不存在时抛出 404
    """
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    messages = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at)
    ).all()
    return [ChatMessageOut.model_validate(m) for m in messages]


@conversation_router.delete("/{conversation_id}", summary="删除会话")
def delete_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    """删除会话及其消息。

    :param conversation_id: 会话主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 操作结果
    :raises HTTPException: 会话不存在时抛出 404
    """
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    db.delete(conversation)
    db.commit()
    return {"ok": True}
