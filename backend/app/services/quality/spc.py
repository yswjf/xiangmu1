"""SPC 统计服务：判定规则、过程能力（CP/CPK/PPM）、X-bar/R 控制图与检验批次聚合。

所有统计均为纯 Python 实现，不依赖 numpy / scipy，便于在任意环境单测。
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Sequence

from app.services.quality import get_logger

if TYPE_CHECKING:  # pragma: no cover - 仅用于类型检查
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

#: AIAG/AS9100 标准 SPC 常数表，键为子组容量 n。
#: d2/d3/c4 用于由 R-bar 估计过程标准差，A2 用于 X-bar 图控制限，
#: A3/B3/B4/B5/B6 用于 S 图（标准差图），D3/D4 用于 R 图控制限。
SPC_CONSTANTS: dict[int, dict[str, float]] = {
    2: {
        'd2': 1.128, 'd3': 0.853, 'c4': 0.797, 'A2': 1.880, 'A3': 2.659,
        'B3': 0.000, 'B4': 3.267, 'B5': 0.000, 'B6': 2.606, 'D3': 0.000, 'D4': 3.267,
    },
    3: {
        'd2': 1.693, 'd3': 0.888, 'c4': 0.886, 'A2': 1.023, 'A3': 1.954,
        'B3': 0.000, 'B4': 2.568, 'B5': 0.000, 'B6': 2.276, 'D3': 0.000, 'D4': 2.574,
    },
    4: {
        'd2': 2.059, 'd3': 0.880, 'c4': 0.921, 'A2': 0.729, 'A3': 1.628,
        'B3': 0.000, 'B4': 2.266, 'B5': 0.000, 'B6': 2.088, 'D3': 0.000, 'D4': 2.282,
    },
    5: {
        'd2': 2.326, 'd3': 0.864, 'c4': 0.940, 'A2': 0.577, 'A3': 1.427,
        'B3': 0.000, 'B4': 2.089, 'B5': 0.000, 'B6': 1.964, 'D3': 0.000, 'D4': 2.114,
    },
    6: {
        'd2': 2.534, 'd3': 0.848, 'c4': 0.953, 'A2': 0.483, 'A3': 1.287,
        'B3': 0.080, 'B4': 1.970, 'B5': 0.248, 'B6': 1.874, 'D3': 0.223, 'D4': 2.004,
    },
    7: {
        'd2': 2.704, 'd3': 0.833, 'c4': 0.963, 'A2': 0.419, 'A3': 1.182,
        'B3': 0.136, 'B4': 1.882, 'B5': 0.323, 'B6': 1.806, 'D3': 0.361, 'D4': 1.924,
    },
    8: {
        'd2': 2.847, 'd3': 0.820, 'c4': 0.972, 'A2': 0.373, 'A3': 1.099,
        'B3': 0.185, 'B4': 1.815, 'B5': 0.390, 'B6': 1.751, 'D3': 0.470, 'D4': 1.864,
    },
    9: {
        'd2': 2.970, 'd3': 0.808, 'c4': 0.978, 'A2': 0.337, 'A3': 1.032,
        'B3': 0.229, 'B4': 1.761, 'B5': 0.454, 'B6': 1.707, 'D3': 0.555, 'D4': 1.816,
    },
    10: {
        'd2': 3.078, 'd3': 0.797, 'c4': 0.984, 'A2': 0.308, 'A3': 0.975,
        'B3': 0.267, 'B4': 1.716, 'B5': 0.510, 'B6': 1.670, 'D3': 0.626, 'D4': 1.777,
    },
}
#: 常数表覆盖的最大子组容量（超出该范围按 n=10 的常数外推）
MAX_CONSTANTS_SUBGROUP: int = 10
#: 默认子组容量
DEFAULT_SUBGROUP: int = 5
#: 连续同侧判异的点数（Nelson 规则 2）
RUN_SIDE_LIMIT: int = 9
#: 连续递增/递减判异的点数（Nelson 规则 3）
RUN_TREND_LIMIT: int = 6
#: 2/3 点超出 2σ 的窗口长度
RUN_2_OF_3_LIMIT: int = 3
#: 4/5 点超出 1σ 的窗口长度
RUN_4_OF_5_LIMIT: int = 5
#: 连续落在中心线两侧（1σ 区外）的点数（Nelson 规则 5）
RUN_BOTH_SIDES_LIMIT: int = 8
#: 连续落在中心线 ±1σ 内的点数（Nelson 规则 6，区域 C）
RUN_WITHIN_1SIGMA_LIMIT: int = 15

def _to_float(value: Any) -> float | None:
    """把任意输入安全地转换为 float。

    :param value: 待转换的值（可为 None / 数字字符串）
    :return: 转换后的浮点数；无法转换时返回 None
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_values(values: Sequence[Any] | None) -> list[float]:
    """过滤出可用的数值列表。

    :param values: 原始数值序列
    :return: 全部为 float 的数值列表（丢弃 None 与非法值）
    """
    result: list[float] = []
    for item in values or []:
        number = _to_float(item)
        if number is not None:
            result.append(number)
    return result


def _norm_cdf(x: float) -> float:
    """标准正态分布累计概率函数（用 math.erf 手写，不引入 scipy）。

    :param x: 标准正态变量
    :return: P(Z <= x)
    """
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def judge_item(
    measured: float | None,
    nominal: float | None,
    tol_lower: float | None,
    tol_upper: float | None,
) -> str:
    """判定单个检验项的合格与否。

    规则：
    - 实测值为空 -> ``pending``（待判定）；
    - 至少给出一个公差边界时按闭区间判定（含边界值算合格）；
    - 只有标称值而没有任何上下限时信息不足 -> ``pending``；
    - 超出规格范围 -> ``ng``。

    :param measured: 实测值
    :param nominal: 标称值（信息不足时不参与判定，仅用于追溯）
    :param tol_lower: 公差下限
    :param tol_upper: 公差上限
    :return: ``ok`` / ``ng`` / ``pending``
    """
    number = _to_float(measured)
    if number is None:
        return "pending"
    lower = _to_float(tol_lower)
    upper = _to_float(tol_upper)
    if lower is None and upper is None:
        logger.debug(
            "检验项缺少公差上下限，无法判定（nominal=%s, measured=%s）", nominal, number
        )
        return "pending"
    if lower is not None and number < lower:
        return "ng"
    if upper is not None and number > upper:
        return "ng"
    return "ok"


def _estimate_ppm(
    values: list[float], mean: float, std: float, lsl: float | None, usl: float | None
) -> float:
    """正态近似估算不合格品率（PPM）。

    双边规格：``P(超出上界) + P(低于下界)``；单边规格使用对应的单尾近似。
    标准差为 0 时按常数过程处理：全部落在规格内记 0，否则记 1_000_000。

    :param values: 样本值
    :param mean: 样本均值
    :param std: 样本标准差
    :param lsl: 下规格限
    :param usl: 上规格限
    :return: 每百万件中的不合格数量（float）
    """
    if not values or (lsl is None and usl is None):
        return 0.0
    if std <= 0.0:
        inside = all(
            (lsl is None or value >= lsl) and (usl is None or value <= usl) for value in values
        )
        return 0.0 if inside else 1_000_000.0
    if lsl is not None and usl is not None:
        upper_tail = 1.0 - _norm_cdf((usl - mean) / std)
        lower_tail = _norm_cdf((lsl - mean) / std)
        return max(0.0, upper_tail + lower_tail) * 1_000_000.0
    if usl is not None:
        return max(0.0, 1.0 - _norm_cdf((usl - mean) / std)) * 1_000_000.0
    return max(0.0, _norm_cdf((lsl - mean) / std)) * 1_000_000.0


def compute_capability(
    values: list[float], lsl: float | None, usl: float | None
) -> dict:
    """计算过程能力指数。

    返回 ``{'n','mean','std','cp','cpk','ppm','out_of_spec'}``：

    - ``std`` 为样本标准差（自由度 n-1），``n < 2`` 时取 0.0；
    - ``cp`` 需要上下规格限齐全且 ``std > 0``，否则为 None；
    - ``cpk`` 同样需要上下规格限齐全且 ``std > 0``，否则为 None；
    - ``ppm`` 使用正态近似（math.erf 手写 CDF，不引入 scipy），单边规格用单尾近似；
    - ``out_of_spec`` 为落在规格区间之外的样本数。

    :param values: 实测值序列
    :param lsl: 下规格限
    :param usl: 上规格限
    :return: 过程能力统计结果
    """
    samples = _clean_values(values)
    n = len(samples)
    mean = sum(samples) / n if n else 0.0
    if n >= 2:
        variance = sum((value - mean) ** 2 for value in samples) / (n - 1)
        std = math.sqrt(variance)
    else:
        std = 0.0
    lower = _to_float(lsl)
    upper = _to_float(usl)
    both_limits = lower is not None and upper is not None
    cp: float | None = None
    cpk: float | None = None
    if both_limits and std > 0.0:
        cp = (upper - lower) / (6.0 * std)
        cpk = min((upper - mean) / (3.0 * std), (mean - lower) / (3.0 * std))
    out_of_spec = 0
    for value in samples:
        if (lower is not None and value < lower) or (upper is not None and value > upper):
            out_of_spec += 1
    return {
        "n": n,
        "mean": mean,
        "std": std,
        "cp": cp,
        "cpk": cpk,
        "ppm": _estimate_ppm(samples, mean, std, lower, upper),
        "out_of_spec": out_of_spec,
    }


def _group_values(values: list[float], subgroup: int) -> list[list[float]]:
    """按子组容量切分样本，尾组样本量不足 2 时丢弃。

    :param values: 样本序列
    :param subgroup: 子组容量
    :return: 子组列表
    """
    size = max(2, int(subgroup or DEFAULT_SUBGROUP))
    groups = [values[i : i + size] for i in range(0, len(values), size)]
    return [group for group in groups if len(group) >= 2]


def spc_constants(subgroup: int) -> dict[str, float]:
    """取子组容量对应的标准 SPC 常数。

    常数取自 AIAG/AS9100 标准表（见 :data:`SPC_CONSTANTS`）。子组容量超出
    表范围（2~10）时按 n=10 的常数外推，并记录告警日志提示外推风险。

    :param subgroup: 子组容量
    :return: 常数字典（含 d2/d3/c4/A2/A3/B3/B4/B5/B6/D3/D4）
    """
    size = max(2, int(subgroup or DEFAULT_SUBGROUP))
    if size in SPC_CONSTANTS:
        return dict(SPC_CONSTANTS[size])
    logger.warning(
        '子组容量 n=%s 超出标准 SPC 常数表范围（2~%s），按 n=%s 的常数外推',
        size,
        MAX_CONSTANTS_SUBGROUP,
        MAX_CONSTANTS_SUBGROUP,
    )
    return dict(SPC_CONSTANTS[MAX_CONSTANTS_SUBGROUP])


def _run_2_of_3_beyond_2sigma(
    points: list[float], ucl: float, lcl: float, ucl_2sigma: float, lcl_2sigma: float
) -> list[dict]:
    """判异规则：连续 3 点中有 2 点超出 2σ 分区（同一侧），或连续 3 点全部超出控制限。

    :param points: X-bar 序列
    :param ucl: X-bar 控制上限
    :param lcl: X-bar 控制下限
    :param ucl_2sigma: 2σ 分区上边界
    :param lcl_2sigma: 2σ 分区下边界
    :return: 判异列表
    """
    violations: list[dict] = []
    for end in range(RUN_2_OF_3_LIMIT - 1, len(points)):
        window = points[end - RUN_2_OF_3_LIMIT + 1 : end + 1]
        above = sum(1 for value in window if value > ucl_2sigma)
        below = sum(1 for value in window if value < lcl_2sigma)
        outside = sum(1 for value in window if value > ucl or value < lcl)
        if above < 2 and below < 2 and outside < RUN_2_OF_3_LIMIT:
            continue
        if above >= 2:
            detail = f'连续3点中有{above}点超出2σ分区上侧'
        elif below >= 2:
            detail = f'连续3点中有{below}点超出2σ分区下侧'
        else:
            detail = '连续3点全部超出控制限'
        violations.append(
            {
                "index": end,
                "rule": "run_2_of_3_beyond_2sigma",
                "chart": "xbar",
                "description": (
                    f'第{end - RUN_2_OF_3_LIMIT + 2}~{end + 1}点：{detail}'
                    f'（UCL={ucl:.4f}，LCL={lcl:.4f}）'
                ),
            }
        )
    return violations


def _run_4_of_5_beyond_1sigma(points: list[float], ucl_1sigma: float, lcl_1sigma: float) -> list[dict]:
    """判异规则：连续 5 点中有 4 点超出 1σ 分区（同一侧）。

    :param points: X-bar 序列
    :param ucl_1sigma: 1σ 分区上边界
    :param lcl_1sigma: 1σ 分区下边界
    :return: 判异列表
    """
    violations: list[dict] = []
    for end in range(RUN_4_OF_5_LIMIT - 1, len(points)):
        window = points[end - RUN_4_OF_5_LIMIT + 1 : end + 1]
        above = sum(1 for value in window if value > ucl_1sigma)
        below = sum(1 for value in window if value < lcl_1sigma)
        if above < 4 and below < 4:
            continue
        side_text = "上" if above >= 4 else "下"
        count = above if above >= 4 else below
        violations.append(
            {
                "index": end,
                "rule": "run_4_of_5_beyond_1sigma",
                "chart": "xbar",
                "description": (
                    f'第{end - RUN_4_OF_5_LIMIT + 2}~{end + 1}点中有{count}点超出1σ分区{side_text}侧'
                    f'（UCL(1σ)={ucl_1sigma:.4f}，LCL(1σ)={lcl_1sigma:.4f}）'
                ),
            }
        )
    return violations


def _run_8_both_sides(points: list[float], cl: float, sigma_xbar: float) -> list[dict]:
    """判异规则：连续 8 点落在中心线两侧（没有任何一点落在中心线 ±1σ 内）。

    :param points: X-bar 序列
    :param cl: 中心线
    :param sigma_xbar: X-bar 图的 σ（子组均值的标准误）
    :return: 判异列表
    """
    violations: list[dict] = []
    run = 0
    start = 0
    for index, value in enumerate(points):
        if abs(value - cl) > sigma_xbar:
            run += 1
            if run == 1:
                start = index
        else:
            run = 0
        if run == RUN_BOTH_SIDES_LIMIT:
            violations.append(
                {
                    "index": index,
                    "rule": "run_8_both_sides",
                    "chart": "xbar",
                    "description": (
                        f'第{start + 1}~{index + 1}点连续{RUN_BOTH_SIDES_LIMIT}点落在中心线两侧'
                        f'（无点落在中心线±1σ 内，CL={cl:.4f}）'
                    ),
                }
            )
            run = 0
    return violations


def _run_15_within_1sigma(points: list[float], cl: float, sigma_xbar: float) -> list[dict]:
    """判异规则：连续 15 点落在中心线 ±1σ 内（区域 C）。

    :param points: X-bar 序列
    :param cl: 中心线
    :param sigma_xbar: X-bar 图的 σ（子组均值的标准误）
    :return: 判异列表
    """
    violations: list[dict] = []
    run = 0
    start = 0
    for index, value in enumerate(points):
        if abs(value - cl) <= sigma_xbar:
            run += 1
            if run == 1:
                start = index
        else:
            run = 0
        if run == RUN_WITHIN_1SIGMA_LIMIT:
            violations.append(
                {
                    "index": index,
                    "rule": "run_15_within_1sigma",
                    "chart": "xbar",
                    "description": (
                        f'第{start + 1}~{index + 1}点连续{RUN_WITHIN_1SIGMA_LIMIT}点落在中心线±1σ 内'
                        f'（区域 C，CL={cl:.4f}）'
                    ),
                }
            )
            run = 0
    return violations


def xbar_r_chart(values: list[float], subgroup: int = DEFAULT_SUBGROUP) -> dict:
    """X-bar/R 控制图统计（按 AIAG/AS9100 标准控制限）。

    返回 ``{'cl','ucl','lcl','points','violations','rcl','rucl','rlcl','r_violations',...}``：

    - ``points`` 为各子组的 X-bar 序列（即图上的点），``r_points`` 为各子组的极差；
    - ``cl`` 为参与作图样本的总均值（中心线）；
    - X-bar 控制限按标准公式 ``UCL = X̿ + A2 * R-bar``、``LCL = X̿ - A2 * R-bar``，
      ``A2`` 取自标准常数表（见 :func:`spc_constants`），随子组容量变化；
    - R 图控制限 ``RUCL = D4 * R-bar``、``RLCL = D3 * R-bar``，``R-bar`` 为各子组极差的均值；
    - ``sigma`` 为过程标准差估计 ``R-bar / d2``；``sigma_xbar`` 为 X-bar 图的分区 σ
      （子组均值的标准误，取 ``A2 * R-bar / 3``，保证 3σ 分区边界与控制限严格一致）；
    - ``ucl_1sigma`` / ``lcl_1sigma``、``ucl_2sigma`` / ``lcl_2sigma`` 为围绕中心线的
      1σ、2σ 分区边界（区域 C 与区域 A），供分区判异规则使用；
    - ``violations`` 为 X-bar 图判异，``r_violations`` 为 R 图判异，两者每项形如
      ``{'index','rule','description'}``（另附 ``chart`` 标记所属图）。
      X-bar 图的 rule 取值：``beyond_control_limit``（点超出控制限）、
      ``run_9_same_side``（连续 9 点同侧）、``run_6_trend``（连续 6 点递增或递减）、
      ``run_2_of_3_beyond_2sigma``（连续 3 点中 2 点超出 2σ）、
      ``run_4_of_5_beyond_1sigma``（连续 5 点中 4 点超出 1σ）、
      ``run_8_both_sides``（连续 8 点落在中心线两侧）、
      ``run_15_within_1sigma``（连续 15 点落在中心线 ±1σ 内）；
      R 图的 rule 取值：``r_beyond_control_limit``（极差超出 R 图控制限）。

    :param values: 按时间顺序排列的实测值
    :param subgroup: 子组容量
    :return: 控制图统计结果
    """
    samples = _clean_values(values)
    size = max(2, int(subgroup or DEFAULT_SUBGROUP))
    groups = _group_values(samples, size)
    constants = spc_constants(size)
    if not groups:
        return {
            "cl": 0.0,
            "ucl": 0.0,
            "lcl": 0.0,
            "points": [],
            "violations": [],
            "rcl": 0.0,
            "rucl": 0.0,
            "rlcl": 0.0,
            "r_points": [],
            "r_violations": [],
            "sigma": 0.0,
            "sigma_xbar": 0.0,
            "ucl_1sigma": 0.0,
            "lcl_1sigma": 0.0,
            "ucl_2sigma": 0.0,
            "lcl_2sigma": 0.0,
            "constants": constants,
        }
    charted = [value for group in groups for value in group]
    points = [sum(group) / len(group) for group in groups]
    ranges = [max(group) - min(group) for group in groups]
    cl = sum(charted) / len(charted)
    rbar = sum(ranges) / len(ranges)
    d2 = constants["d2"]
    a2 = constants["A2"]
    d3 = constants["D3"]
    d4 = constants["D4"]
    # 过程标准差估计（由 R-bar 反推）与 X-bar 图的分区 σ
    sigma = rbar / d2 if d2 else 0.0
    sigma_xbar = a2 * rbar / 3.0
    # X-bar 图控制限：UCL = X̿ + A2 * R-bar
    ucl = cl + a2 * rbar
    lcl = cl - a2 * rbar
    # R 图控制限：RUCL = D4 * R-bar，RLCL = D3 * R-bar
    rcl = rbar
    rucl = d4 * rbar
    rlcl = d3 * rbar
    ucl_1sigma = cl + sigma_xbar
    lcl_1sigma = cl - sigma_xbar
    ucl_2sigma = cl + 2.0 * sigma_xbar
    lcl_2sigma = cl - 2.0 * sigma_xbar
    violations: list[dict] = []

    # 规则 1：任一点超出 UCL / LCL
    for index, point in enumerate(points):
        if point > ucl or point < lcl:
            side_text = "上" if point > ucl else "下"
            violations.append(
                {
                    "index": index,
                    "rule": "beyond_control_limit",
                    "chart": "xbar",
                    "description": (
                        f"第{index + 1}点超出{side_text}控制限"
                        f"（点值={point:.4f}，UCL={ucl:.4f}，LCL={lcl:.4f}）"
                    ),
                }
            )

    # 规则 2：连续 9 点位于中心线同一侧
    side = 0
    run = 0
    start = 0
    for index, point in enumerate(points):
        current = 0 if abs(point - cl) < 1e-12 else (1 if point > cl else -1)
        if current == 0:
            side = 0
            run = 0
            continue
        if current == side and run > 0:
            run += 1
        else:
            side = current
            run = 1
            start = index
        if run == RUN_SIDE_LIMIT:
            side_text = "上" if side > 0 else "下"
            violations.append(
                {
                    "index": index,
                    "rule": "run_9_same_side",
                    "chart": "xbar",
                    "description": (
                        f"第{start + 1}~{index + 1}点连续{RUN_SIDE_LIMIT}点位于中心线"
                        f"{side_text}侧（CL={cl:.4f}）"
                    ),
                }
            )
            run = 0
            side = 0

    # 规则 3：连续 6 点递增或递减
    increasing = 1
    decreasing = 1
    trend_start = 0
    for index in range(1, len(points)):
        if points[index] > points[index - 1]:
            increasing += 1
            decreasing = 1
            if increasing == RUN_TREND_LIMIT:
                trend_start = index - RUN_TREND_LIMIT + 1
        elif points[index] < points[index - 1]:
            decreasing += 1
            increasing = 1
            if decreasing == RUN_TREND_LIMIT:
                trend_start = index - RUN_TREND_LIMIT + 1
        else:
            increasing = 1
            decreasing = 1
        if increasing == RUN_TREND_LIMIT or decreasing == RUN_TREND_LIMIT:
            trend_text = "递增" if increasing == RUN_TREND_LIMIT else "递减"
            violations.append(
                {
                    "index": index,
                    "rule": "run_6_trend",
                    "chart": "xbar",
                    "description": (
                        f"第{trend_start + 1}~{index + 1}点连续{RUN_TREND_LIMIT}点{trend_text}"
                    ),
                }
            )
            increasing = 1
            decreasing = 1

    # 规则 4~7：基于 1σ / 2σ 分区的判异规则
    violations.extend(_run_2_of_3_beyond_2sigma(points, ucl, lcl, ucl_2sigma, lcl_2sigma))
    violations.extend(_run_4_of_5_beyond_1sigma(points, ucl_1sigma, lcl_1sigma))
    violations.extend(_run_8_both_sides(points, cl, sigma_xbar))
    violations.extend(_run_15_within_1sigma(points, cl, sigma_xbar))

    # R 图判异：极差超出 R 图控制限
    r_violations: list[dict] = []
    for index, value in enumerate(ranges):
        if value > rucl or value < rlcl:
            side_text = "上" if value > rucl else "下"
            r_violations.append(
                {
                    "index": index,
                    "rule": "r_beyond_control_limit",
                    "chart": "r",
                    "description": (
                        f"第{index + 1}组极差超出{side_text}控制限"
                        f"（R={value:.4f}，RUCL={rucl:.4f}，RLCL={rlcl:.4f}）"
                    ),
                }
            )

    return {
        "cl": cl,
        "ucl": ucl,
        "lcl": lcl,
        "points": points,
        "violations": violations,
        "rcl": rcl,
        "rucl": rucl,
        "rlcl": rlcl,
        "r_points": ranges,
        "r_violations": r_violations,
        "sigma": sigma,
        "sigma_xbar": sigma_xbar,
        "ucl_1sigma": ucl_1sigma,
        "lcl_1sigma": lcl_1sigma,
        "ucl_2sigma": ucl_2sigma,
        "lcl_2sigma": lcl_2sigma,
        "constants": constants,
    }


def _load_items(db: "Session | None", inspection: Any) -> list[Any]:
    """获取检验批次的检验项列表。

    优先使用已加载的 ``inspection.items``；为空且提供了会话时按 ordinal 从数据库补查。

    :param db: 数据库会话（可为 None）
    :param inspection: 检验批次对象
    :return: 检验项列表
    """
    items = list(getattr(inspection, "items", None) or [])
    if items or db is None:
        return items
    inspection_id = getattr(inspection, "id", None)
    if not inspection_id:
        return items
    try:
        from app.db.models import InspectionItem

        items = list(
            db.query(InspectionItem)
            .filter(InspectionItem.inspection_id == inspection_id)
            .order_by(InspectionItem.ordinal)
            .all()
        )
    except Exception as exc:  # pragma: no cover - 依赖数据库的异常路径
        logger.warning("加载检验项失败（inspection_id=%s）：%s", inspection_id, exc)
        items = []
    return items


def _first_spec(items: list[Any]) -> tuple[float | None, float | None, float | None, str]:
    """从检验项中提取标称值、上下限与单位。

    :param items: 同一检验特性的检验项
    :return: ``(nominal, lsl, usl, unit)``
    """
    nominal: float | None = None
    lsl: float | None = None
    usl: float | None = None
    unit = ""
    for item in items:
        if nominal is None:
            nominal = _to_float(getattr(item, "nominal", None))
        if lsl is None:
            lsl = _to_float(getattr(item, "tol_lower", None))
        if usl is None:
            usl = _to_float(getattr(item, "tol_upper", None))
        if not unit:
            unit = str(getattr(item, "unit", "") or "")
    return nominal, lsl, usl, unit


def analyze_inspection(db: "Session | None", inspection: Any) -> dict:
    """按检验特性聚合检验项，输出 SPC 统计结果。

    返回结构::

        {
          "characteristics": [
            {"characteristic","unit","nominal","lsl","usl","mean","std","cp","cpk",
             "ppm","out_of_spec","points","violations"}
          ],
          "summary": {"total","ok","ng","pass_rate"}
        }

    其中 ``points`` 为该特性的全部实测值（按 ordinal 排序），``violations`` 由
    :func:`xbar_r_chart` 计算；``pass_rate`` 为百分比（0-100，保留两位小数）。

    :param db: 数据库会话（可为 None）
    :param inspection: 检验批次对象
    :return: 聚合后的 SPC 统计结果
    """
    items = _load_items(db, inspection)
    groups: dict[str, list[Any]] = {}
    for item in items:
        characteristic = str(getattr(item, "characteristic", "") or "未命名特性")
        groups.setdefault(characteristic, []).append(item)

    characteristics: list[dict] = []
    for characteristic, group in groups.items():
        ordered = sorted(group, key=lambda item: getattr(item, "ordinal", 0) or 0)
        nominal, lsl, usl, unit = _first_spec(ordered)
        measured = [
            value
            for value in (_to_float(getattr(item, "measured", None)) for item in ordered)
            if value is not None
        ]
        capability = compute_capability(measured, lsl, usl)
        chart = xbar_r_chart(measured)
        characteristics.append(
            {
                "characteristic": characteristic,
                "unit": unit,
                "nominal": nominal,
                "lsl": lsl,
                "usl": usl,
                "mean": capability["mean"],
                "std": capability["std"],
                "cp": capability["cp"],
                "cpk": capability["cpk"],
                "ppm": capability["ppm"],
                "out_of_spec": capability["out_of_spec"],
                "points": measured,
                "violations": chart["violations"],
            }
        )

    ok = sum(1 for item in items if str(getattr(item, "judgment", "")).lower() == "ok")
    ng = sum(1 for item in items if str(getattr(item, "judgment", "")).lower() == "ng")
    total = len(items)
    pass_rate = round(ok / total * 100.0, 2) if total else 0.0
    return {
        "characteristics": characteristics,
        "summary": {"total": total, "ok": ok, "ng": ng, "pass_rate": pass_rate},
    }
