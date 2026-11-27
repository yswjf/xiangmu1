'''智能体状态定义。

状态用 LangGraph 的 TypedDict 表达；片段正文统一放在 contexts 里，
子问题只保存片段下标，避免状态膨胀。
'''
from __future__ import annotations

from typing import Any, TypedDict


class SubQuestion(TypedDict):
    '''一个可独立检索的子问题。'''

    id: str
    question: str
    keywords: list[str]
    focus: str


class AgentState(TypedDict, total=False):
    '''智能体在图内传递的状态。'''

    # ---- 输入 ----
    question: str
    history: list[dict[str, Any]]
    kb_ids: list[str]
    top_k: int | None
    use_rerank: bool | None
    temperature: float | None

    # ---- 中间产物 ----
    rewritten_question: str
    depends_on_history: bool
    sub_questions: list[SubQuestion]
    contexts: list[dict[str, Any]]
    sub_contexts: dict[str, list[int]]
    sub_chunks: dict[str, list[dict[str, Any]]]
    missing: list[dict[str, Any]]
    answers: list[dict[str, Any]]
    round: int
    trace: list[dict[str, Any]]
    prompt_tokens: int
    completion_tokens: int
    mock: bool
    degraded: bool
