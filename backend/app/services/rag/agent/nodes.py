'''智能体节点实现。

节点一律写成"输入 state、输出 state 局部更新"的纯函数，
便于单元测试；数据库与模型通过参数注入。
'''
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.services.rag.agent.llm_bridge import AgentLLM
from app.services.rag.agent.prompts import (
    ANSWER_SYSTEM,
    ANSWER_USER,
    PLAN_SYSTEM,
    PLAN_USER,
    SUFFICIENCY_SYSTEM,
    SUFFICIENCY_USER,
    format_history,
)
from app.services.rag.agent.state import AgentState, SubQuestion
from app.services.rag.retriever import RetrievedChunk, retrieve

logger = get_logger(__name__)

#: 单个子问题最多占用的片段数
CONTEXT_PER_SUB_QUESTION = 5


def _chunk_to_dict(chunk: RetrievedChunk, sub_id: str) -> dict[str, Any]:
    '''把检索结果转成可放进 state 的字典。'''
    return {
        'chunk_id': chunk.chunk_id,
        'doc_id': chunk.doc_id,
        'doc_title': chunk.doc_title,
        'doc_no': chunk.doc_no,
        'section': chunk.section,
        'page': chunk.page,
        'content': chunk.content,
        'score': chunk.score,
        'sub_id': sub_id,
    }


def plan_node(state: AgentState, llm: AgentLLM) -> dict[str, Any]:
    '''问题改写 + 子问题拆分（合并为一次模型调用）。

    :param state: 当前状态
    :param llm: 模型端口
    :return: 状态更新
    '''
    question = state.get('question') or ''
    history = state.get('history') or []
    messages = [
        {'role': 'system', 'content': PLAN_SYSTEM},
        {
            'role': 'user',
            'content': PLAN_USER.format(
                history=format_history(history), question=question
            ),
        },
    ]
    raw, prompt_tokens, completion_tokens = llm.json(messages, max_tokens=1200, temperature=0.0)

    rewritten = str(raw.get('rewritten_question') or '').strip() or question
    sub_questions: list[SubQuestion] = []
    for index, item in enumerate(raw.get('sub_questions') or [], start=1):
        text = str(item.get('question') or '').strip()
        if not text:
            continue
        keywords = [str(k).strip() for k in (item.get('keywords') or []) if str(k).strip()]
        sub_questions.append(
            {
                'id': str(item.get('id') or f'sq{index}'),
                'question': text,
                'keywords': keywords[:6],
                'focus': str(item.get('focus') or ''),
            }
        )
    if not sub_questions:
        sub_questions = [
            {'id': 'sq1', 'question': rewritten, 'keywords': [], 'focus': ''}
        ]
    limit = max(1, int(settings.agent_max_sub_questions))
    sub_questions = sub_questions[:limit]

    logger.info(
        '智能体规划：rewritten=%s，子问题 %s 个', rewritten, len(sub_questions)
    )
    return {
        'rewritten_question': rewritten,
        'depends_on_history': bool(raw.get('depends_on_history')),
        'sub_questions': sub_questions,
        'prompt_tokens': state.get('prompt_tokens', 0) + prompt_tokens,
        'completion_tokens': state.get('completion_tokens', 0) + completion_tokens,
        'mock': llm.mock,
        'trace': [
            *state.get('trace', []),
            {'stage': 'plan', 'rewritten': rewritten, 'sub_questions': len(sub_questions)},
        ],
    }


def retrieve_node(state: AgentState, db: Session) -> dict[str, Any]:
    '''按子问题并行检索并合并片段池。

    补充检索时，被判定依据不足的子问题改用 refined_query 再检索一次。

    :param state: 当前状态
    :param db: 数据库会话
    :return: 状态更新
    '''
    sub_questions = state.get('sub_questions') or []
    kb_ids = state.get('kb_ids') or None
    top_k = state.get('top_k') or settings.retrieval_top_k
    use_rerank = state.get('use_rerank')
    refined = {
        str(item.get('sub_id')): str(item.get('refined_query') or '')
        for item in (state.get('missing') or [])
        if item.get('refined_query')
    }

    previous = state.get('sub_chunks') or {}
    merged: dict[str, list[dict[str, Any]]] = {}
    for sub in sub_questions:
        sub_id = str(sub.get('id'))
        query = refined.get(sub_id) or str(sub.get('question') or '')
        keywords = [str(k) for k in (sub.get('keywords') or [])]
        if keywords and not refined.get(sub_id):
            query = f'{query} {" ".join(keywords)}'
        try:
            chunks = retrieve(db, query, kb_ids, top_k, use_rerank)
        except Exception as exc:  # noqa: BLE001 - 检索失败不应中断整条链路
            logger.warning('子问题检索失败 sub_id=%s: %s', sub_id, exc)
            chunks = []
        bucket = list(previous.get(sub_id) or [])
        seen = {str(item.get('chunk_id')) for item in bucket}
        for chunk in chunks:
            data = _chunk_to_dict(chunk, sub_id)
            if data['chunk_id'] in seen:
                for item in bucket:
                    if item['chunk_id'] == data['chunk_id']:
                        if data['score'] > (item.get('score') or 0):
                            item.update(data)
                        break
                continue
            seen.add(data['chunk_id'])
            bucket.append(data)
        bucket.sort(key=lambda item: item.get('score') or 0, reverse=True)
        merged[sub_id] = bucket[: CONTEXT_PER_SUB_QUESTION]

    return {
        'sub_chunks': merged,
        'round': state.get('round', 0) + 1,
        'trace': [
            *state.get('trace', []),
            {'stage': 'retrieve', 'round': state.get('round', 0) + 1, 'sub_questions': len(merged)},
        ],
    }


def build_contexts_node(state: AgentState) -> dict[str, Any]:
    '''把各子问题的片段合并成全局片段池并统一编号。

    :param state: 当前状态
    :return: 状态更新
    '''
    sub_chunks = state.get('sub_chunks') or {}
    sub_questions = [str(item.get('id')) for item in (state.get('sub_questions') or [])]

    pool: list[dict[str, Any]] = []
    owner: dict[str, list[str]] = {}
    for sub_id in sub_questions:
        for item in sub_chunks.get(sub_id) or []:
            key = str(item.get('chunk_id'))
            existing = next((row for row in pool if row['chunk_id'] == key), None)
            if existing is None:
                pool.append({**item, 'sub_ids': [sub_id]})
            else:
                if sub_id not in existing['sub_ids']:
                    existing['sub_ids'].append(sub_id)
                if (item.get('score') or 0) > (existing.get('score') or 0):
                    existing['score'] = item.get('score')
    # 每个子问题至少保留一条片段，避免某个子问题被整体挤掉
    for sub_id in sub_questions:
        if not any(sub_id in row.get('sub_ids', []) for row in pool):
            for item in sub_chunks.get(sub_id) or []:
                pool.append({**item, 'sub_ids': [sub_id]})
                break

    pool.sort(key=lambda row: row.get('score') or 0, reverse=True)
    pool = pool[: max(1, settings.context_top_k)]

    contexts: list[dict[str, Any]] = []
    sub_contexts: dict[str, list[int]] = {}
    for index, row in enumerate(pool, start=1):
        contexts.append({**row, 'index': index})
        for sub_id in row.get('sub_ids', []):
            sub_contexts.setdefault(str(sub_id), []).append(index)

    return {'contexts': contexts, 'sub_contexts': sub_contexts}


def _format_contexts(contexts: list[dict[str, Any]], indexes: list[int] | None = None) -> str:
    '''把片段渲染成提示词里的上下文文本。'''
    selected = [c for c in contexts if indexes is None or c.get('index') in indexes]
    if not selected:
        return '（本次未检索到任何知识库片段）'
    lines = []
    for item in selected:
        lines.append(
            f'[S{item.get("index")}] 《{item.get("doc_title", "")}》'
            f'({item.get("doc_no", "")} {item.get("section", "")}, 第{item.get("page", 0)}页)\n'
            f'{item.get("content", "")}'
        )
    return '\n\n'.join(lines)



def _format_dict_contexts(items: list[dict[str, Any]]) -> str:
    """把某个子问题的片段池渲染成提示词文本。

    :param items: 片段字典列表
    :return: 文本
    """
    if not items:
        return '（该子问题未检索到片段）'
    lines = []
    for position, item in enumerate(items, start=1):
        lines.append(
            f'[S{position}] 《{item.get("doc_title", "")}》'
            f'({item.get("doc_no", "")} {item.get("section", "")})'
            f'\n{item.get("content", "")}'
        )
    return '\n\n'.join(lines)

def sufficiency_node(state: AgentState, llm: AgentLLM) -> dict[str, Any]:
    '''判断片段能否支撑每个子问题，并给出缺失点与补充检索式。

    :param state: 当前状态
    :param llm: 模型端口
    :return: 状态更新
    '''
    # 注意：这里读的是每个子问题自己的片段池（sub_chunks），不是全局 contexts
    # —— 全局片段池要到自检通过之后才组装。
    sub_chunks = state.get('sub_chunks') or {}
    sub_questions = state.get('sub_questions') or []

    # 快路径：每个子问题都已拿到足够片段时直接判为充分，省掉一次模型调用
    # （自检一次模型往返要 5~8 秒，是端到端延迟的主要来源之一）。
    if settings.agent_sufficiency_fast_gate:
        threshold = int(settings.agent_sufficient_min_chunks)
        if all(
            len(sub_chunks.get(str(sub.get('id'))) or []) >= threshold
            for sub in sub_questions
        ):
            return {
                'missing': [],
                'prompt_tokens': state.get('prompt_tokens', 0),
                'completion_tokens': state.get('completion_tokens', 0),
                'trace': [*state.get('trace', []), {'stage': 'sufficiency', 'fast_gate': True}],
            }

    results: list[dict[str, Any]] = []
    if any(sub_chunks.get(str(sub.get('id'))) for sub in sub_questions):
        payload = '\n\n'.join(
            f'子问题 {sub.get("id")}：{sub.get("question")}\n'
            '分配片段：\n'
            + _format_dict_contexts(sub_chunks.get(str(sub.get('id'))) or [])
            for sub in sub_questions
        )
        messages = [
            {'role': 'system', 'content': SUFFICIENCY_SYSTEM},
            {'role': 'user', 'content': SUFFICIENCY_USER.format(sub_questions=payload, contexts='').strip()},
        ]
        raw, prompt_tokens, completion_tokens = llm.json(messages, max_tokens=1200, temperature=0.0)
        by_id = {str(item.get('sub_id')): item for item in (raw.get('results') or [])}
        for sub in sub_questions:
            sub_id = str(sub.get('id'))
            item = by_id.get(sub_id) or {}
            results.append(
                {
                    'sub_id': sub_id,
                    'sufficient': bool(item.get('sufficient')),
                    'missing_points': [str(p) for p in (item.get('missing_points') or [])],
                    'refined_query': str(item.get('refined_query') or ''),
                    'best_citations': [str(c) for c in (item.get('best_citations') or [])],
                }
            )
    else:
        results = [
            {
                'sub_id': str(sub.get('id')),
                'sufficient': False,
                'missing_points': ['未检索到相关片段'],
                'refined_query': '',
                'best_citations': [],
            }
            for sub in sub_questions
        ]

    missing = [item for item in results if not item.get('sufficient')]
    return {
        'missing': missing,
        'prompt_tokens': state.get('prompt_tokens', 0) + prompt_tokens,
        'completion_tokens': state.get('completion_tokens', 0) + completion_tokens,
        'trace': [
            *state.get('trace', []),
            {'stage': 'sufficiency', 'insufficient': len(missing)},
        ],
    }


def answer_node(state: AgentState, llm: AgentLLM) -> dict[str, Any]:
    '''逐个子问题生成带引用的答案。

    :param state: 当前状态
    :param llm: 模型端口
    :return: 状态更新
    '''
    contexts = state.get('contexts') or []
    sub_questions = state.get('sub_questions') or []
    sub_contexts = state.get('sub_contexts') or {}
    missing_ids = {str(item.get('sub_id')) for item in (state.get('missing') or [])}

    answers: list[dict[str, Any]] = []
    prompt_tokens = state.get('prompt_tokens', 0)
    completion_tokens = state.get('completion_tokens', 0)
    for sub in sub_questions:
        sub_id = str(sub.get('id'))
        indexes = sub_contexts.get(sub_id) or []
        messages = [
            {'role': 'system', 'content': ANSWER_SYSTEM},
            {
                'role': 'user',
                'content': ANSWER_USER.format(
                    rewritten=state.get('rewritten_question') or sub.get('question', ''),
                    question=sub.get('question', ''),
                    contexts=_format_contexts(contexts, indexes),
                ),
            },
        ]
        text, pt, ct = llm.text(
            messages, max_tokens=1200, temperature=state.get('temperature')
        )
        prompt_tokens += pt
        completion_tokens += ct
        answers.append(
            {
                'sub_id': sub_id,
                'question': sub.get('question', ''),
                'answer': text,
                'citations': indexes,
                'abstained': sub_id in missing_ids or '未检索到' in text,
            }
        )
    return {
        'answers': answers,
        'prompt_tokens': prompt_tokens,
        'completion_tokens': completion_tokens,
        'trace': [*state.get('trace', []), {'stage': 'answer', 'count': len(answers)}],
    }
