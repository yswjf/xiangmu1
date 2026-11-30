'''回归门禁的单元测试（纯逻辑）。'''
from __future__ import annotations

from app.services.evaluation_gates import GATE_SPECS, evaluate_gates, gates_summary


def test_gate_specs_have_unique_ids():
    ids = [spec['gate'] for spec in GATE_SPECS]
    assert len(ids) == len(set(ids))


def test_numeric_groundedness_gate_is_blocker():
    spec = next(item for item in GATE_SPECS if item['metric'] == 'numeric_groundedness')
    assert spec['level'] == 'blocker'
    assert spec['threshold'] >= 0.95


def test_evaluate_gates_passes_when_metrics_meet_thresholds():
    metrics = {spec['metric']: spec['threshold'] for spec in GATE_SPECS}
    gates = evaluate_gates(metrics)
    assert all(gate['passed'] for gate in gates)
    assert gates_summary(gates)['all_passed'] is True


def test_evaluate_gates_fails_on_low_value():
    metrics = {spec['metric']: spec['threshold'] for spec in GATE_SPECS}
    metrics['numeric_groundedness'] = 0.5
    gates = evaluate_gates(metrics)
    failed = [gate for gate in gates if gate['passed'] is False]
    assert len(failed) == 1
    assert failed[0]['gate'] == 'G6'
    assert gates_summary(gates)['all_passed'] is False
    assert gates_summary(gates)['blocker_failed'] == 1


def test_evaluate_gates_skips_inapplicable_metric():
    metrics = {spec['metric']: spec['threshold'] for spec in GATE_SPECS}
    metrics.pop('subquestion_coverage')
    gates = evaluate_gates(metrics)
    skipped = [gate for gate in gates if gate['passed'] is None]
    assert len(skipped) == 1
    assert skipped[0]['note']


def test_evaluate_gates_detects_regression_against_baseline():
    metrics = {spec['metric']: spec['threshold'] for spec in GATE_SPECS}
    baseline = dict(metrics)
    baseline['mrr'] = 0.95
    metrics['mrr'] = 0.80
    gates = evaluate_gates(metrics, baseline)
    mrr_gate = next(gate for gate in gates if gate['metric'] == 'mrr')
    assert mrr_gate['passed'] is False
    assert '低于基线' in mrr_gate['note']
