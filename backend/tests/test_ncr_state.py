'''不合格品状态机单元测试（纯函数，不依赖数据库）。'''
from __future__ import annotations

from app.services.quality.ncr import (
    NCR_ACTION_LABELS,
    NCR_STATUS_LABELS,
    NCR_TRANSITIONS,
    NCRStateError,
    allowed_actions,
    next_status,
)


def test_transition_table_is_consistent():
    for source, mapping in NCR_TRANSITIONS.items():
        assert source in NCR_STATUS_LABELS, f'未知状态 {source}'
        for action, target in mapping.items():
            assert action in NCR_ACTION_LABELS, f'未知动作 {action}'
            assert target in NCR_STATUS_LABELS, f'未知目标状态 {target}'


def test_next_status_follows_table():
    for source, mapping in NCR_TRANSITIONS.items():
        for action, target in mapping.items():
            assert next_status(source, action) == target


def test_illegal_transition_raises():
    try:
        next_status('draft', 'close')
    except NCRStateError as exc:
        assert exc.allowed == ['submit']
        assert '草稿' in str(exc)
    else:  # pragma: no cover
        raise AssertionError('非法流转应当抛出 NCRStateError')


def test_terminal_state_has_no_action():
    assert allowed_actions('closed') == []
    try:
        next_status('closed', 'submit')
    except NCRStateError:
        pass
    else:  # pragma: no cover
        raise AssertionError('终态不允许任何动作')


def test_rejected_can_revise_to_draft():
    assert next_status('rejected', 'revise') == 'draft'


def test_reviewing_can_send_back():
    assert next_status('reviewing', 'send_back') == 'submitted'


def test_verify_failed_returns_to_reviewing():
    assert next_status('verifying', 'verify_failed') == 'reviewing'


def test_full_happy_path():
    status = 'draft'
    for action in ('submit', 'isolate', 'start_review', 'decide', 'start_verification', 'close'):
        status = next_status(status, action)
    assert status == 'closed'
