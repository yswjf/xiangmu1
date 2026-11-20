"""SPC 统计服务：判定规则、过程能力（CP/CPK/PPM）、X-bar/R 控制图与检验批次聚合。

所有统计均为纯 Python 实现，不依赖 numpy / scipy，便于在任意环境单测。
"""

from __future__ import annotations

import math
from typing import Any, Sequence, TYPE_CHECKING

from app.services.quality import get_logger

if TYPE_CHECKING:  # pragma: no cover - 仅用于类型检查
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

#: R 图常数 D4（控制上限系数），任务书指定采用 n=5 的取值
D4_CONSTANT: float = 3.267
#: R 图常数 D3（控制下限系数）
D3_CONSTANT: float = 0.0
#: 默认子组容量
DEFAULT_SUBGROUP: int = 5
#: 连续同侧判异的点数（Nelson 规则 2）
RUN_SIDE_LIMIT: int = 9
#: 连续递增/递减判异的点数（Nelson 规则 3）
RUN_TREND_LIMIT: int = 6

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


def xbar_r_chart(values: list[float], subgroup: int = DEFAULT_SUBGROUP) -> dict:
    """X-bar/R 控制图统计。

    返回 ``{'cl','ucl','lcl','points','violations'}``：

    - ``points`` 为各子组的 X-bar 序列（即图上的点）；
    - ``cl`` 为参与作图样本的总均值；
    - 控制限按任务书约定 ``ucl = cl + D4 * (R-bar / sqrt(n))``、``lcl = cl - D4 * (R-bar / sqrt(n))``；
    - ``violations`` 每项形如 ``{'index','rule','description'}``，rule 取值：
      ``beyond_control_limit``（点超出控制限）、``run_9_same_side``（连续 9 点同侧）、
      ``run_6_trend``（连续 6 点递增或递减）。

    :param values: 按时间顺序排列的实测值
    :param subgroup: 子组容量
    :return: 控制图统计结果
    """
    samples = _clean_values(values)
    size = max(2, int(subgroup or DEFAULT_SUBGROUP))
    groups = _group_values(samples, size)
    if not groups:
        return {"cl": 0.0, "ucl": 0.0, "lcl": 0.0, "points": [], "violations": []}
    charted = [value for group in groups for value in group]
    points = [sum(group) / len(group) for group in groups]
    ranges = [max(group) - min(group) for group in groups]
    cl = sum(charted) / len(charted)
    rbar = sum(ranges) / len(ranges)
    margin = D4_CONSTANT * (rbar / math.sqrt(size))
    ucl = cl + margin
    lcl = cl - margin
    violations: list[dict] = []

    # 规则 1：任一点超出 UCL / LCL
    for index, point in enumerate(points):
        if point > ucl or point < lcl:
            side_text = "上" if point > ucl else "下"
            violations.append(
                {
                    "index": index,
                    "rule": "beyond_control_limit",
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
                    "description": (
                        f"第{trend_start + 1}~{index + 1}点连续{RUN_TREND_LIMIT}点{trend_text}"
                    ),
                }
            )
            increasing = 1
            decreasing = 1

    return {
        "cl": cl,
        "ucl": ucl,
        "lcl": lcl,
        "points": points,
        "violations": violations,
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
