'''知识闭环单元测试（纯函数，不依赖数据库）。'''
from __future__ import annotations

from app.services.knowledge_loop import build_case_from_feedback, build_ncr_markdown

NCR = {
    'code': 'NCR-20261123-A1B2',
    'title': '传动轴外径超差',
    'product': '传动轴',
    'line': 'CNC-01',
    'batch_no': 'B20260302-A',
    'defect_type': 'DIM-01',
    'characteristic': '外径 φ50 h7',
    'severity': 'MA',
    'quantity': 200,
    'ng_quantity': 3,
    'disposition': 'rework',
    'phenomenon': '外径实测 50.026mm 超出上限 50.025mm。',
    'root_cause': '刀具补偿漂移',
    'disposition_note': '返工后 100% 复检',
}

EVENTS = [
    {
        'created_at': '2026-11-23 10:00:00',
        'from_status_label': '草稿',
        'to_status_label': '已提交',
        'actor': '张三',
        'note': '提交评审',
    },
    {
        'created_at': '2026-11-23 11:00:00',
        'from_status_label': '已提交',
        'to_status_label': '已隔离',
        'actor': '李四',
        'note': '隔离 3 件',
    },
]


def test_markdown_contains_key_sections():
    text = build_ncr_markdown(NCR, EVENTS)
    assert '# NCR-20261123-A1B2' in text
    assert '问题描述' in text
    assert '影响范围分析' in text
    assert '处置过程' in text
    assert '根因与纠正措施' in text
    assert '刀具补偿漂移' in text


def test_markdown_includes_events_table_rows():
    text = build_ncr_markdown(NCR, EVENTS)
    assert '| 时间 | 状态变化 | 操作人 | 备注 |' in text
    assert '提交评审' in text
    assert '隔离 3 件' in text


def test_markdown_without_assessment_or_impact():
    text = build_ncr_markdown(NCR, [])
    assert '（未计算）' in text
    assert '（暂无流转记录）' in text
    assert '依据引用' not in text


def test_markdown_includes_assessment_and_citations():
    text = build_ncr_markdown(
        NCR,
        EVENTS,
        {'severity': 'MA', 'severity_reason': '超出量 4%', 'containment': ['隔离'], 'actions': ['复测']},
        {'summary': '同批次 3 项不合格', 'isolation': {'suggested_quantity': 6, 'reason': '按系数放大'}},
        [{'index': 1, 'doc_title': '缺陷判定与处置手册', 'doc_no': 'HB-001', 'section': '6.2'}],
    )
    assert '处置评估' in text
    assert '超出量 4%' in text
    assert '建议隔离：6 件' in text
    assert '[S1] 《缺陷判定与处置手册》' in text


def test_build_case_from_feedback_positive():
    payload = build_case_from_feedback(
        {
            'question': '外径超差如何判定',
            'answer': '按闭区间判定',
            'rating': 1,
            'citations': [{'index': 1, 'doc_id': 'doc-1'}, {'index': 2, 'doc_id': 'doc-2'}],
        }
    )
    assert payload['question'] == '外径超差如何判定'
    assert payload['expected_answer'] == '按闭区间判定'
    assert payload['expected_doc_ids'] == ['doc-1', 'doc-2']
    assert payload['enabled'] is True


def test_build_case_from_feedback_negative_keeps_answer_empty():
    payload = build_case_from_feedback(
        {'question': 'Q', 'answer': 'A', 'rating': -1, 'citations': []}
    )
    assert payload['expected_answer'] == ''
    assert payload['expected_doc_ids'] == []
    assert payload['category'] == '反馈沉淀'
