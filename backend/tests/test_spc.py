"""SPC 纯函数单元测试：判定规则、过程能力、控制图判异与检验批次聚合。

本文件不连接数据库、不调用大模型，只针对 :mod:`app.services.quality.spc` 的纯函数
与聚合逻辑做断言。可用 pytest 运行（``python -m pytest tests/test_spc.py -q``），
也可用 ``python tests/test_spc.py`` 走内置轻量运行器执行。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.services.quality.spc import (  # noqa: E402
    SPC_CONSTANTS,
    analyze_inspection,
    compute_capability,
    judge_item,
    spc_constants,
    xbar_r_chart,
)


def _approx(actual: float, expected: float, rel: float = 1e-9, abs_tol: float = 1e-12) -> bool:
    """浮点近似比较（避免依赖 pytest.approx）。

    :param actual: 实际值
    :param expected: 期望值
    :param rel: 相对容差
    :param abs_tol: 绝对容差
    :return: 是否近似相等
    """
    return math.isclose(actual, expected, rel_tol=rel, abs_tol=abs_tol)


def _phi(x: float) -> float:
    """独立实现的标准正态 CDF（用 erfc，与被测代码的 erf 路径相互独立）。

    :param x: 标准正态变量
    :return: P(Z <= x)
    """
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


@dataclass
class FakeItem:
    """检验项替身（不依赖 ORM）。"""

    ordinal: int = 0
    characteristic: str = ""
    nominal: float | None = None
    tol_lower: float | None = None
    tol_upper: float | None = None
    measured: float | None = None
    unit: str = "mm"
    judgment: str = "pending"
    defect_type: str = ""
    defect_level: str = ""
    note: str = ""


@dataclass
class FakeInspection:
    """检验批次替身（不依赖 ORM）。"""

    id: str = "INS-TEST"
    code: str = "TEST-001"
    items: list[FakeItem] = field(default_factory=list)


def test_judge_item_boundary_values_are_ok() -> None:
    """上下边界值刚好算合格（闭区间）。"""
    assert judge_item(9.0, 10.0, 9.0, 11.0) == "ok"
    assert judge_item(11.0, 10.0, 9.0, 11.0) == "ok"
    assert judge_item(10.0, 10.0, 9.0, 11.0) == "ok"


def test_judge_item_out_of_range_is_ng() -> None:
    """超出上下限判定为不合格。"""
    assert judge_item(8.99, 10.0, 9.0, 11.0) == "ng"
    assert judge_item(11.01, 10.0, 9.0, 11.0) == "ng"


def test_judge_item_pending_cases() -> None:
    """实测值缺失或缺少公差规格时判定为待判定。"""
    assert judge_item(None, 10.0, 9.0, 11.0) == "pending"
    assert judge_item(10.0, 10.0, None, None) == "pending"
    assert judge_item(10.0, None, None, None) == "pending"


def test_judge_item_single_sided_spec() -> None:
    """只给单侧公差时按该侧判定。"""
    assert judge_item(12.0, 10.0, None, 11.0) == "ng"
    assert judge_item(10.5, 10.0, None, 11.0) == "ok"
    assert judge_item(8.0, 10.0, 9.0, None) == "ng"
    assert judge_item(9.5, 10.0, 9.0, None) == "ok"


def test_compute_capability_known_values() -> None:
    """已知样本的均值/标准差/CP/CPK/PPM 计算正确。"""
    values = [10.0, 12.0, 14.0, 16.0, 18.0]
    result = compute_capability(values, 8.0, 20.0)
    expected_std = math.sqrt(10.0)  # 样本标准差（n-1）
    assert result["n"] == 5
    assert _approx(result["mean"], 14.0)
    assert _approx(result["std"], expected_std)
    assert _approx(result["cp"], 12.0 / (6.0 * expected_std))
    assert _approx(result["cpk"], 6.0 / (3.0 * expected_std))
    assert result["out_of_spec"] == 0
    expected_ppm = 1e6 * (1.0 - _phi(6.0 / expected_std) + _phi(-6.0 / expected_std))
    assert _approx(result["ppm"], expected_ppm, rel=1e-9)
    assert 50000.0 < result["ppm"] < 65000.0


def test_compute_capability_single_sample_has_no_capability() -> None:
    """样本数为 1 时标准差为 0，CP/CPK 为 None。"""
    result = compute_capability([10.0], 8.0, 20.0)
    assert result["n"] == 1
    assert result["std"] == 0.0
    assert result["cp"] is None
    assert result["cpk"] is None
    assert result["ppm"] == 0.0
    assert result["out_of_spec"] == 0


def test_compute_capability_missing_specification() -> None:
    """缺少规格限时不给出 CP/CPK。"""
    result = compute_capability([1.0, 2.0, 3.0], None, None)
    assert result["cp"] is None
    assert result["cpk"] is None
    assert result["ppm"] == 0.0
    assert result["out_of_spec"] == 0

    single = compute_capability([1.0, 2.0, 3.0], None, 2.5)
    assert single["cp"] is None
    assert single["cpk"] is None
    assert single["out_of_spec"] == 1
    assert single["ppm"] > 0.0


def test_compute_capability_counts_out_of_spec() -> None:
    """超出规格的样本被正确统计。"""
    result = compute_capability([8.0, 9.0, 10.0, 11.0, 12.0], 9.5, 10.5)
    assert result["out_of_spec"] == 4
    assert result["n"] == 5


def test_xbar_r_chart_detects_point_beyond_limit() -> None:
    """超出控制限的点被判异。"""
    values = [10.0, 11.0, 12.0, 13.0, 14.0] * 4 + [30.0] * 5
    chart = xbar_r_chart(values, subgroup=5)
    assert _approx(chart["cl"], 15.6)
    assert chart["points"] == [12.0, 12.0, 12.0, 12.0, 30.0]
    assert chart["ucl"] > chart["cl"] > chart["lcl"]
    beyond = [item for item in chart["violations"] if item["rule"] == "beyond_control_limit"]
    assert beyond, "30.0 的点应超出控制限"
    assert 4 in [item["index"] for item in beyond]
    assert "超出" in next(item for item in beyond if item["index"] == 4)["description"]


def test_xbar_r_chart_detects_nine_points_same_side() -> None:
    """连续 9 点位于中心线同一侧被判异。"""
    values = [9.0, 10.0, 10.0, 10.0, 11.0] * 9 + [0.0, 0.0]
    chart = xbar_r_chart(values, subgroup=5)
    rules = [violation["rule"] for violation in chart["violations"]]
    assert "run_9_same_side" in rules
    run_violation = next(
        violation for violation in chart["violations"] if violation["rule"] == "run_9_same_side"
    )
    assert run_violation["index"] == 8
    assert "连续9点" in run_violation["description"]
    assert "上侧" in run_violation["description"]


def test_xbar_r_chart_detects_six_points_trend() -> None:
    """连续 6 点递增被判异。"""
    values = (
        [9.0, 10.0, 10.0, 10.0, 11.0]
        + [10.0, 11.0, 11.0, 11.0, 12.0]
        + [11.0, 12.0, 12.0, 12.0, 13.0]
        + [12.0, 13.0, 13.0, 13.0, 14.0]
        + [13.0, 14.0, 14.0, 14.0, 15.0]
        + [14.0, 15.0, 15.0, 15.0, 16.0]
    )
    chart = xbar_r_chart(values, subgroup=5)
    assert chart["points"] == [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    trend = [item for item in chart["violations"] if item["rule"] == "run_6_trend"]
    assert len(trend) == 1
    violation = trend[0]
    assert violation["index"] == 5
    assert "递增" in violation["description"]


def test_xbar_r_chart_handles_empty_input() -> None:
    """空输入返回空图且不报错。"""
    chart = xbar_r_chart([], subgroup=5)
    assert chart["points"] == []
    assert chart["violations"] == []
    assert chart["cl"] == 0.0


def _subgroup(mean: float, spread: float = 1.0) -> list[float]:
    """构造以 ``mean`` 为中心、极差为 ``2 * spread`` 的子组。

    :param mean: 子组均值
    :param spread: 极差的一半
    :return: 子组的实测值列表
    """
    return [mean - spread, mean, mean, mean, mean + spread]


def _rules(chart: dict) -> list[str]:
    """取出控制图判异规则名列表。

    :param chart: 控制图结果
    :return: 规则名列表
    """
    return [item["rule"] for item in chart["violations"]]


def test_spc_constants_cover_standard_range() -> None:
    """标准常数表覆盖 n=2..10，且取值为标准 AIAG 数值。"""
    assert sorted(SPC_CONSTANTS) == list(range(2, 11))
    assert SPC_CONSTANTS[5]["A2"] == 0.577
    assert SPC_CONSTANTS[5]["d2"] == 2.326
    assert SPC_CONSTANTS[5]["D3"] == 0.0
    assert SPC_CONSTANTS[5]["D4"] == 2.114
    assert SPC_CONSTANTS[3]["A2"] == 1.023
    assert SPC_CONSTANTS[3]["D4"] == 2.574


def test_spc_constants_extrapolates_out_of_range() -> None:
    """子组容量超出常数表时按 n=10 外推。"""
    constants = spc_constants(15)
    assert constants == SPC_CONSTANTS[10]


def test_xbar_r_chart_uses_standard_a2_limits() -> None:
    """X-bar 控制限按标准公式 UCL = X̿ + A2 * R-bar 计算。"""
    values = [10.0, 11.0, 12.0, 13.0, 14.0] * 2 + [20.0, 21.0, 22.0, 23.0, 24.0]
    chart = xbar_r_chart(values, subgroup=5)
    expected_cl = 230.0 / 15.0
    expected_rbar = 4.0
    assert _approx(chart["cl"], expected_cl)
    assert _approx(chart["rcl"], expected_rbar)
    assert _approx(chart["ucl"], expected_cl + 0.577 * expected_rbar)
    assert _approx(chart["lcl"], expected_cl - 0.577 * expected_rbar)
    # sigma 估计与分区边界
    assert _approx(chart["sigma"], expected_rbar / 2.326)
    assert _approx(chart["ucl_2sigma"], chart["cl"] + 2.0 * chart["sigma_xbar"])
    assert _approx(chart["lcl_2sigma"], chart["cl"] - 2.0 * chart["sigma_xbar"])
    assert chart["lcl_2sigma"] > chart["lcl"]


def test_xbar_r_chart_detects_three_sigma_shift() -> None:
    """过程发生约 3σ 漂移时必须被判异（旧公式因为控制限过宽会漏检）。"""
    d2 = SPC_CONSTANTS[5]["d2"]
    rbar = 2.0
    sigma = rbar / d2
    shift = 3.0 * sigma
    values = [value for _ in range(8) for value in _subgroup(10.0)]
    values += [value + shift for _ in range(4) for value in _subgroup(10.0)]
    chart = xbar_r_chart(values, subgroup=5)
    assert _approx(chart["sigma"], sigma)
    # 漂移后的点（10 + 3σ）必须超出按 A2 计算的控制限
    assert 10.0 + shift > chart["ucl"]
    assert "beyond_control_limit" in _rules(chart)


def test_xbar_r_chart_reports_r_chart_fields() -> None:
    """R 图控制限按 D3/D4 计算，并单独返回 R 图判异。"""
    values = [value for _ in range(4) for value in _subgroup(10.0)]
    chart = xbar_r_chart(values, subgroup=5)
    assert chart["rcl"] == 2.0
    assert _approx(chart["rucl"], 2.114 * chart["rcl"])
    assert _approx(chart["rlcl"], 0.0 * chart["rcl"])
    assert chart["r_points"] == [2.0, 2.0, 2.0, 2.0]
    assert chart["r_violations"] == []


def test_xbar_r_chart_detects_r_beyond_control_limit() -> None:
    """极差超出 R 图控制限时单独报 r_beyond_control_limit。"""
    values = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0]
    chart = xbar_r_chart(values, subgroup=3)
    assert _approx(chart["rcl"], 10.0 / 3.0)
    assert _approx(chart["rucl"], 2.574 * chart["rcl"])
    rules = [item["rule"] for item in chart["r_violations"]]
    assert "r_beyond_control_limit" in rules


def test_xbar_r_chart_uses_constants_of_actual_subgroup_size() -> None:
    """子组容量不是 5 时使用对应 n 的标准常数。"""
    values = [0.0, 1.0, 2.0, 0.0, 1.0, 2.0]
    chart = xbar_r_chart(values, subgroup=3)
    expected_cl = sum(values) / len(values)
    expected_rbar = 2.0
    assert _approx(chart["cl"], expected_cl)
    assert _approx(chart["rcl"], expected_rbar)
    assert _approx(chart["ucl"], expected_cl + 1.023 * expected_rbar)
    assert _approx(chart["lcl"], expected_cl - 1.023 * expected_rbar)
    assert _approx(chart["rucl"], 2.574 * expected_rbar)
    assert _approx(chart["rlcl"], 0.0 * expected_rbar)


def test_xbar_r_chart_detects_two_of_three_beyond_two_sigma() -> None:
    """连续 3 点中有 2 点超出 2σ 分区（同一侧）时报 run_2_of_3_beyond_2sigma。"""
    values = [value for mean in [10.0, 10.2] * 5 for value in _subgroup(mean)]
    values += [value for _ in range(2) for value in _subgroup(11.2)]
    chart = xbar_r_chart(values, subgroup=5)
    assert "run_2_of_3_beyond_2sigma" in _rules(chart)
    violation = next(
        item for item in chart["violations"] if item["rule"] == "run_2_of_3_beyond_2sigma"
    )
    assert violation["index"] == 11
    assert "2σ" in violation["description"]


def test_xbar_r_chart_detects_four_of_five_beyond_one_sigma() -> None:
    """连续 5 点中有 4 点超出 1σ 分区（同一侧）时报 run_4_of_5_beyond_1sigma。"""
    values = [value for _ in range(8) for value in _subgroup(10.6)]
    values += [value for _ in range(8) for value in _subgroup(9.4)]
    chart = xbar_r_chart(values, subgroup=5)
    assert "run_4_of_5_beyond_1sigma" in _rules(chart)
    violation = next(
        item for item in chart["violations"] if item["rule"] == "run_4_of_5_beyond_1sigma"
    )
    assert violation["index"] == 4
    assert "1σ" in violation["description"]


def test_xbar_r_chart_detects_eight_points_on_both_sides() -> None:
    """连续 8 点落在中心线两侧（1σ 区外）时报 run_8_both_sides。"""
    values = []
    for index in range(8):
        values += _subgroup(10.6 if index % 2 == 0 else 9.4)
    chart = xbar_r_chart(values, subgroup=5)
    assert "run_8_both_sides" in _rules(chart)
    violation = next(item for item in chart["violations"] if item["rule"] == "run_8_both_sides")
    assert violation["index"] == 7
    assert "两侧" in violation["description"]


def test_xbar_r_chart_detects_fifteen_points_within_one_sigma() -> None:
    """连续 15 点落在中心线 ±1σ 内时报 run_15_within_1sigma。"""
    values = [value for _ in range(15) for value in _subgroup(10.0)]
    chart = xbar_r_chart(values, subgroup=5)
    assert "run_15_within_1sigma" in _rules(chart)
    violation = next(item for item in chart["violations"] if item["rule"] == "run_15_within_1sigma")
    assert violation["index"] == 14
    assert "±1σ" in violation["description"]


def test_analyze_inspection_aggregates_by_characteristic() -> None:
    """按检验特性聚合，输出统计指标与判定汇总。"""
    inspection = FakeInspection(
        items=[
            FakeItem(
                ordinal=0,
                characteristic="Φ50",
                nominal=10.0,
                tol_lower=9.5,
                tol_upper=10.5,
                measured=10.0,
                judgment="ok",
            ),
            FakeItem(
                ordinal=1,
                characteristic="Φ50",
                nominal=10.0,
                tol_lower=9.5,
                tol_upper=10.5,
                measured=10.1,
                judgment="ok",
            ),
            FakeItem(
                ordinal=2,
                characteristic="Φ50",
                nominal=10.0,
                tol_lower=9.5,
                tol_upper=10.5,
                measured=10.6,
                judgment="ng",
                defect_type="尺寸超差",
            ),
            FakeItem(
                ordinal=3,
                characteristic="孔距",
                nominal=5.0,
                measured=5.0,
                judgment="pending",
            ),
        ]
    )
    result = analyze_inspection(None, inspection)

    summary = result["summary"]
    assert summary["total"] == 4
    assert summary["ok"] == 2
    assert summary["ng"] == 1
    assert _approx(summary["pass_rate"], 50.0)

    characteristics = result["characteristics"]
    assert len(characteristics) == 2
    first = characteristics[0]
    assert first["characteristic"] == "Φ50"
    assert first["unit"] == "mm"
    assert first["lsl"] == 9.5
    assert first["usl"] == 10.5
    assert first["points"] == [10.0, 10.1, 10.6]
    assert first["out_of_spec"] == 1
    assert _approx(first["mean"], 30.7 / 3.0)
    assert first["violations"] == []

    second = characteristics[1]
    assert second["characteristic"] == "孔距"
    assert second["lsl"] is None
    assert second["usl"] is None
    assert second["cp"] is None
    assert second["cpk"] is None
    assert second["points"] == [5.0]


def _run_standalone() -> int:
    """轻量运行器：在没有 pytest 的环境中执行全部 ``test_*`` 函数。

    :return: 进程退出码（0 表示全部通过）
    """
    failures: list[str] = []
    total = 0
    for name in sorted(globals()):
        if not name.startswith("test_"):
            continue
        function = globals()[name]
        if not callable(function):
            continue
        total += 1
        try:
            function()
        except Exception as exc:  # pragma: no cover - 运行器异常分支
            failures.append(f"{name}: {exc!r}")
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"{total - len(failures)} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run_standalone())
