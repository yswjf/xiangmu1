'''不合格品影响范围分析。

刻意做成纯函数：输入是检验批次快照（纯 dict），不依赖数据库，
因此可以直接单元测试。统计口径统一为 0~100 的百分比。
'''
from __future__ import annotations

import math
from typing import Any

from app.services.quality.spc import compute_capability, xbar_r_chart

#: 默认配置
DEFAULT_IMPACT_CONFIG: dict[str, Any] = {
    'isolation_ratio': 1.5,      # 隔离数量 = 不合格数 * 系数
    'cpk_threshold': 1.33,       # 低于该值认为过程能力不足
    'history': 5,                # 趋势与过程能力取最近多少批
    'trend_threshold': 1.0,      # 合格率变化超过该百分点才算趋势
}


def inspection_snapshot(inspection: Any) -> dict:
    '''把检验批次 ORM 对象压成纯数据快照。

    :param inspection: Inspection 对象
    :return: 快照字典
    '''
    items = getattr(inspection, 'items', None) or []
    created_at = getattr(inspection, 'created_at', None)
    return {
        'id': getattr(inspection, 'id', ''),
        'code': getattr(inspection, 'code', ''),
        'product': getattr(inspection, 'product', ''),
        'line': getattr(inspection, 'line', ''),
        'batch_no': getattr(inspection, 'batch_no', ''),
        'quantity': getattr(inspection, 'quantity', 0) or 0,
        'created_at': created_at.isoformat() if created_at else '',
        'items': [
            {
                'characteristic': getattr(item, 'characteristic', '') or '',
                'nominal': getattr(item, 'nominal', None),
                'tol_lower': getattr(item, 'tol_lower', None),
                'tol_upper': getattr(item, 'tol_upper', None),
                'measured': getattr(item, 'measured', None),
                'judgment': getattr(item, 'judgment', '') or '',
                'defect_type': getattr(item, 'defect_type', '') or '',
            }
            for item in items
        ],
    }


def _summary(inspections: list[dict]) -> dict:
    '''统计一组批次的规模、不合格数与合格率（0~100）。'''
    total = 0
    ng = 0
    quantity = 0
    for inspection in inspections:
        quantity += int(inspection.get('quantity') or 0)
        for item in inspection.get('items') or []:
            total += 1
            if str(item.get('judgment') or '').lower() == 'ng':
                ng += 1
    pass_rate = round((total - ng) / total * 100, 2) if total else 0.0
    return {
        'count': len(inspections),
        'item_count': total,
        'ng_count': ng,
        'quantity': quantity,
        'pass_rate': pass_rate,
    }


def _capability(inspections: list[dict], history: int) -> list[dict]:
    '''按检验特性聚合实测值，计算过程能力。'''
    grouped: dict[str, dict[str, Any]] = {}
    for inspection in inspections[-history:]:
        for item in inspection.get('items') or []:
            characteristic = str(item.get('characteristic') or '').strip()
            measured = item.get('measured')
            if not characteristic or measured is None:
                continue
            bucket = grouped.setdefault(
                characteristic,
                {'values': [], 'lsl': None, 'usl': None, 'ng': 0},
            )
            bucket['values'].append(float(measured))
            if bucket['lsl'] is None and item.get('tol_lower') is not None:
                bucket['lsl'] = float(item['tol_lower'])
            if bucket['usl'] is None and item.get('tol_upper') is not None:
                bucket['usl'] = float(item['tol_upper'])
            if str(item.get('judgment') or '').lower() == 'ng':
                bucket['ng'] += 1

    result: list[dict] = []
    for characteristic, bucket in grouped.items():
        values = bucket['values']
        capability = compute_capability(values, bucket['lsl'], bucket['usl'])
        chart = xbar_r_chart(values)
        result.append(
            {
                'characteristic': characteristic,
                'n': capability.get('n', len(values)),
                'mean': capability.get('mean'),
                'std': capability.get('std'),
                'cp': capability.get('cp'),
                'cpk': capability.get('cpk'),
                'ppm': capability.get('ppm'),
                'out_of_spec': capability.get('out_of_spec', 0),
                'lsl': bucket['lsl'],
                'usl': bucket['usl'],
                'violations': chart.get('violations', []),
            }
        )
    result.sort(key=lambda item: (item.get('cpk') is None, item.get('cpk') or 0))
    return result


def _trend(inspections: list[dict], threshold: float) -> dict:
    '''按批次顺序计算合格率趋势方向。'''
    series = [
        {
            'code': inspection.get('code', ''),
            'created_at': inspection.get('created_at', ''),
            'pass_rate': _summary([inspection])['pass_rate'],
            'ng_count': _summary([inspection])['ng_count'],
        }
        for inspection in inspections
    ]
    if len(series) < 2:
        return {'series': series, 'direction': 'flat'}
    first = series[0]['pass_rate']
    last = series[-1]['pass_rate']
    delta = last - first
    if delta >= threshold:
        direction = 'up'
    elif delta <= -threshold:
        direction = 'down'
    else:
        direction = 'flat'
    return {'series': series, 'direction': direction, 'delta': round(delta, 2)}


def analyze_impact(
    ncr: dict,
    inspections: list[dict],
    config: dict | None = None,
) -> dict:
    '''计算不合格品的影响范围并给出隔离建议。

    :param ncr: 不合格品单信息，键包括 code、line、batch_no、characteristic、
        ng_quantity、quantity
    :param inspections: 检验批次快照列表（由 inspection_snapshot 生成）
    :param config: 阈值配置
    :return: 影响范围字典
    '''
    cfg = {**DEFAULT_IMPACT_CONFIG, **(config or {})}
    ncr = ncr or {}
    all_inspections = list(inspections or [])

    batch_no = str(ncr.get('batch_no') or '')
    line = str(ncr.get('line') or '')
    characteristic = str(ncr.get('characteristic') or '')

    same_batch = [item for item in all_inspections if not batch_no or item.get('batch_no') == batch_no]
    same_line = [item for item in all_inspections if not line or item.get('line') == line]
    if characteristic:
        same_char = [
            item
            for item in all_inspections
            if any(
                str(sub.get('characteristic') or '').strip() == characteristic
                for sub in item.get('items') or []
            )
        ]
    else:
        same_char = []

    batch_summary = _summary(same_batch)
    line_summary = _summary(same_line)
    char_summary = _summary(same_char)

    capability = _capability(same_line or all_inspections, int(cfg['history']))
    warnings: list[str] = []
    for item in capability:
        if item.get('cpk') is None:
            warnings.append(f'样本量不足的特性：{item["characteristic"]}（n={item.get("n")}），CPK 不可用')
        elif item.get('cpk') < float(cfg['cpk_threshold']):
            warnings.append(
                f'特性 {item["characteristic"]} 的 Cpk={item["cpk"]:.2f} 低于阈值 {cfg["cpk_threshold"]}'
            )

    related = []
    for inspection in same_line or same_batch:
        summary = _summary([inspection])
        related.append(
            {
                'id': inspection.get('id', ''),
                'code': inspection.get('code', ''),
                'line': inspection.get('line', ''),
                'batch_no': inspection.get('batch_no', ''),
                'ng_count': summary['ng_count'],
                'total': summary['item_count'],
                'pass_rate': summary['pass_rate'],
                'created_at': inspection.get('created_at', ''),
            }
        )

    ng_count = batch_summary['ng_count'] or int(ncr.get('ng_quantity') or 0)
    suggested = int(math.ceil(ng_count * float(cfg['isolation_ratio'])))
    scope = 'same_line'
    escalate = False
    for item in capability:
        cpk = item.get('cpk')
        if cpk is not None and cpk < float(cfg['cpk_threshold']):
            escalate = True
        if item.get('violations'):
            escalate = True
    if escalate and batch_summary['quantity']:
        suggested = int(batch_summary['quantity'])
        scope = 'same_batch'

    risk_level = 'low'
    if ng_count >= 3 or escalate:
        risk_level = 'high'
    elif ng_count >= 1:
        risk_level = 'medium'

    summary_text = (
        f'同批次 {batch_summary["count"]} 个检验批次出现 {batch_summary["ng_count"]} 项不合格，'
        f'批次合格率 {batch_summary["pass_rate"]}%；'
        f'同产线近 {len(related)} 批合格率 {line_summary["pass_rate"]}%；'
        f'建议隔离 {suggested} 件。'
    )

    return {
        'summary': summary_text,
        'risk_level': risk_level,
        'scope': {
            'same_batch': batch_summary,
            'same_line': line_summary,
            'same_characteristic': char_summary,
        },
        'capability': capability,
        'trend': _trend(same_line or same_batch, float(cfg['trend_threshold'])),
        'related_inspections': related,
        'isolation': {
            'suggested_quantity': suggested,
            'ratio': cfg['isolation_ratio'],
            'scope': scope,
            'reason': (
                '特性 CPK 低于阈值或控制图判异，升级为整批隔离'
                if escalate
                else f'同批次不合格 {ng_count} 项乘以隔离系数 {cfg["isolation_ratio"]}'
            ),
        },
        'warnings': warnings,
    }
