'''告警阈值配置服务的单元测试（用假会话，不连数据库）。'''
from __future__ import annotations

from app.services.quality.alert_config import load_thresholds, save_threshold


class _Row:
    def __init__(self, rule, config, enabled=True):
        self.rule = rule
        self.config = config
        self.enabled = enabled
        self.level = 'warning'
        self.updated_by = 'tester'
        self.updated_at = None


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FakeDB:
    def __init__(self, rows=None):
        self.rows = rows or []

    def scalars(self, stmt):
        return _Result(self.rows)


def test_load_thresholds_returns_defaults_without_overrides():
    effective = load_thresholds(_FakeDB())
    assert 'cpk_below_threshold' in effective
    assert effective['cpk_below_threshold']['cpk_threshold'] == 1.33


def test_load_thresholds_merges_db_overrides():
    db = _FakeDB([_Row('cpk_below_threshold', {'cpk_threshold': 1.1})])
    effective = load_thresholds(db)
    assert effective['cpk_below_threshold']['cpk_threshold'] == 1.1
    # 未覆盖的字段仍取默认值
    assert effective['cpk_below_threshold']['min_samples'] == 5


def test_load_thresholds_drops_disabled_rule():
    db = _FakeDB([_Row('cpk_below_threshold', {}, enabled=False)])
    effective = load_thresholds(db)
    assert 'cpk_below_threshold' not in effective


def test_save_threshold_rejects_unknown_rule():
    try:
        save_threshold(_FakeDB(), 'not_a_rule', {'x': 1})
    except ValueError as exc:
        assert 'not_a_rule' in str(exc)
    else:  # pragma: no cover
        raise AssertionError('未知规则应当报错')
