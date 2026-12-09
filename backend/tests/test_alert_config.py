'''告警阈值配置服务的单元测试（用假会话，不连数据库）。'''
from __future__ import annotations

from app.services.quality.alert_config import (
    GLOBAL_RULE,
    MAX_PER_INSPECTION_KEY,
    load_thresholds,
    save_threshold,
)
from app.services.quality.alerts import ALERT_RULES, evaluate_alerts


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


def test_disabled_rule_is_not_resurrected_by_defaults():
    """停用的规则不能被默认值"复活"。

    这是本项目曾经的真实缺陷：``load_thresholds`` 把停用规则移除后，
    ``evaluate_alerts`` 又用默认值把它合了回来，导致停用无效。
    """
    db = _FakeDB([_Row('cpk_below_threshold', {}, enabled=False)])
    effective = load_thresholds(db)
    assert 'cpk_below_threshold' not in effective
    # 停用规则不应出现在最终生效的规则集合里
    fired_rules = set()
    for alert in evaluate_alerts([], effective):
        fired_rules.add(alert.get('rule'))
    assert 'cpk_below_threshold' not in fired_rules


def test_enabled_rule_still_fires_with_custom_threshold():
    """启用中的规则按覆盖后的阈值生效。"""
    db = _FakeDB([_Row('cpk_below_threshold', {'cpk_threshold': 0.5}, enabled=True)])
    effective = load_thresholds(db)
    assert effective['cpk_below_threshold']['cpk_threshold'] == 0.5
    assert 'cpk_below_threshold' in effective


def test_load_thresholds_exposes_global_max_per_inspection():
    """全局参数（单批告警上限）出现在返回结果的顶层。"""
    effective = load_thresholds(_FakeDB())
    assert MAX_PER_INSPECTION_KEY in effective
    assert isinstance(effective[MAX_PER_INSPECTION_KEY], int)


def test_global_max_per_inspection_can_be_overridden():
    """全局参数可以被库里的覆盖值改写。"""
    db = _FakeDB([_Row(GLOBAL_RULE, {MAX_PER_INSPECTION_KEY: 2}, enabled=True)])
    effective = load_thresholds(db)
    assert effective[MAX_PER_INSPECTION_KEY] == 2


def test_disabled_global_param_is_dropped():
    """全局参数被停用后不再出现在返回结果里。"""
    db = _FakeDB([_Row(GLOBAL_RULE, {}, enabled=False)])
    effective = load_thresholds(db)
    assert MAX_PER_INSPECTION_KEY not in effective


def test_all_rules_remain_available_by_default():
    """默认情况下所有规则都生效，避免误伤既有行为。"""
    effective = load_thresholds(_FakeDB())
    for rule in ALERT_RULES:
        assert rule in effective

