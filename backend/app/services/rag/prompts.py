'''提示词模板：质检问答、缺陷分析、SPC 解读、质量报告。

统一约束三点。其一，只允许基于给定知识库片段作答，禁止编造标准编号与条款。
其二，引用必须使用 S1、S2 形式标注来源编号。
其三，检索不到依据时必须明确说明知识库中未检索到相关条款。
'''
from __future__ import annotations

from typing import Any

#: 角色设定，资深制造业质量工程师
SQE_ROLE = (
    '你是一名资深的制造业质量工程师，'
    '熟悉机加工、装配与统计过程控制，'
    '熟悉国际质量管理体系标准与汽车行业质量体系要求。'
)

#: 通用引用与防幻觉约束
GROUND_RULE = (
    '严格规则：'
    '1. 只能依据下面提供的知识库片段作答，禁止编造标准编号、条款号或数值；'
    '2. 每一处依据后面用 [S1]、[S2] 标注来源编号；'
    '3. 若片段不足以支撑结论，必须明确写出知识库中未检索到相关条款，并给出核查建议；'
    '4. 不要输出与问题无关的内容。'
)


def format_contexts(contexts: list[dict]) -> str:
    '''把检索片段拼装成带编号的上下文文本，供提示词使用。'''
    blocks: list[str] = []
    for index, context in enumerate(contexts or [], start=1):
        text = context.get('text')
        if not text:
            title = context.get('doc_title') or ''
            doc_no = context.get('doc_no') or ''
            section = context.get('section') or ''
            page = context.get('page') or 0
            content = context.get('content') or ''
            text = f'[S{index}] 《{title}》({doc_no} {section}, 第{page}页)\n{content}'
        blocks.append(text)
    return '\n\n'.join(blocks) if blocks else '（本次未检索到任何知识库片段）'


def qa_messages(question: str, contexts: list[dict]) -> list[dict]:
    '''质检问答提示词。'''
    system = (
        f'{SQE_ROLE}\n'
        f'{GROUND_RULE}\n'
        '回答结构：结论先行、标准依据、判定建议、后续动作。'
        '涉及公差判定时，必须给出上限值、下限值与边界值处理方式；'
        '涉及 SPC 时，必须说明控制限来源与判异规则。'
    )
    user = f'知识库片段：\n{format_contexts(contexts)}\n\n问题：{question}'
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]


def qa_stream_messages(question: str, contexts: list[dict]) -> list[dict]:
    '''流式质检问答提示词（在问答基础上要求分段输出，便于流式渲染）。'''
    messages = qa_messages(question, contexts)
    messages[0]['content'] += '请直接给出结论，不要输出思考过程。'
    return messages


def defect_analysis_messages(payload: dict, contexts: list[dict]) -> list[dict]:
    '''缺陷根因分析提示词，要求输出严格 JSON。'''
    data = payload or {}
    system = (
        f'{SQE_ROLE}\n'
        f'{GROUND_RULE}\n'
        '请以 JSON 对象作答，字段如下：'
        '{"five_why":[{"step":"Why1","reason":"...","citation_ids":["S1"]}],'
        '"fishbone":{"人":[{"factor":"...","cause":"...","citation_ids":["S1"]}],'
        '"机":[],"料":[],"法":[],"环":[],"测":[]},'
        '"root_cause":"...",'
        '"capa":[{"action":"...","type":"纠正","owner":"...","due":"...","effectiveness":"...","citation_ids":["S1"]}]}。'
        '要求：five_why 至少五步且逐步逼近根本原因；鱼骨图六类（人机料法环测）每类给出一到三条可能原因；'
        'capa 至少三条且区分纠正措施与预防措施；引用编号只能来自给定片段。'
    )
    facts = '\n'.join(
        f'- {key}: {value}'
        for key, value in data.items()
        if key in {'defect_type', 'phenomenon', 'product', 'line', 'batch_no', 'quantity', 'ng_count', 'pass_rate'}
        and value not in (None, '', 0)
    )
    user = f'质量问题描述：\n{facts}\n\n知识库片段：\n{format_contexts(contexts)}'
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]


def spc_narrative_messages(summary: dict, contexts: list[dict]) -> list[dict]:
    '''SPC 结果解读提示词，要求输出 JSON。'''
    system = (
        f'{SQE_ROLE}\n'
        f'{GROUND_RULE}\n'
        '请以 JSON 对象作答，字段如下：'
        '{"narrative":"一段过程能力与控制图结论的中文解读",'
        '"risks":["风险点"],'
        '"actions":["建议动作"],'
        '"citations":["S1"]}。'
        '解读必须点明：CPK 所处水平、是否存在判异规则命中、超差风险以及优先处理方向。'
    )
    import json

    user = (
        'SPC 统计结果：\n'
        + json.dumps(summary or {}, ensure_ascii=False, default=str)
        + f'\n\n知识库片段：\n{format_contexts(contexts)}'
    )
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]


REPORT_SECTION_HINT = {
    '8d': '按 D1 团队、D2 问题描述、D3 临时遏制、D4 根本原因、D5 永久纠正措施、D6 实施验证、D7 预防再发、D8 关闭与表彰 组织。',
    'spc': '按 数据概览、过程能力、控制图结论、改善建议 组织。',
    'inspection': '按 检验汇总、不良 Top、判定明细、结论与放行建议 组织。',
    'capa': '按 问题描述、根因分析、纠正预防措施、验证方式 组织。',
}


def report_messages(report_type: str, payload: dict, contexts: list[dict]) -> list[dict]:
    '''质量报告生成提示词，要求输出 JSON。'''
    import json

    hint = REPORT_SECTION_HINT.get(report_type, '按 背景、分析、结论、建议 组织。')
    system = (
        f'{SQE_ROLE}\n'
        f'{GROUND_RULE}\n'
        '请以 JSON 对象作答，字段如下：'
        '{"title":"报告标题",'
        '"sections":[{"key":"d1","title":"章节标题","content":"正文（可用 Markdown 列表）"}],'
        '"conclusion":"总体结论",'
        '"citations":["S1"]}。'
        f'章节要求：{hint}'
        '所有统计数字必须直接引用输入数据，禁止自行编造数值。'
    )
    user = (
        f'报告类型：{report_type}\n'
        '输入数据：\n'
        + json.dumps(payload or {}, ensure_ascii=False, default=str)
        + f'\n\n知识库片段：\n{format_contexts(contexts)}'
    )
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]


def ncr_assessment_messages(ncr: dict, contexts: list[dict]) -> list[dict]:
    '''不合格品处置评估提示词，要求输出 JSON。'''
    import json

    system = (
        f'{SQE_ROLE}\n'
        f'{GROUND_RULE}\n'
        '请以 JSON 对象作答，字段如下：'
        '{"severity":"CR|MA|MI",'
        '"severity_reason":"严重度判定理由",'
        '"impact_scope":"影响范围评估（涉及批次、产线、特性、数量）",'
        '"containment":["临时遏制措施"],'
        '"disposition":"rework|repair|concession|scrap",'
        '"disposition_reason":"处置方案理由",'
        '"need_8d":true,'
        '"actions":["建议后续动作"],'
        '"citations":["S1"]}。'
        '要求：严重度只能取 CR（致命）、MA（严重）、MI（轻微）；'
        '处置方式只能取 rework（返工）、repair（返修）、concession（让步接收）、scrap（报废）；'
        '严重度与处置方式必须依据知识库中的分级规则与处置条款，'
        '若知识库未规定，必须写出知识库中未检索到相关条款并给出建议核查动作；'
        '引用编号只能来自给定片段。'
    )
    user = (
        '不合格品信息：\n'
        + json.dumps(ncr or {}, ensure_ascii=False, default=str)
        + f'\n\n知识库片段：\n{format_contexts(contexts)}'
    )
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]


def alert_interpret_messages(alert: dict, contexts: list[dict]) -> list[dict]:
    '''预警解读提示词，要求输出 JSON。'''
    import json

    system = (
        f'{SQE_ROLE}\n'
        f'{GROUND_RULE}\n'
        '请以 JSON 对象作答，字段如下：'
        '{"interpretation":"对告警的结论式解读",'
        '"causes":["可能的根因假设"],'
        '"actions":[{"action":"处置动作","priority":"high|medium|low","owner":"建议责任角色","citation_ids":["S1"]}],'
        '"need_ncr":true,'
        '"citations":["S1"]}。'
        '解读必须点明：该告警的统计口径（样本量、阈值、对比基准）、'
        '对质量风险的判断以及优先处理方向；'
        '若知识库未检索到对应条款，必须明确写出并建议人工确认。'
    )
    user = (
        '告警信息：\n'
        + json.dumps(alert or {}, ensure_ascii=False, default=str)
        + f'\n\n知识库片段：\n{format_contexts(contexts)}'
    )
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]
