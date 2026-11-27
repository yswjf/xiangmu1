'''LangGraph 图编排。

节点顺序：规划 -> 检索 -> 充分性自检 ->（依据不足时回到检索）-> 组装上下文 -> 逐子问题作答。

自环上限由 ``settings.agent_max_rounds`` 控制，避免无限重试。
'''
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.services.rag.agent.llm_bridge import AgentLLM
from app.services.rag.agent.nodes import (
    answer_node,
    build_contexts_node,
    plan_node,
    retrieve_node,
    sufficiency_node,
)
from app.services.rag.agent.state import AgentState

logger = get_logger(__name__)


def _route(state: AgentState) -> str:
    '''决定是补充检索还是进入作答。

    :param state: 当前状态
    :return: 'retry' 或 'build'
    '''
    missing = state.get('missing') or []
    rounds = state.get('round', 0)
    if missing and rounds < int(settings.agent_max_rounds):
        return 'retry'
    return 'build'


def build_agent_graph(db: Session, llm: AgentLLM):
    '''构建并编译智能体图。

    :param db: 数据库会话
    :param llm: 模型端口
    :return: 编译后的图
    '''
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(AgentState)
    graph.add_node('plan', lambda state: plan_node(state, llm))
    graph.add_node('retrieve', lambda state: retrieve_node(state, db))
    graph.add_node('sufficiency', lambda state: sufficiency_node(state, llm))
    graph.add_node('build_contexts', build_contexts_node)
    graph.add_node('answer', lambda state: answer_node(state, llm))

    graph.add_edge(START, 'plan')
    graph.add_edge('plan', 'retrieve')
    graph.add_edge('retrieve', 'sufficiency')
    graph.add_conditional_edges(
        'sufficiency', _route, {'retry': 'retrieve', 'build': 'build_contexts'}
    )
    graph.add_edge('build_contexts', 'answer')
    graph.add_edge('answer', END)
    return graph.compile()
