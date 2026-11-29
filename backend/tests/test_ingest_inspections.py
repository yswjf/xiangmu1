'''真实数据导入通道的单元测试（纯函数，不连数据库）。'''
from __future__ import annotations

from app.services.ingest_inspections import (
    _derive_limits,
    _is_suspect,
    _normalize_unit,
    _to_float,
    normalize_header,
)


def test_normalize_header_maps_chinese_aliases():
    assert normalize_header('检验单号') == 'code'
    assert normalize_header(' 检验特性 ') == 'characteristic'
    assert normalize_header('实测值') == 'measured'
    assert normalize_header('下限') == 'tol_lower'
    assert normalize_header('上限') == 'tol_upper'
    assert normalize_header('缺陷等级') == 'defect_level'


def test_normalize_header_handles_full_width_and_case():
    assert normalize_header('　实测值　') == 'measured'
    assert normalize_header('MEASURED') == 'measured'
    assert normalize_header('检验单号'.upper()) == 'code'


def test_normalize_header_returns_empty_for_unknown():
    assert normalize_header('不存在的列') == ''
    assert normalize_header('') == ''


def test_normalize_unit():
    assert _normalize_unit('um') == 'μm'
    assert _normalize_unit('MM') == 'mm'
    assert _normalize_unit('℃') == '℃'
    assert _normalize_unit('') == 'mm'


def test_to_float_handles_thousand_separator_and_garbage():
    assert _to_float('50,026') == 50026.0
    assert _to_float(' 50.025 ') == 50.025
    assert _to_float('NG') is None
    assert _to_float('') is None


def test_derive_limits_from_symmetric_tolerance():
    lower, upper = _derive_limits({'nominal': 50.0, 'tolerance': '±0.025'})
    assert round(lower, 4) == 49.975
    assert round(upper, 4) == 50.025


def test_derive_limits_from_asymmetric_tolerance():
    lower, upper = _derive_limits({'nominal': 25.0, 'tolerance': '+0.021/-0.000'})
    assert round(lower, 4) == 25.0
    assert round(upper, 4) == 25.021


def test_derive_limits_keeps_explicit_limits():
    lower, upper = _derive_limits({'nominal': 50.0, 'tol_lower': 49.9, 'tol_upper': 50.1})
    assert (lower, upper) == (49.9, 50.1)


def test_is_suspect_flags_outlier_value():
    row = {'measured': 7.5}
    reason = _is_suspect(row, 7.96, 8.0)
    assert reason
    assert '10 倍' in reason


def test_is_suspect_accepts_normal_value():
    assert _is_suspect({'measured': 7.98}, 7.96, 8.0) == ''
    assert _is_suspect({'measured': None}, 7.96, 8.0) == ''
