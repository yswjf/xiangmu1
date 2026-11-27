'''RAG 问答流水线：检索 -> 组装上下文 -> 调用大模型 -> 输出带引用的答案。'''
from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.services.rag.llm import get_llm_client
from app.services.rag.prompts import qa_messages, qa_stream_messages
from app.services.rag.retriever import RetrievedChunk, retrieve

logger = get_logger(__name__)


@dataclass(slots=True)
class RAGAnswer:
    '''一次问答的结果。'''

    answer: str = ''
    citations: list[dict] = field(default_factory=list)
    llm_model: str = ''
    prompt_tokens: int = 0
    completion_tokens: int = 0
    mock: bool = False
    elapsed_ms: int = 0


def _build_contexts(chunks: list[RetrievedChunk]) -> list[dict]:
    '''把检索结果转换为提示词上下文。'''
    contexts: list[dict] = []
    for index, chunk in enumerate(chunks or [], start=1):
        content = chunk.content or ''
        text = f'[S{index}] 《{chunk.doc_title}》({chunk.doc_no} {chunk.section}, 第{chunk.page}页)\n{content}'
        contexts.append(
            {
                'index': index,
                'chunk_id': chunk.chunk_id,
                'doc_id': chunk.doc_id,
                'doc_title': chunk.doc_title,
                'doc_no': chunk.doc_no,
                'section': chunk.section,
                'page': chunk.page,
                'content': content,
                'text': text,
                'score': chunk.score,
            }
        )
    return contexts


def _build_citations(chunks: list[RetrievedChunk]) -> list[dict]:
    '''把检索结果转换为引用列表。'''
    citations: list[dict] = []
    for index, chunk in enumerate(chunks or [], start=1):
        citations.append(
            {
                'index': index,
                'chunk_id': chunk.chunk_id,
                'doc_id': chunk.doc_id,
                'doc_title': chunk.doc_title,
                'doc_no': chunk.doc_no,
                'section': chunk.section,
                'page': chunk.page,
                'snippet': (chunk.content or '')[:200],
                'score': round(float(chunk.score or 0.0), 6),
            }
        )
    return citations


def _history_messages(history: list | None) -> list[dict]:
    '''把历史对话转换成消息列表，最多保留最近 4 条。'''
    messages: list[dict] = []
    for item in (history or [])[-4:]:
        if isinstance(item, dict):
            role = item.get('role')
            content = item.get('content')
        else:
            role = getattr(item, 'role', None)
            content = getattr(item, 'content', None)
        if role in {'user', 'assistant'} and content:
            messages.append({'role': role, 'content': content})
    return messages


def _legacy_answer_question(
    db: Session,
    question: str,
    kb_ids: list[str] | None = None,
    history: list | None = None,
    top_k: int | None = None,
    use_rerank: bool | None = None,
    temperature: float | None = None,
) -> RAGAnswer:
    '''执行一次带引用的问答。

    :param db: 数据库会话
    :param question: 用户问题
    :param kb_ids: 限定知识库范围
    :param history: 历史对话
    :param top_k: 召回数量
    :param use_rerank: 是否启用重排
    :return: 问答结果
    '''
    started = time.perf_counter()
    chunks = retrieve(db, question, kb_ids, top_k, use_rerank)
    citations = _build_citations(chunks)
    contexts = _build_contexts(chunks)

    messages = qa_messages(question, contexts)
    history_messages = _history_messages(history)
    if history_messages:
        messages = [messages[0], *history_messages, messages[1]]

    client = get_llm_client()
    response = client.chat(messages)
    elapsed = int((time.perf_counter() - started) * 1000)
    logger.info('问答完成，用时 %sms，引用 %s 条', elapsed, len(citations))
    return RAGAnswer(
        answer=response.content,
        citations=citations,
        llm_model=response.model,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
        mock=response.mock,
        elapsed_ms=elapsed,
    )


def _legacy_stream_answer(
    db: Session,
    question: str,
    kb_ids: list[str] | None = None,
    history: list | None = None,
    top_k: int | None = None,
) -> Iterator[dict]:
    '''流式问答。

    依次产出三类事件：citations 引用、delta 增量文本、done 结束。

    :param db: 数据库会话
    :param question: 用户问题
    :param kb_ids: 限定知识库范围
    :param history: 历史对话
    :param top_k: 召回数量
    :return: 事件字典迭代器
    '''
    started = time.perf_counter()
    chunks: list[RetrievedChunk] = []
    try:
        chunks = retrieve(db, question, kb_ids, top_k, None)
    except Exception as exc:  # noqa: BLE001
        logger.warning('流式问答检索失败: %s', exc)

    citations = _build_citations(chunks)
    yield {'type': 'citations', 'citations': citations}

    contexts = _build_contexts(chunks)
    messages = qa_stream_messages(question, contexts)
    history_messages = _history_messages(history)
    if history_messages:
        messages = [messages[0], *history_messages, messages[1]]

    client = get_llm_client()
    parts: list[str] = []
    try:
        for piece in client.stream(messages):
            parts.append(piece)
            yield {'type': 'delta', 'content': piece}
    except Exception as exc:  # noqa: BLE001
        logger.exception('流式问答失败: %s', exc)
        yield {'type': 'error', 'message': str(exc)}
        return

    elapsed = int((time.perf_counter() - started) * 1000)
    yield {
        'type': 'done',
        'answer': ''.join(parts),
        'elapsed_ms': elapsed,
        'mock': client.mock,
        'llm_model': 'mock' if client.mock else client.model,
        'citations': citations,
    }


def answer_question(
    db: Session,
    question: str,
    kb_ids: list[str] | None = None,
    history: list | None = None,
    top_k: int | None = None,
    use_rerank: bool | None = None,
    temperature: float | None = None,
) -> RAGAnswer:
    """执行一次带引用的问答。

    开启 ``AGENT_ENABLED`` 时走 LangGraph 智能体（改写 + 拆分 + 自检 + 逐子问题作答），
    否则退回原始的单轮检索问答链路。

    :param db: 数据库会话
    :param question: 用户问题
    :param kb_ids: 限定知识库范围
    :param history: 历史对话
    :param top_k: 召回数量
    :param use_rerank: 是否启用重排
    :return: 问答结果
    """
    if settings.agent_enabled:
        from app.services.rag.agent.service import answer as agent_answer

        result = agent_answer(db, question, kb_ids, history, top_k, use_rerank, temperature)
        return RAGAnswer(
            answer=result.answer,
            citations=result.citations,
            llm_model=result.llm_model,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            mock=result.mock,
            elapsed_ms=result.elapsed_ms,
        )
    return _legacy_answer_question(db, question, kb_ids, history, top_k, use_rerank)


def stream_answer(
    db: Session,
    question: str,
    kb_ids: list[str] | None = None,
    history: list | None = None,
    top_k: int | None = None,
    use_rerank: bool | None = None,
    temperature: float | None = None,
) -> Iterator[dict]:
    """流式执行带引用的问答。

    :param db: 数据库会话
    :param question: 用户问题
    :param kb_ids: 限定知识库范围
    :param history: 历史对话
    :param top_k: 召回数量
    :param use_rerank: 是否启用重排（智能体链路下透传给检索层）
    :return: 事件字典迭代器
    """
    if settings.agent_enabled:
        from app.services.rag.agent.service import stream as agent_stream

        yield from agent_stream(db, question, kb_ids, history, top_k, use_rerank, temperature)
        return
    yield from _legacy_stream_answer(db, question, kb_ids, history, top_k)
