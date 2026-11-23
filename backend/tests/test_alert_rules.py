'''预警规则引擎单元测试（纯函数，不依赖数据库）。

口径：pass_rate 为 0~100 的百分比。
'''
from __future__ import annotations

from app.services.quality.alerts import evaluate_alerts, fingerprint


def _item(characteristic='Φ50h7', measured=50.0, lower=49.98, upper=50.02, judgment='ok', defect_type=''):
    return {
        'characteristic': characteristic,
        'nominal': 50.0,
        'tol_lower': lower,
        'tol_upper': upper,
        'measured': measured,
        'judgment': judgment,
        'defect_type': defect_type,
    }


def _batch(code='B1', line='CNC-1', batch_no='BT-1', items=None, created_at='2026-01-01T00:00:00'):
    return {
        'id': code,
        'code': code,
        'line': line,
        'batch_no': batch_no,
        'quantity': 100,
        'created_at': created_at,
        'items': items if items is not None else [_item()],
    }


def _rules(alerts):
    return {item['rule'] for item in alerts}


def test_empty_input_returns_no_alert():
    assert evaluate_alerts([]) == []


def test_cpk_rule_triggers_below_threshold():
    values = [50.0, 50.005, 49.995, 50.01, 49.99, 50.03, 50.02, 49.98]
    items = [_item(measured=value) for value in values]
    alerts = evaluate_alerts([_batch('B1', items=items)])
    assert 'cpk_below_threshold' in _rules(alerts)


def test_cpk_rule_skips_small_sample():
    items = [_item(measured=50.0), _item(measured=50.03)]
    alerts = evaluate_alerts([_batch('B1', items=items)])
    assert 'cpk_below_threshold' not in _rules(alerts)


def test_pass_rate_drop_detects_drop():
    batches = [
        _batch('B1', items=[_item(judgment='ok')], created_at='2026-01-01T00:00:00'),
        _batch('B2', items=[_item(judgment='ok')], created_at='2026-01-02T00:00:00'),
        _batch('B3', items=[_item(judgment='ok')], created_at='2026-01-03T00:00:00'),
        _batch('B4', items=[_item(judgment='ng')], created_at='2026-01-04T00:00:00'),
    ]
    alerts = evaluate_alerts(batches)
    assert 'pass_rate_drop' in _rules(alerts)


def test_pass_rate_drop_ignores_small_drop():
    ok20 = [_item(judgment='ok') for _ in range(20)]
    batches = [
        _batch('B1', items=list(ok20), created_at='2026-01-01T00:00:00'),
        _batch('B2', items=list(ok20), created_at='2026-01-02T00:00:00'),
        _batch('B3', items=list(ok20), created_at='2026-01-03T00:00:00'),
        _batch('B4', items=ok20[:19] + [_item(judgment='ng')], created_at='2026-01-04T00:00:00'),
    ]
    alerts = evaluate_alerts(batches)
    assert 'pass_rate_drop' not in _rules(alerts)


def test_defect_concentration_detects_dominant_type():
    items = [
        _item(judgment='ng', defect_type='DIM-01'),
        _item(judgment='ng', defect_type='DIM-01'),
        _item(judgment='ng', defect_type='DIM-01'),
        _item(judgment='ng', defect_type='SUR-02'),
    ]
    alerts = evaluate_alerts([_batch('B1', items=items)])
    assert 'defect_concentration' in _rules(alerts)


def test_defect_concentration_ignores_diverse_types():
    items = [
        _item(judgment='ng', defect_type='DIM-01'),
        _item(judgment='ng', defect_type='SUR-02'),
        _item(judgment='ng', defect_type='MAT-01'),
    ]
    alerts = evaluate_alerts([_batch('B1', items=items)])
    assert 'defect_concentration' not in _rules(alerts)


def test_consecutive_out_of_spec_detects_two_batches():
    batches = [
        _batch('B1', items=[_item(judgment='ng')], created_at='2026-01-01T00:00:00'),
        _batch('B2', items=[_item(judgment='ng')], created_at='2026-01-02T00:00:00'),
    ]
    alerts = evaluate_alerts(batches)
    assert 'consecutive_out_of_spec' in _rules(alerts)


def test_control_violation_detects_beyond_limit():
    values = [50.0, 50.0, 50.0, 50.0, 50.0, 50.05, 50.05, 50.05]
    items = [_item(measured=value) for value in values]
    alerts = evaluate_alerts([_batch('B1', items=items)])
    assert 'control_violation' in _rules(alerts)


def test_fingerprint_is_stable_and_distinct():
    first = fingerprint('pass_rate_drop', 'B1', 'Φ50h7', 'warning')
    second = fingerprint('pass_rate_drop', 'B1', 'Φ50h7', 'warning')
    other = fingerprint('pass_rate_drop', 'B2', 'Φ50h7', 'warning')
    assert first == second
    assert first != other


def test_characteristic_scoped_rules_dedupe_across_batches():
    # 过程能力类规则按特性去重：同一特性在不同批次上只保留一条告警
    first = fingerprint('cpk_below_threshold', 'B1', 'Φ50h7', 'critical')
    second = fingerprint('cpk_below_threshold', 'B2', 'Φ50h7', 'critical')
    assert first == second
    other = fingerprint('cpk_below_threshold', 'B1', '总长', 'critical')
    assert first != other


def test_evaluate_alerts_is_order_independent():
    batches = [
        _batch('B1', items=[_item(judgment='ng')], created_at='2026-01-01T00:00:00'),
        _batch('B2', items=[_item(judgment='ng')], created_at='2026-01-02T00:00:00'),
    ]
    forward = {item['fingerprint'] for item in evaluate_alerts(batches)}
    backward = {item['fingerprint'] for item in evaluate_alerts(list(reversed(batches)))}
    assert forward == backward
