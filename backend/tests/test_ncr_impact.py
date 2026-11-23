'''影响范围分析单元测试（纯函数，不依赖数据库）。

注意：pass_rate 口径统一为 0~100 的百分比。
'''
from __future__ import annotations

from app.services.quality.impact import analyze_impact


def _item(characteristic='Φ50h7', measured=50.0, lower=49.98, upper=50.02, judgment='ok'):
    return {
        'characteristic': characteristic,
        'nominal': 50.0,
        'tol_lower': lower,
        'tol_upper': upper,
        'measured': measured,
        'judgment': judgment,
        'defect_type': '' if judgment == 'ok' else 'DIM-01',
    }


def _batch(code='B1', batch_no='BT-1', line='CNC-1', items=None, quantity=100, created_at='2026-01-01T00:00:00'):
    return {
        'id': code,
        'code': code,
        'line': line,
        'batch_no': batch_no,
        'quantity': quantity,
        'created_at': created_at,
        'items': items if items is not None else [_item()],
    }


NCR = {'code': 'NCR-1', 'line': 'CNC-1', 'batch_no': 'BT-1', 'characteristic': 'Φ50h7', 'ng_quantity': 2, 'quantity': 100}


def test_same_batch_scope_counts():
    batches = [_batch('B1'), _batch('B2'), _batch('B3', batch_no='BT-2')]
    result = analyze_impact(NCR, batches)
    assert result['scope']['same_batch']['count'] == 2
    assert result['scope']['same_line']['count'] == 3


def test_ng_counted_from_judgment():
    batches = [_batch('B1', items=[_item(judgment='ng'), _item(judgment='ok')])]
    result = analyze_impact(NCR, batches)
    assert result['scope']['same_batch']['ng_count'] == 1
    assert result['scope']['same_batch']['pass_rate'] == 50.0


def test_isolation_scales_with_ng_count():
    batches = [_batch('B1', items=[_item(judgment='ng') for _ in range(4)])]
    result = analyze_impact(NCR, batches, {'isolation_ratio': 1.5})
    assert result['isolation']['suggested_quantity'] == 6
    assert result['isolation']['scope'] == 'same_line'


def test_low_cpk_escalates_to_full_batch():
    values = [50.0, 50.02, 49.98, 50.01, 49.99, 50.021, 49.979, 50.03]
    items = [_item(measured=value) for value in values]
    batches = [_batch('B1', items=items, quantity=200)]
    result = analyze_impact(NCR, batches)
    assert result['isolation']['scope'] == 'same_batch'
    assert result['isolation']['suggested_quantity'] == 200
    assert result['risk_level'] == 'high'


def test_trend_direction_down():
    batches = [
        _batch('B1', items=[_item(judgment='ok')], created_at='2026-01-01T00:00:00'),
        _batch('B2', items=[_item(judgment='ok')], created_at='2026-01-02T00:00:00'),
        _batch('B3', items=[_item(judgment='ng')], created_at='2026-01-03T00:00:00'),
    ]
    result = analyze_impact(NCR, batches)
    assert result['trend']['direction'] == 'down'


def test_empty_inspections_returns_zero():
    result = analyze_impact(NCR, [])
    assert result['scope']['same_batch']['count'] == 0
    assert result['capability'] == []
    assert result['isolation']['suggested_quantity'] == 3


def test_missing_tolerance_is_reported():
    batches = [_batch('B1', items=[_item(lower=None, upper=None)])]
    result = analyze_impact(NCR, batches)
    assert result['capability'][0]['cpk'] is None
    assert any('样本量不足' in item or 'CPK' in item for item in result['warnings'])
