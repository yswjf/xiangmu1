'''智能体对外门面：把 LangGraph 的执行结果包装成问答结果或 SSE 事件流。'''
from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.services.rag.agent.graph import build_agent_graph
from app.services.rag.agent.llm_bridge import AgentLLM
from app.services.rag.agent.prompts import COMPOSE_SYSTEM, COMPOSE_USER
from app.services.rag.agent.state import AgentState

logger = get_logger(__name__)


@dataclass(slots=True)
class AgentResult:
    '''智能体问答结果。'''

    answer: str = ''
    citations: list[dict] = field(default_factory=list)
    llm_model: str = ''
    prompt_tokens: int = 0
    completion_tokens: int = 0
    mock: bool = False
    elapsed_ms: int = 0
    sub_questions: list[str] = field(default_factory=list)
    rounds: int = 0
    degraded: bool = False


def _run(
    db: Session,
    question: str,
    kb_ids: list[str] | None,
    history: list | None,
    top_k: int | None,
    use_rerank: bool | None,
    temperature: float | None = None,
) -> tuple[AgentState, AgentLLM]:
    '''跑一遍智能体图。

    :return: (最终状态, 模型端口)
    '''
    llm = AgentLLM()
    graph = build_agent_graph(db, llm)
    initial: AgentState = {
        'question': question,
        'history': history or [],
        'kb_ids': kb_ids or [],
        'top_k': top_k,
        'use_rerank': use_rerank,
        'temperature': temperature,
        'sub_chunks': {},
        'round': 0,
        'trace': [],
    }
    final = graph.invoke(initial)
    return final, llm


def _citations(state: AgentState) -> list[dict]:
    '''把片段池转成引用列表。'''
    citations = []
    for item in state.get('contexts') or []:
        citations.append(
            {
                'index': item.get('index'),
                'chunk_id': item.get('chunk_id', ''),
                'doc_id': item.get('doc_id', ''),
                'doc_title': item.get('doc_title', ''),
                'doc_no': item.get('doc_no', ''),
                'section': item.get('section', ''),
                'page': item.get('page', 0),
                'snippet': (item.get('content') or '')[:200],
                'score': round(float(item.get('score') or 0.0), 6),
            }
        )
    return citations


def _answers_text(state: AgentState) -> str:
    '''把各子问题答案拼成可读的中间结果。'''
    lines = []
    for item in state.get('answers') or []:
        lines.append(f'【{item.get("question", "")}】\n{item.get("answer", "")}')
    return '\n\n'.join(lines)


def _fast_path(state: AgentState) -> str:
    '''单子问题且依据充分时直接采用该子问题的答案，省一次模型调用。

    :param state: 当前状态
    :return: 答案文本，空字符串表示不可走快路径
    '''
    answers = state.get('answers') or []
    if len(answers) != 1:
        return ''
    if state.get('missing'):
        return ''
    return str(answers[0].get('answer') or '')


def _compose(state: AgentState, llm: AgentLLM) -> tuple[str, int, int]:
    '''汇总各子问题答案成最终回答。

    :return: (答案, prompt_tokens, completion_tokens)
    '''
    fast = _fast_path(state)
    if fast and settings.agent_fast_path:
        return fast, 0, 0
    contexts = '\n\n'.join(
        f'[S{item.get("index")}] 《{item.get("doc_title", "")}》'
        f'({item.get("doc_no", "")} {item.get("section", "")})\n{item.get("content", "")}'
        for item in (state.get('contexts') or [])
    )
    messages = [
        {'role': 'system', 'content': COMPOSE_SYSTEM},
        {
            'role': 'user',
            'content': COMPOSE_USER.format(
                question=state.get('question', ''),
                answers=_answers_text(state),
                contexts=contexts or '（本次未检索到任何知识库片段）',
            ),
        },
    ]
    return llm.text(messages, max_tokens=2000, temperature=state.get('temperature'))


def answer(
    db: Session,
    question: str,
    kb_ids: list[str] | None = None,
    history: list | None = None,
    top_k: int | None = None,
    use_rerank: bool | None = None,
    temperature: float | None = None,
) -> AgentResult:
    '''执行一次智能体问答。

    :param db: 数据库会话
    :param question: 用户问题
    :param kb_ids: 限定知识库范围
    :param history: 历史对话
    :param top_k: 召回数量
    :param use_rerank: 是否启用重排
    :return: 问答结果
    '''
    started = time.perf_counter()
    state, llm = _run(db, question, kb_ids, history, top_k, use_rerank, temperature)
    text, prompt_tokens, completion_tokens = _compose(state, llm)
    elapsed = int((time.perf_counter() - started) * 1000)
    logger.info(
        '智能体问答完成，用时 %sms，子问题 %s，检索轮次 %s',
        elapsed,
        len(state.get('sub_questions') or []),
        state.get('round', 0),
    )
    return AgentResult(
        answer=text,
        citations=_citations(state),
        llm_model='mock' if llm.mock else settings.llm_model,
        prompt_tokens=state.get('prompt_tokens', 0) + prompt_tokens,
        completion_tokens=state.get('completion_tokens', 0) + completion_tokens,
        mock=llm.mock,
        elapsed_ms=elapsed,
        sub_questions=[str(item.get('question', '')) for item in (state.get('sub_questions') or [])],
        rounds=state.get('round', 0),
        degraded=bool(state.get('missing')),
    )


def stream(
    db: Session,
    question: str,
    kb_ids: list[str] | None = None,
    history: list | None = None,
    top_k: int | None = None,
    use_rerank: bool | None = None,
    temperature: float | None = None,
) -> Iterator[dict]:
    '''流式执行智能体问答，产出 SSE 事件字典。

    事件类型：citations（检索结果）、status（阶段进度）、delta（增量文本）、
    done（结束）、error（异常）。
    '''
    started = time.perf_counter()
    try:
        state, llm = _run(db, question, kb_ids, history, top_k, use_rerank)
    except Exception as exc:  # noqa: BLE001 - 兜底成 error 事件
        logger.exception('智能体执行失败：%s', exc)
        yield {'type': 'error', 'message': str(exc)}
        return

    citations = _citations(state)
    yield {'type': 'citations', 'citations': citations}
    yield {
        'type': 'status',
        'stage': 'answer',
        'detail': f'已拆分为 {len(state.get("sub_questions") or [])} 个子问题，检索 {state.get("round", 0)} 轮',
    }

    fast = _fast_path(state)
    parts: list[str] = []
    prompt_tokens = state.get('prompt_tokens', 0)
    completion_tokens = state.get('completion_tokens', 0)
    if fast and settings.agent_fast_path:
        parts.append(fast)
        yield {'type': 'delta', 'content': fast}
    else:
        contexts = '\n\n'.join(
            f'[S{item.get("index")}] 《{item.get("doc_title", "")}》'
            f'({item.get("doc_no", "")} {item.get("section", "")})\n{item.get("content", "")}'
            for item in (state.get('contexts') or [])
        )
        messages = [
            {'role': 'system', 'content': COMPOSE_SYSTEM},
            {
                'role': 'user',
                'content': COMPOSE_USER.format(
                    question=state.get('question', ''),
                    answers=_answers_text(state),
                    contexts=contexts or '（本次未检索到任何知识库片段）',
                ),
            },
        ]
        for piece, pt, ct in llm.stream_text(
            messages, max_tokens=2000, temperature=state.get('temperature')
        ):
            parts.append(piece)
            prompt_tokens += pt
            completion_tokens += ct
            yield {'type': 'delta', 'content': piece}

    elapsed = int((time.perf_counter() - started) * 1000)
    yield {
        'type': 'done',
        'answer': ''.join(parts),
        'elapsed_ms': elapsed,
        'mock': llm.mock,
        'llm_model': 'mock' if llm.mock else settings.llm_model,
        'citations': citations,
        'sub_questions': [str(item.get('question', '')) for item in (state.get('sub_questions') or [])],
        'rounds': state.get('round', 0),
        'prompt_tokens': prompt_tokens,
        'completion_tokens': completion_tokens,
    }
