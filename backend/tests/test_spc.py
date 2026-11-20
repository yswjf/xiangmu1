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
    analyze_inspection,
    compute_capability,
    judge_item,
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
    assert len(chart["violations"]) == 1
    violation = chart["violations"][0]
    assert violation["rule"] == "beyond_control_limit"
    assert violation["index"] == 4
    assert "超出" in violation["description"]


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
    assert len(chart["violations"]) == 1
    violation = chart["violations"][0]
    assert violation["rule"] == "run_6_trend"
    assert violation["index"] == 5
    assert "递增" in violation["description"]


def test_xbar_r_chart_handles_empty_input() -> None:
    """空输入返回空图且不报错。"""
    chart = xbar_r_chart([], subgroup=5)
    assert chart["points"] == []
    assert chart["violations"] == []
    assert chart["cl"] == 0.0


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
