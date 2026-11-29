'''评测回归门禁。

门禁的阈值集中在这里，且与提示词文件分离，避免"为了过门禁改提示词"。
blocker 级不通过表示这次改动不可接受；warn 级只记录。
'''
from __future__ import annotations

#: 门禁定义：指标名、比较方式、阈值、级别
GATE_SPECS: tuple[dict, ...] = (
    {"gate": "G1", "metric": "hit_at_k", "cmp": "gte", "threshold": 1.0, "level": "blocker",
     "desc": "检索命中率必须保持 100%"},
    {"gate": "G2", "metric": "recall", "cmp": "gte", "threshold": 0.90, "level": "blocker",
     "desc": "期望文档召回率不低于 0.90"},
    {"gate": "G3", "metric": "mrr", "cmp": "gte", "threshold": 0.80, "level": "warn",
     "desc": "MRR 不低于 0.80"},
    {"gate": "G4", "metric": "key_fact_recall", "cmp": "gte", "threshold": 0.85, "level": "warn",
     "desc": "答案要点召回率不低于 0.85"},
    {"gate": "G5", "metric": "subquestion_coverage", "cmp": "gte", "threshold": 0.90, "level": "blocker",
     "desc": "子问题覆盖率不低于 0.90"},
    {"gate": "G6", "metric": "numeric_groundedness", "cmp": "gte", "threshold": 0.95, "level": "blocker",
     "desc": "数值接地性不低于 0.95（答案里的数字必须来自被引用片段）"},
    {"gate": "G7", "metric": "citation_coverage", "cmp": "gte", "threshold": 0.98, "level": "blocker",
     "desc": "引用编号有效率不低于 0.98"},
    {"gate": "G8", "metric": "faithfulness", "cmp": "gte", "threshold": 0.95, "level": "warn",
     "desc": "引用标注有效率不低于 0.95"},
)


def _compare(value: float, threshold: float, cmp: str) -> bool:
    '''按比较方式判断是否达标。'''
    if cmp == "gte":
        return value >= threshold
    if cmp == "gt":
        return value > threshold
    return value == threshold


def evaluate_gates(metrics: dict, baseline: dict | None = None) -> list[dict]:
    '''按门禁定义逐条判定。

    :param metrics: 待检链路的指标
    :param baseline: 基线链路指标，用于"不得低于基线"类门禁
    :return: 门禁结果列表
    '''
    results: list[dict] = []
    for spec in GATE_SPECS:
        value = metrics.get(spec["metric"])
        if value is None:
            results.append({**spec, "value": None, "passed": None, "note": "该指标不适用"})
            continue
        passed = _compare(float(value), float(spec["threshold"]), spec["cmp"])
        note = ""
        if baseline:
            base_value = baseline.get(spec["metric"])
            if base_value is not None and float(value) + 0.02 < float(base_value):
                passed = False
                note = f"低于基线 {base_value}"
        results.append({**spec, "value": round(float(value), 4), "passed": passed, "note": note})
    return results


def gates_summary(gates: list[dict]) -> dict:
    '''汇总门禁结果。'''
    blockers = [g for g in gates if g.get("level") == "blocker"]
    failed = [g for g in gates if g.get("passed") is False]
    return {
        "total": len(gates),
        "passed": sum(1 for g in gates if g.get("passed") is True),
        "failed": len(failed),
        "blocker_failed": sum(1 for g in blockers if g.get("passed") is False),
        "all_passed": not failed,
    }
