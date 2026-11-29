'''质量预警的落库与解读服务。

扫描阶段只跑统计规则，绝不调用大模型；AI 解读只在用户点击时触发，
以控制成本并保证扫描速度。
'''
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Inspection, QualityAlert
from app.services.quality.alert_config import load_thresholds
from app.services.quality.alerts import ALERT_LEVEL_LABELS, evaluate_alerts
from app.services.quality.impact import inspection_snapshot

logger = get_logger(__name__)


def generate_alert_code(prefix: str = 'ALM') -> str:
    '''生成形如 ALM-20261123-A1B2 的告警单号。'''
    stamp = datetime.now().strftime('%Y%m%d')
    return f'{prefix}-{stamp}-{uuid.uuid4().hex[:4].upper()}'


def scan_alerts(
    db: Session,
    lookback_days: int = 30,
    inspection_ids: list[str] | None = None,
    config: dict | None = None,
) -> dict:
    '''扫描检验批次生成告警并落库（按指纹去重）。

    :param db: 数据库会话
    :param lookback_days: 回溯天数
    :param inspection_ids: 指定批次，为空表示按时间回溯
    :param config: 规则阈值配置
    :return: 含 scanned、created、skipped 与 alerts 的字典
    '''
    query = select(Inspection).order_by(Inspection.created_at)
    if inspection_ids:
        query = query.where(Inspection.id.in_(list(inspection_ids)))
    else:
        since = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        query = query.where(Inspection.created_at >= since)
    inspections = db.scalars(query).all()
    snapshots = [inspection_snapshot(item) for item in inspections]

    if config is None:
        config = load_thresholds(db)
    candidates = evaluate_alerts(snapshots, config)
    existing = {
        item.fingerprint for item in db.scalars(select(QualityAlert)).all()
    }

    created: list[QualityAlert] = []
    skipped = 0
    for candidate in candidates:
        if candidate['fingerprint'] in existing:
            skipped += 1
            continue
        existing.add(candidate['fingerprint'])
        alert = QualityAlert(
            code=generate_alert_code(),
            fingerprint=candidate['fingerprint'],
            rule=candidate['rule'],
            level=candidate['level'],
            title=candidate['title'],
            detail=candidate['detail'],
            suggestion=candidate.get('suggested_action', ''),
            inspection_id=candidate.get('inspection_id') or None,
            inspection_code=candidate.get('inspection_code', ''),
            line=candidate.get('line', ''),
            batch_no=candidate.get('batch_no', ''),
            characteristic=candidate.get('characteristic', ''),
            metrics=candidate.get('metrics', {}),
            status='open',
        )
        db.add(alert)
        created.append(alert)
    db.commit()
    for alert in created:
        db.refresh(alert)
    logger.info('预警扫描完成：扫描 %s 批，新增 %s 条，跳过 %s 条', len(snapshots), len(created), skipped)
    return {
        'scanned': len(snapshots),
        'created': len(created),
        'skipped': skipped,
        'alerts': [alert_to_dict(alert) for alert in created],
    }


def alert_to_dict(alert: QualityAlert) -> dict:
    '''把告警转成接口输出结构。'''
    return {
        'id': alert.id,
        'code': alert.code,
        'fingerprint': alert.fingerprint,
        'rule': alert.rule,
        'level': alert.level,
        'level_label': ALERT_LEVEL_LABELS.get(alert.level, alert.level),
        'title': alert.title,
        'detail': alert.detail,
        'suggestion': alert.suggestion,
        'inspection_id': alert.inspection_id,
        'inspection_code': alert.inspection_code,
        'line': alert.line,
        'batch_no': alert.batch_no,
        'characteristic': alert.characteristic,
        'metrics': alert.metrics or {},
        'interpretation': alert.interpretation,
        'actions': alert.actions or [],
        'citations': alert.citations or [],
        'degraded': alert.degraded,
        'status': alert.status,
        'ack_by': alert.ack_by,
        'ack_note': alert.ack_note,
        'closed_by': alert.closed_by,
        'created_at': alert.created_at,
        'closed_at': alert.closed_at,
    }


def interpret_alert(db: Session, alert_id: str, kb_ids: list[str] | None = None) -> QualityAlert:
    '''为告警生成 AI 解读（检索依据 + 大模型解释），失败时降级为规则建议。

    :param db: 数据库会话
    :param alert_id: 告警 ID
    :param kb_ids: 限定检索的知识库范围
    :return: 更新后的告警
    :raises LookupError: 告警不存在
    '''
    from app.services.quality.capa import build_contexts, citations_from_contexts
    from app.services.rag.llm import get_llm_client
    from app.services.rag.prompts import alert_interpret_messages
    from app.services.rag.retriever import retrieve

    alert = db.get(QualityAlert, alert_id)
    if alert is None:
        raise LookupError('告警不存在')

    payload = {
        'code': alert.code,
        'rule': alert.rule,
        'level': alert.level,
        'title': alert.title,
        'detail': alert.detail,
        'inspection_code': alert.inspection_code,
        'line': alert.line,
        'batch_no': alert.batch_no,
        'characteristic': alert.characteristic,
        'metrics': alert.metrics or {},
    }

    contexts: list[dict] = []
    try:
        query = ' '.join(
            filter(None, [alert.title, alert.detail, alert.characteristic, '质量 预警 处置 措施 过程能力 控制图'])
        )
        contexts = build_contexts(retrieve(db, query, kb_ids, top_k=None, use_rerank=True))
    except Exception as exc:  # noqa: BLE001 - 检索失败降级为空上下文
        logger.warning('告警解读检索失败（降级为空上下文）：%s', exc)

    raw: dict = {}
    try:
        raw = get_llm_client().chat_json(alert_interpret_messages(payload, contexts))
    except Exception as exc:  # noqa: BLE001 - 大模型失败走规则建议
        logger.warning('告警解读大模型调用失败（使用规则建议）：%s', exc)
        raw = {}

    if raw:
        alert.interpretation = str(raw.get('interpretation') or '')
        alert.actions = raw.get('actions') or []
        alert.degraded = False
    else:
        alert.interpretation = alert.suggestion or '（模型不可用，返回规则建议）'
        alert.actions = [{'action': alert.suggestion, 'priority': 'medium'}] if alert.suggestion else []
        alert.degraded = True
    alert.citations = citations_from_contexts(contexts)
    db.commit()
    db.refresh(alert)
    return alert
