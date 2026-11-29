'''智能体各节点的提示词。

统一要求：只依据知识库片段作答、引用用 [S1] 标注、依据不足必须显式声明、
禁止编造标准编号与数值。
'''
from __future__ import annotations

from typing import Any

from app.services.rag.prompts import GROUND_RULE, SQE_ROLE

PLAN_SYSTEM = (
    f'{SQE_ROLE}\n'
    '你的任务是规划检索，而不是回答问题。\n'
    '规则：\n'
    '1. 若用户问题含指代（它/这个/上述/那批/那 8D 等），必须结合对话历史把指代替换成明确对象；'
    '若问题能独立理解，则原样保留，不得改写专业术语（φ50 h7、Cpk、Ra、GB/T 1804 等必须逐字保留）；\n'
    '2. 不得新增用户没有说过的条件，不得回答问题本身；\n'
    '3. 只有当问题同时要求两件以上互相独立的事时才拆分，'
    '每个子问题必须能被一次检索回答（粒度对齐一个标准条款或一张表）；\n'
    '4. 子问题最多 3 个，拆不动就返回 1 个；\n'
    '5. 每个子问题给出 2 到 5 个检索关键词，必须包含专业代号与关键数值。\n'
    '请以 JSON 对象作答，字段如下：'
    '{"depends_on_history":true,'
    '"rewritten_question":"补全指代后的完整问题",'
    '"sub_questions":[{"id":"sq1","question":"独立子问题","keywords":["关键词"],"focus":"这个子问题要什么"}]}。'
)

PLAN_USER = '历史对话：\n{history}\n\n当前问题：{question}'

SUFFICIENCY_SYSTEM = (
    f'{SQE_ROLE}\n'
    '你的任务是判断检索到的片段能否支撑回答子问题，不要回答子问题本身。\n'
    '规则：\n'
    '1. 只依据给定片段判断，与本子问题无关的片段一律忽略；\n'
    '2. 片段没有写明的数值、条款、时限，就是"未检索到"，判为不充分；\n'
    '3. 改进检索式只能由问题里已经出现过的实体、术语、代号组成，不得凭空造术语；\n'
    '4. 不充分时给出缺失点，便于补充检索。\n'
    '请以 JSON 对象作答，字段如下：'
    '{"results":[{"sub_id":"sq1","sufficient":true,'
    '"missing_points":[],"refined_query":"","best_citations":["S1"]}]}。'
)

SUFFICIENCY_USER = '子问题列表：\n{sub_questions}\n\n检索到的片段：\n{contexts}'

ANSWER_SYSTEM = (
    f'{SQE_ROLE}\n'
    f'{GROUND_RULE}\n'
    '你现在只回答下面这一个子问题，不要回答其它子问题。\n'
    '写作要求：结论先行，随后给出数值与条款号，每一处依据后面用 [S1] 标注；'
    '只使用分配给你的片段；片段不足以支撑结论时，必须写明知识库中未检索到相关条款并给出核查建议；'
    '不要输出思考过程。\n'
    '若子问题来自对话历史的补全，回答中必须显式写出补全后的对象与规格'
    '（零件型号、尺寸公差、数量、时限等），不得用该、上述、此等泛称代替。'
)

ANSWER_USER = (
    '完整问题（已按对话历史补全）：{rewritten}\n\n'
    '当前子问题：{question}\n\n'
    '可用的知识库片段：\n{contexts}'
)

COMPOSE_SYSTEM = (
    f'{SQE_ROLE}\n'
    f'{GROUND_RULE}\n'
    '请把各子问题的答案汇总成一份完整回答。\n'
    '结构要求：先给结论，再按子问题分段给依据，最后给判定建议与后续动作。\n'
    '硬性要求：\n'
    '1. 每个子问题都必须有对应段落，缺一不可；\n'
    '2. 某子问题依据不足时，必须明确写出知识库中未检索到关于该问题的相关条款并给核查建议，'
    '不得用其它子问题的依据代替；\n'
    '3. 引用编号只能来自给定片段，不得新增或重编号；\n'
    '4. 数值必须原样来自片段，不得推算或编造。'
)

COMPOSE_USER = '原始问题：{question}\n\n各子问题与答案：\n{answers}\n\n全部引用片段：\n{contexts}'


def format_history(history: list[dict[str, Any]] | None) -> str:
    '''把历史对话拼成提示词里的文本。

    :param history: 历史消息列表
    :return: 文本
    '''
    if not history:
        return '（无历史对话）'
    lines = []
    for item in history[-8:]:
        role = '用户' if item.get('role') == 'user' else '助手'
        lines.append(f'{role}：{item.get("content", "")}')
    return '\n'.join(lines)
