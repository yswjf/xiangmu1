'''主动质量预警规则引擎。

刻意做成纯函数：输入是检验批次快照（纯 dict），输出告警字典列表，
因此可以直接单元测试，不需要数据库。

口径约定：pass_rate 一律为 0~100 的百分比。
'''
from __future__ import annotations

import hashlib
from typing import Any

from app.services.quality.impact import inspection_snapshot
from app.services.quality.spc import compute_capability, xbar_r_chart

#: 规则清单
ALERT_RULES: tuple[str, ...] = (
    'cpk_below_threshold',
    'pass_rate_drop',
    'control_violation',
    'defect_concentration',
    'consecutive_out_of_spec',
)

#: 规则默认阈值
DEFAULT_ALERT_CONFIG: dict[str, Any] = {
    'cpk_below_threshold': {'cpk_threshold': 1.33, 'warn_threshold': 1.0, 'min_samples': 5, 'history': 5},
    'pass_rate_drop': {'drop_points': 10.0, 'history': 3},
    'control_violation': {'subgroup': 5},
    'defect_concentration': {'top_ratio': 0.5, 'min_count': 3},
    'consecutive_out_of_spec': {'consecutive': 2, 'critical_consecutive': 3, 'history': 5},
}

#: 单个批次最多产生多少条告警（控噪用，非规则阈值）
MAX_ALERTS_PER_INSPECTION = 5
#: 单批次告警上限在配置字典里的键名（顶层参数，不是规则）
MAX_PER_INSPECTION_KEY = 'max_per_inspection'

#: 告警级别
ALERT_LEVELS: tuple[str, ...] = ('critical', 'warning', 'info')

#: 级别中文名
ALERT_LEVEL_LABELS: dict[str, str] = {'critical': '严重', 'warning': '警告', 'info': '提示'}


def _pass_rate(inspection: dict) -> float:
    '''批次的合格率（0~100）。'''
    items = inspection.get('items') or []
    if not items:
        return 0.0
    ng = sum(1 for item in items if str(item.get('judgment') or '').lower() == 'ng')
    return round((len(items) - ng) / len(items) * 100, 2)


def _ng_items(inspection: dict) -> list[dict]:
    '''批次里的不合格项。'''
    return [item for item in (inspection.get('items') or []) if str(item.get('judgment') or '').lower() == 'ng']


#: 按特性而非按批次去重的规则：同一特性持续异常时只保留一条告警，
#: 避免同一个问题在每一批上重复刷屏（告警疲劳）
CHARACTERISTIC_SCOPED_RULES = frozenset({'cpk_below_threshold', 'consecutive_out_of_spec'})


def fingerprint(rule: str, inspection_id: str, characteristic: str = '', level: str = '') -> str:
    '''告警去重指纹。

    过程能力与连续超差类规则按特性去重（同一特性只告一次），
    其余规则按批次去重。

    :param rule: 规则名
    :param inspection_id: 批次 ID
    :param characteristic: 检验特性
    :param level: 告警级别
    :return: 指纹字符串
    '''
    if rule in CHARACTERISTIC_SCOPED_RULES and characteristic:
        raw = '|'.join([rule, characteristic, level])
    else:
        raw = '|'.join([rule, inspection_id or '', characteristic or '', level])
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:32]


def _base_alert(rule: str, level: str, title: str, detail: str, inspection: dict, **extra) -> dict:
    '''构造告警字典的公共字段。'''
    alert = {
        'rule': rule,
        'level': level,
        'level_label': ALERT_LEVEL_LABELS.get(level, level),
        'title': title,
        'detail': detail,
        'inspection_id': inspection.get('id', ''),
        'inspection_code': inspection.get('code', ''),
        'line': inspection.get('line', ''),
        'batch_no': inspection.get('batch_no', ''),
        'characteristic': extra.pop('characteristic', ''),
        'metrics': extra.pop('metrics', {}),
        'suggested_action': extra.pop('suggested_action', ''),
    }
    alert['fingerprint'] = fingerprint(rule, alert['inspection_id'], alert['characteristic'], level)
    return alert


def check_cpk(history: list[dict], index: int, config: dict) -> list[dict]:
    """过程能力不足告警：某特性在最近若干批的实测值算出的 CPK 低于阈值。

    制造业每批通常只抽检一件，因此过程能力按**跨批次聚合**计算更符合实际。
    """
    rule_config = config['cpk_below_threshold']
    window = int(rule_config.get('history', 5))
    current = history[index]

    grouped: dict[str, dict[str, Any]] = {}
    for inspection in history[max(0, index - window + 1) : index + 1]:
        for item in inspection.get('items') or []:
            characteristic = str(item.get('characteristic') or '').strip()
            if not characteristic or item.get('measured') is None:
                continue
            bucket = grouped.setdefault(
                characteristic, {'values': [], 'lower': None, 'upper': None}
            )
            bucket['values'].append(float(item['measured']))
            if bucket['lower'] is None and item.get('tol_lower') is not None:
                bucket['lower'] = item['tol_lower']
            if bucket['upper'] is None and item.get('tol_upper') is not None:
                bucket['upper'] = item['tol_upper']

    current_chars = {
        str(item.get('characteristic') or '').strip()
        for item in (current.get('items') or [])
        if str(item.get('characteristic') or '').strip()
    }

    alerts: list[dict] = []
    for characteristic in sorted(current_chars):
        bucket = grouped.get(characteristic)
        if not bucket:
            continue
        values = bucket['values']
        if len(values) < int(rule_config['min_samples']):
            continue
        capability = compute_capability(values, bucket['lower'], bucket['upper'])
        cpk = capability.get('cpk')
        if cpk is None or cpk >= float(rule_config['cpk_threshold']):
            continue
        level = 'critical' if cpk < float(rule_config['warn_threshold']) else 'warning'
        alerts.append(
            _base_alert(
                'cpk_below_threshold',
                level,
                f'特性 {characteristic} 过程能力不足：Cpk={cpk:.2f} < {rule_config["cpk_threshold"]}',
                f'批次 {current.get("code", "")} 的 {characteristic} 特性，近 {len(values)} 次实测的 Cpk={cpk:.2f}'
                f'（PPM={round(capability.get("ppm") or 0)}），低于阈值 {rule_config["cpk_threshold"]}，'
                f'过程能力不足需要改善。',
                current,
                characteristic=characteristic,
                metrics={
                    'cpk': cpk,
                    'cp': capability.get('cp'),
                    'n': capability.get('n'),
                    'ppm': capability.get('ppm'),
                    'threshold': rule_config['cpk_threshold'],
                },
                suggested_action='冻结该特性工序并排查刀具补偿、夹具与来料波动，安排全尺寸复测。',
            )
        )
    return alerts


def check_pass_rate_drop(history: list[dict], index: int, config: dict) -> list[dict]:
    '''合格率突降告警：与前若干批的均合格率相比下降超过阈值。'''
    rule_config = config['pass_rate_drop']
    window = int(rule_config['history'])
    if index < window:
        return []
    previous = history[index - window : index]
    if not previous:
        return []
    baseline = sum(_pass_rate(item) for item in previous) / len(previous)
    current = _pass_rate(history[index])
    drop = baseline - current
    if drop < float(rule_config['drop_points']):
        return []
    level = 'critical' if drop >= float(rule_config['drop_points']) * 2 else 'warning'
    inspection = history[index]
    return [
        _base_alert(
            'pass_rate_drop',
            level,
            f'批次合格率突降 {drop:.1f} 个百分点',
            f'批次 {inspection.get("code", "")} 合格率 {current}%，'
            f'较前 {window} 批平均 {baseline:.1f}% 下降 {drop:.1f} 个百分点。',
            inspection,
            metrics={
                'current_pass_rate': current,
                'baseline_pass_rate': round(baseline, 2),
                'drop_points': round(drop, 2),
                'threshold': rule_config['drop_points'],
                'window': window,
            },
            suggested_action='核查该批次的人机料法环变更，必要时扩大抽检并开立不合格品单。',
        )
    ]


def check_control_violation(inspection: dict, config: dict) -> list[dict]:
    '''控制图判异告警：按批次为子组做 X-bar 判异。'''
    rule_config = config['control_violation']
    grouped: dict[str, list[float]] = {}
    for item in inspection.get('items') or []:
        characteristic = str(item.get('characteristic') or '').strip()
        if not characteristic or item.get('measured') is None:
            continue
        grouped.setdefault(characteristic, []).append(float(item['measured']))

    alerts: list[dict] = []
    for characteristic, values in grouped.items():
        if len(values) < 2:
            continue
        chart = xbar_r_chart(values, subgroup=int(rule_config['subgroup']))
        violations = list(chart.get('violations') or []) + list(chart.get('r_violations') or [])
        if not violations:
            continue
        critical_rules = {'beyond_control_limit', 'r_beyond_control_limit'}
        level = 'critical' if any(item.get('rule') in critical_rules for item in violations) else 'warning'
        rules = '、'.join(item.get('rule', '') for item in violations)
        alerts.append(
            _base_alert(
                'control_violation',
                level,
                f'特性 {characteristic} 控制图判异（{rules}）',
                f'批次 {inspection.get("code", "")} 的 {characteristic} 特性命中控制图判异规则：'
                + '；'.join(str(item.get('description') or '') for item in violations),
                inspection,
                characteristic=characteristic,
                metrics={
                    'cl': chart.get('cl'),
                    'ucl': chart.get('ucl'),
                    'lcl': chart.get('lcl'),
                    'rcl': chart.get('rcl'),
                    'rucl': chart.get('rucl'),
                    'rlcl': chart.get('rlcl'),
                    'violations': violations,
                },
                suggested_action='按判异规则定位异常点，确认是否存在刀具磨损、夹具松动或来料波动。',
            )
        )
    return alerts


def check_defect_concentration(inspection: dict, config: dict) -> list[dict]:
    '''不良类型集中告警：批内单一不良类型占比过高。'''
    rule_config = config['defect_concentration']
    ng_items = _ng_items(inspection)
    if len(ng_items) < int(rule_config['min_count']):
        return []
    counter: dict[str, int] = {}
    for item in ng_items:
        defect_type = str(item.get('defect_type') or '').strip() or '未分类'
        counter[defect_type] = counter.get(defect_type, 0) + 1
    top_type, top_count = max(counter.items(), key=lambda pair: pair[1])
    ratio = top_count / len(ng_items)
    if ratio < float(rule_config['top_ratio']):
        return []
    return [
        _base_alert(
            'defect_concentration',
            'warning',
            f'不良类型集中：{top_type} 占本批不合格 {ratio * 100:.0f}%',
            f'批次 {inspection.get("code", "")} 共 {len(ng_items)} 项不合格，其中 {top_type} 有 {top_count} 项，'
            f'占比 {ratio * 100:.0f}%，属于单一原因主导，优先排查共性因素。',
            inspection,
            metrics={
                'defect_type': top_type,
                'count': top_count,
                'total_ng': len(ng_items),
                'ratio': round(ratio, 4),
                'threshold': rule_config['top_ratio'],
            },
            suggested_action='优先排查该缺陷对应的工序参数与刀具状态，确认是否存在共性原因。',
        )
    ]


def check_consecutive_out_of_spec(history: list[dict], index: int, config: dict) -> list[dict]:
    '''连续批次超差告警：同一特性连续多批出现不合格。'''
    rule_config = config['consecutive_out_of_spec']
    consecutive_needed = int(rule_config['consecutive'])
    window = int(rule_config['history'])
    if index + 1 < consecutive_needed:
        return []

    # 统计截至当前批次，每个特性连续出现 NG 的批次数
    streaks: dict[str, int] = {}
    for item in history[max(0, index - window + 1) : index + 1]:
        for sub in item.get('items') or []:
            characteristic = str(sub.get('characteristic') or '').strip()
            if not characteristic:
                continue
            if str(sub.get('judgment') or '').lower() == 'ng':
                streaks[characteristic] = streaks.get(characteristic, 0) + 1
            else:
                streaks[characteristic] = 0

    inspection = history[index]
    alerts: list[dict] = []
    for characteristic, streak in streaks.items():
        if streak < consecutive_needed:
            continue
        level = 'critical' if streak >= int(rule_config['critical_consecutive']) else 'warning'
        alerts.append(
            _base_alert(
                'consecutive_out_of_spec',
                level,
                f'特性 {characteristic} 连续 {streak} 批出现不合格',
                f'批次 {inspection.get("code", "")} 起，{characteristic} 特性已连续 {streak} 批出现不合格，'
                f'属于系统性异常而非偶发波动。',
                inspection,
                characteristic=characteristic,
                metrics={'consecutive': streak, 'threshold': consecutive_needed},
                suggested_action='按系统性异常处理：冻结批次、开立不合格品单并做工艺参数专项排查。',
            )
        )
    return alerts


def merge_alert_config(config: dict | None) -> dict[str, dict]:
    '''把配置合并成最终生效的规则阈值。

    - ``config`` 为 None：使用全部默认规则；
    - ``config`` 不为 None：只有出现在 ``config`` 里的规则才生效（被停用的规则
      不会被默认值"复活"），阈值为默认值与 ``config`` 覆盖值的合并结果。

    :param config: 规则阈值配置（可为 None）
    :return: 规则 -> 阈值字典
    '''
    if config is None:
        return {rule: dict(thresholds) for rule, thresholds in DEFAULT_ALERT_CONFIG.items()}
    merged: dict[str, dict] = {}
    for rule in ALERT_RULES:
        if rule not in config:
            continue
        thresholds = dict(DEFAULT_ALERT_CONFIG.get(rule, {}))
        overrides = config.get(rule) or {}
        if isinstance(overrides, dict):
            thresholds.update(overrides)
        merged[rule] = thresholds
    return merged


def evaluate_alerts(inspections: list[dict], config: dict | None = None) -> list[dict]:
    '''对一批检验批次执行全部预警规则。

    :param inspections: 检验批次快照列表（由 inspection_snapshot 生成）
    :param config: 规则阈值配置，缺省用 DEFAULT_ALERT_CONFIG；传入时以它为准——
        只有出现在 config 里的规则才会被评估（停用的规则不会再被默认值复活），
        每条规则的阈值为默认值与 config 覆盖值的合并结果
    :return: 告警列表
    '''
    cfg = merge_alert_config(config)
    ordered = sorted(inspections or [], key=lambda item: str(item.get('created_at') or ''))
    alerts: list[dict] = []
    for index, inspection in enumerate(ordered):
        if 'cpk_below_threshold' in cfg:
            alerts.extend(check_cpk(ordered, index, cfg))
        if 'control_violation' in cfg:
            alerts.extend(check_control_violation(inspection, cfg))
        if 'defect_concentration' in cfg:
            alerts.extend(check_defect_concentration(inspection, cfg))
        if 'pass_rate_drop' in cfg:
            alerts.extend(check_pass_rate_drop(ordered, index, cfg))
        if 'consecutive_out_of_spec' in cfg:
            alerts.extend(check_consecutive_out_of_spec(ordered, index, cfg))

    # 同一指纹只保留一条
    unique: dict[str, dict] = {}
    for alert in alerts:
        unique.setdefault(alert['fingerprint'], alert)
    result = list(unique.values())

    # 单批告警上限：按级别排序后裁剪，避免一次扫描刷出几十条噪声
    limit = int((config or {}).get(MAX_PER_INSPECTION_KEY) or 0)
    if not limit:
        limit = MAX_ALERTS_PER_INSPECTION
    per_inspection: dict[str, int] = {}
    trimmed: list[dict] = []
    for alert in sorted(result, key=lambda item: 0 if item['level'] == 'critical' else 1):
        key = alert.get('inspection_id') or ''
        if per_inspection.get(key, 0) >= limit:
            continue
        per_inspection[key] = per_inspection.get(key, 0) + 1
        trimmed.append(alert)
    return trimmed
