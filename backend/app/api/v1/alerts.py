'''质量预警中心接口。'''
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_admin_user, get_current_user
from app.db.models import QualityAlert, User
from app.db.session import get_db
from app.schemas.alerts import (
    AlertAckIn,
    AlertInterpretIn,
    AlertOut,
    AlertToNcrIn,
    ScanIn,
)

router = APIRouter(prefix='/alerts', tags=['质量预警'])


def _get_alert(db: Session, alert_id: str) -> QualityAlert:
    '''取出告警，不存在则报 404。'''
    alert = db.get(QualityAlert, alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='告警不存在')
    return alert


@router.get('', summary='告警列表')
def list_alerts(
    level: str = '',
    status_filter: str = '',
    rule: str = '',
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    '''按级别、状态与规则过滤告警。'''
    from app.services.quality.alert_service import alert_to_dict

    query = select(QualityAlert).order_by(QualityAlert.created_at.desc())
    if level:
        query = query.where(QualityAlert.level == level)
    if status_filter:
        query = query.where(QualityAlert.status == status_filter)
    if rule:
        query = query.where(QualityAlert.rule == rule)
    rows = db.scalars(query.offset(offset).limit(limit)).all()
    return [alert_to_dict(item) for item in rows]


@router.get('/summary', summary='告警统计')
def alerts_summary(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''未处理、严重、已确认等统计与近 30 天趋势。'''
    rows = db.scalars(select(QualityAlert)).all()
    since = datetime.now(timezone.utc) - timedelta(days=30)
    by_rule: dict[str, int] = {}
    trend: dict[str, int] = {}
    for item in rows:
        by_rule[item.rule] = by_rule.get(item.rule, 0) + 1
        if item.created_at and item.created_at >= since:
            key = item.created_at.strftime('%Y-%m-%d')
            trend[key] = trend.get(key, 0) + 1
    return {
        'total': len(rows),
        'open': sum(1 for item in rows if item.status == 'open'),
        'critical': sum(1 for item in rows if item.level == 'critical'),
        'warning': sum(1 for item in rows if item.level == 'warning'),
        'acknowledged': sum(1 for item in rows if item.status == 'acknowledged'),
        'closed': sum(1 for item in rows if item.status == 'closed'),
        'recent_7d': sum(
            1 for item in rows if item.created_at and item.created_at >= datetime.now(timezone.utc) - timedelta(days=7)
        ),
        'by_rule': [{'rule': key, 'count': value} for key, value in sorted(by_rule.items(), key=lambda pair: -pair[1])],
        'trend': [{'date': key, 'count': value} for key, value in sorted(trend.items())],
    }


@router.get('/rules', summary='预警规则说明与阈值')
def alert_rules(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''返回规则清单与当前阈值，便于前端展示与后续配置化。'''
    from app.services.quality.alerts import ALERT_LEVEL_LABELS, ALERT_RULES, DEFAULT_ALERT_CONFIG

    descriptions = {
        'cpk_below_threshold': '过程能力不足：特性 CPK 低于阈值',
        'pass_rate_drop': '合格率突降：较前若干批均值下降超过阈值',
        'control_violation': '控制图判异：按批次为子组命中判异规则',
        'defect_concentration': '不良类型集中：批内单一不良类型占比过高',
        'consecutive_out_of_spec': '连续批次超差：同一特性连续多批不合格',
    }
    from app.services.quality.alert_config import load_thresholds, threshold_overrides

    effective = load_thresholds(db)
    return {
        'rules': [
            {
                'rule': rule,
                'description': descriptions.get(rule, rule),
                'config': effective.get(rule, DEFAULT_ALERT_CONFIG.get(rule, {})),
                'default': DEFAULT_ALERT_CONFIG.get(rule, {}),
            }
            for rule in ALERT_RULES
        ],
        'levels': ALERT_LEVEL_LABELS,
        'overrides': threshold_overrides(db),
    }


@router.put('/rules/{rule}', summary='更新告警规则阈值')
def update_rule(
    rule: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_admin_user),
) -> dict:
    """覆盖某条规则的阈值（质量主管权限），保存后对新扫描立即生效。

    :param rule: 规则名
    :param payload: ``{"config": {...}, "level": "warning", "enabled": true}``；
        ``enabled`` 缺省为 true，传 false 表示停用该规则（停用后不再参与扫描）
    :param db: 数据库会话
    :param user: 当前用户
    :return: 更新后的规则
    :raises HTTPException: 规则名不存在时返回 400
    """
    from app.services.quality.alert_config import save_threshold

    enabled = payload.get('enabled')
    try:
        row = save_threshold(
            db,
            rule,
            payload.get('config') or {},
            level=str(payload.get('level') or 'warning'),
            operator=user.username,
            enabled=True if enabled is None else bool(enabled),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        'rule': row.rule,
        'level': row.level,
        'config': row.config or {},
        'enabled': row.enabled,
        'updated_by': row.updated_by,
        'updated_at': row.updated_at,
    }


@router.get('/{alert_id}', response_model=AlertOut, summary='告警详情')
def get_alert(
    alert_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> AlertOut:
    '''返回告警详情。'''
    from app.services.quality.alert_service import alert_to_dict

    return AlertOut(**alert_to_dict(_get_alert(db, alert_id)))


@router.post('/scan', summary='手动扫描并生成告警')
def scan(
    payload: ScanIn,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''按统计规则扫描检验批次，生成告警（不调用大模型）。'''
    from app.services.quality.alert_service import scan_alerts

    result = scan_alerts(
        db,
        lookback_days=payload.lookback_days,
        inspection_ids=payload.inspection_ids or None,
    )
    return result


@router.post('/{alert_id}/interpret', response_model=AlertOut, summary='AI 解读告警')
def interpret(
    alert_id: str,
    payload: AlertInterpretIn,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> AlertOut:
    '''检索依据并由大模型生成处置建议，模型不可用时降级为规则建议。'''
    from app.services.quality.alert_service import alert_to_dict, interpret_alert

    try:
        alert = interpret_alert(db, alert_id, payload.kb_ids or None)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return AlertOut(**alert_to_dict(alert))


@router.post('/{alert_id}/acknowledge', response_model=AlertOut, summary='确认告警')
def acknowledge(
    alert_id: str,
    payload: AlertAckIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AlertOut:
    '''把告警标记为已确认。'''
    from app.services.quality.alert_service import alert_to_dict

    alert = _get_alert(db, alert_id)
    alert.status = 'acknowledged'
    alert.ack_by = user.username
    alert.ack_note = payload.note
    alert.ack_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(alert)
    return AlertOut(**alert_to_dict(alert))


@router.post('/{alert_id}/close', response_model=AlertOut, summary='关闭告警')
def close(
    alert_id: str,
    payload: AlertAckIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AlertOut:
    '''关闭告警。'''
    from app.services.quality.alert_service import alert_to_dict

    alert = _get_alert(db, alert_id)
    alert.status = 'closed'
    alert.closed_by = user.username
    alert.closed_at = datetime.now(timezone.utc)
    if payload.note:
        alert.ack_note = payload.note
    db.commit()
    db.refresh(alert)
    return AlertOut(**alert_to_dict(alert))


@router.post('/{alert_id}/to-ncr', summary='由告警开立不合格品单')
def to_ncr(
    alert_id: str,
    payload: AlertToNcrIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    '''把告警转成不合格品单，进入 MRB 处置流程。'''
    from app.api.v1.ncr import _to_out
    from app.services.quality.ncr import create_ncr

    alert = _get_alert(db, alert_id)
    ncr = create_ncr(
        db,
        {
            'title': payload.title or alert.title,
            'product': '',
            'line': alert.line,
            'batch_no': alert.batch_no,
            'quantity': 0,
            'ng_quantity': 1,
            'severity': payload.severity or ('CR' if alert.level == 'critical' else 'MA'),
            'defect_type': '',
            'characteristic': alert.characteristic,
            'phenomenon': alert.detail,
            'inspection_id': alert.inspection_id or '',
        },
        actor=user.username,
        actor_role=user.role,
    )
    alert.status = 'acknowledged'
    alert.ack_by = user.username
    alert.ack_note = f'已转为不合格品单 {ncr.code}'
    db.commit()
    return _to_out(ncr)
