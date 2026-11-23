'''不合格品处置闭环（MRB / NCR）。

分层：
- 状态机与规则判定是纯函数，可直接单元测试；
- 服务层负责落库、检索与大模型调用，不感知 HTTP。
'''
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import NCR, NCREvent

logger = get_logger(__name__)

#: 全部状态
NCR_STATUSES: tuple[str, ...] = (
    'draft',
    'submitted',
    'isolated',
    'reviewing',
    'decided',
    'verifying',
    'closed',
    'rejected',
)

#: 状态中文名（前端直接取用，避免两端各维护一份字典）
NCR_STATUS_LABELS: dict[str, str] = {
    'draft': '草稿',
    'submitted': '已提交',
    'isolated': '已隔离',
    'reviewing': '评审中',
    'decided': '已决策',
    'verifying': '验证中',
    'closed': '已关闭',
    'rejected': '已驳回',
}

#: 合法流转表：当前状态 -> {动作: 目标状态}
NCR_TRANSITIONS: dict[str, dict[str, str]] = {
    'draft': {'submit': 'submitted'},
    'submitted': {'isolate': 'isolated', 'start_review': 'reviewing', 'reject': 'rejected'},
    'isolated': {'start_review': 'reviewing', 'reject': 'rejected'},
    'reviewing': {'decide': 'decided', 'reject': 'rejected', 'send_back': 'submitted'},
    'decided': {'start_verification': 'verifying'},
    'verifying': {'close': 'closed', 'verify_failed': 'reviewing'},
    'closed': {},
    'rejected': {'revise': 'draft'},
}

#: 动作中文名
NCR_ACTION_LABELS: dict[str, str] = {
    'submit': '提交',
    'isolate': '隔离',
    'start_review': '开始评审',
    'decide': '做出处置决策',
    'start_verification': '开始验证',
    'close': '关闭',
    'reject': '驳回',
    'send_back': '退回补充信息',
    'verify_failed': '验证不通过',
    'revise': '重新编辑',
}

#: 需要质量主管权限的动作
NCR_PRIVILEGED_ACTIONS: frozenset[str] = frozenset({'decide', 'close', 'reject'})

#: 处置方式中文名
NCR_DISPOSITION_LABELS: dict[str, str] = {
    'rework': '返工',
    'repair': '返修',
    'concession': '让步接收',
    'scrap': '报废',
    'return': '退货',
}

#: 严重度中文名
NCR_SEVERITY_LABELS: dict[str, str] = {'CR': '致命', 'MA': '严重', 'MI': '轻微'}


class NCRStateError(ValueError):
    '''非法状态流转。接口层捕获后转 409。'''

    def __init__(self, current: str, action: str, allowed: list[str]) -> None:
        self.current = current
        self.action = action
        self.allowed = allowed
        allowed_text = '、'.join(NCR_ACTION_LABELS.get(item, item) for item in allowed) or '无（终态）'
        super().__init__(
            f'当前状态「{NCR_STATUS_LABELS.get(current, current)}」不允许执行「'
            f'{NCR_ACTION_LABELS.get(action, action)}」，允许的动作：{allowed_text}'
        )


def allowed_actions(status: str) -> list[str]:
    '''某状态下允许的动作列表。

    :param status: 当前状态
    :return: 动作名列表
    '''
    return list(NCR_TRANSITIONS.get(status, {}).keys())


def next_status(current: str, action: str) -> str:
    '''按流转表计算目标状态。

    :param current: 当前状态
    :param action: 动作名
    :return: 目标状态
    :raises NCRStateError: 动作不在合法流转表中
    '''
    mapping = NCR_TRANSITIONS.get(current, {})
    if action not in mapping:
        raise NCRStateError(current, action, list(mapping.keys()))
    return mapping[action]


def generate_ncr_code(db: Session, prefix: str = 'NCR') -> str:
    '''生成形如 NCR-20261122-A1B2 的单号。

    :param db: 数据库会话
    :param prefix: 单号前缀
    :return: 唯一单号
    '''
    stamp = datetime.now().strftime('%Y%m%d')
    for _ in range(20):
        code = f'{prefix}-{stamp}-{uuid.uuid4().hex[:4].upper()}'
        if db.scalar(select(NCR.id).where(NCR.code == code)) is None:
            return code
    raise RuntimeError('不合格品单号生成失败')


def create_ncr(db: Session, payload: dict, actor: str = '', actor_role: str = '') -> NCR:
    '''开立不合格品单，并写入首条流转事件。

    :param db: 数据库会话
    :param payload: 开立信息
    :param actor: 操作人
    :param actor_role: 操作人角色
    :return: 新建的不合格品单
    '''
    ncr = NCR(
        code=generate_ncr_code(db),
        title=str(payload.get('title') or ''),
        product=str(payload.get('product') or ''),
        product_no=str(payload.get('product_no') or ''),
        line=str(payload.get('line') or ''),
        batch_no=str(payload.get('batch_no') or ''),
        quantity=int(payload.get('quantity') or 0),
        ng_quantity=int(payload.get('ng_quantity') or 0),
        severity=str(payload.get('severity') or 'MI'),
        defect_type=str(payload.get('defect_type') or ''),
        phenomenon=str(payload.get('phenomenon') or ''),
        inspection_id=str(payload.get('inspection_id') or '') or None,
        created_by=actor,
    )
    db.add(ncr)
    db.flush()
    db.add(
        NCREvent(
            ncr_id=ncr.id,
            from_status='',
            to_status=ncr.status,
            action='create',
            actor=actor,
            actor_role=actor_role,
            note=str(payload.get('note') or '开立不合格品单'),
            extra={},
        )
    )
    db.commit()
    db.refresh(ncr)
    logger.info('已开立不合格品单 code=%s actor=%s', ncr.code, actor)
    return ncr


def transition_ncr(
    db: Session,
    ncr_id: str,
    action: str,
    note: str = '',
    actor: str = '',
    actor_role: str = '',
    extra: dict | None = None,
) -> NCR:
    '''执行状态流转。

    :param db: 数据库会话
    :param ncr_id: 不合格品单 ID
    :param action: 动作名
    :param note: 备注
    :param actor: 操作人
    :param actor_role: 操作人角色
    :param extra: 动作附带的结构化数据
    :return: 更新后的不合格品单
    :raises LookupError: 单据不存在
    :raises NCRStateError: 非法流转
    '''
    ncr = db.get(NCR, ncr_id)
    if ncr is None:
        raise LookupError('不合格品单不存在')

    target = next_status(ncr.status, action)
    payload = dict(extra or {})

    if action == 'isolate':
        quantity = payload.get('isolation_quantity')
        ncr.isolation_quantity = int(quantity if quantity is not None else (ncr.ng_quantity or 0))
    elif action == 'decide':
        ncr.disposition = str(payload.get('disposition') or '')
        ncr.disposition_note = note
        ncr.reviewer = actor
        ncr.reviewer_role = actor_role
        ncr.root_cause = str(payload.get('root_cause') or ncr.root_cause or '')
    elif action == 'close':
        ncr.closed_at = datetime.now(timezone.utc)
    elif action == 'start_verification':
        ncr.root_cause = str(payload.get('root_cause') or ncr.root_cause or '')

    from_status = ncr.status
    ncr.status = target
    ncr.updated_at = datetime.now(timezone.utc)
    db.add(
        NCREvent(
            ncr_id=ncr.id,
            from_status=from_status,
            to_status=target,
            action=action,
            actor=actor,
            actor_role=actor_role,
            note=note,
            extra=payload,
        )
    )
    db.commit()
    db.refresh(ncr)
    logger.info('不合格品单流转 code=%s %s->%s action=%s', ncr.code, from_status, target, action)
    return ncr


def ncr_to_dict(ncr: NCR, events: list[NCREvent] | None = None) -> dict:
    '''把不合格品单转为接口输出结构。

    :param ncr: 不合格品单
    :param events: 流转事件（可选）
    :return: 输出字典
    '''
    data = {
        'id': ncr.id,
        'code': ncr.code,
        'title': ncr.title,
        'product': ncr.product,
        'product_no': ncr.product_no,
        'line': ncr.line,
        'batch_no': ncr.batch_no,
        'quantity': ncr.quantity,
        'ng_quantity': ncr.ng_quantity,
        'isolation_quantity': ncr.isolation_quantity,
        'severity': ncr.severity,
        'severity_label': NCR_SEVERITY_LABELS.get(ncr.severity, ncr.severity),
        'defect_type': ncr.defect_type,
        'characteristic': ncr.characteristic,
        'phenomenon': ncr.phenomenon,
        'inspection_id': ncr.inspection_id,
        'status': ncr.status,
        'status_label': NCR_STATUS_LABELS.get(ncr.status, ncr.status),
        'allowed_actions': allowed_actions(ncr.status),
        'disposition': ncr.disposition,
        'disposition_label': NCR_DISPOSITION_LABELS.get(ncr.disposition, ncr.disposition),
        'disposition_note': ncr.disposition_note,
        'root_cause': ncr.root_cause,
        'reviewer': ncr.reviewer,
        'report_id': ncr.report_id,
        'ai_assessment': ncr.ai_assessment or {},
        'impact': ncr.impact or {},
        'citations': ncr.citations or [],
        'created_by': ncr.created_by,
        'created_at': ncr.created_at,
        'closed_at': ncr.closed_at,
    }
    if events is not None:
        data['events'] = [
            {
                'id': item.id,
                'action': item.action,
                'action_label': NCR_ACTION_LABELS.get(item.action, item.action),
                'from_status': item.from_status,
                'to_status': item.to_status,
                'from_status_label': NCR_STATUS_LABELS.get(item.from_status, item.from_status),
                'to_status_label': NCR_STATUS_LABELS.get(item.to_status, item.to_status),
                'actor': item.actor,
                'actor_role': item.actor_role,
                'note': item.note,
                'created_at': item.created_at,
            }
            for item in events
        ]
    return data


#: 严重度 -> 建议处置方式（无大模型时的规则兜底）
DISPOSITION_BY_SEVERITY: dict[str, str] = {'CR': 'scrap', 'MA': 'repair', 'MI': 'rework'}


def fallback_assessment(ncr: NCR) -> dict:
    '''大模型不可用时的规则兜底建议。

    :param ncr: 不合格品单
    :return: 评估结果字典
    '''
    severity = ncr.severity if ncr.severity in {'CR', 'MA', 'MI'} else 'MI'
    disposition = DISPOSITION_BY_SEVERITY.get(severity, 'repair')
    isolation = ncr.ng_quantity or ncr.quantity or 0
    return {
        'severity': severity,
        'severity_reason': '按缺陷等级与超差比例给出的保守判定（未调用大模型）',
        'impact_scope': f'涉及批次 {ncr.batch_no or "-"}，不合格数量 {ncr.ng_quantity} 件',
        'containment': [
            f'隔离该批次在制品与成品 {isolation} 件并挂不合格标识',
            '复核同批次已流出产品，必要时扩大抽检',
        ],
        'disposition': disposition,
        'disposition_reason': '按严重度映射的默认处置方案（未调用大模型）',
        'need_8d': severity == 'CR',
        'actions': ['按不合格品流程完成评审与处置决策'],
    }


def assess_ncr(db: Session, ncr_id: str, kb_ids: list[str] | None = None) -> dict:
    '''AI 处置评估：检索处置条款并由大模型给出评估结论。

    :param db: 数据库会话
    :param ncr_id: 不合格品单 ID
    :param kb_ids: 限定检索的知识库范围
    :return: 评估结果字典
    :raises LookupError: 单据不存在
    '''
    ncr = db.get(NCR, ncr_id)
    if ncr is None:
        raise LookupError('不合格品单不存在')

    payload = {
        'code': ncr.code,
        'title': ncr.title,
        'product': ncr.product,
        'line': ncr.line,
        'batch_no': ncr.batch_no,
        'quantity': ncr.quantity,
        'ng_quantity': ncr.ng_quantity,
        'defect_type': ncr.defect_type,
        'phenomenon': ncr.phenomenon,
        'severity': ncr.severity,
    }
    query = ' '.join(
        filter(
            None,
            [
                ncr.defect_type,
                ncr.phenomenon,
                '缺陷 严重度 分级 CR MA MI 让步接收 返工 返修 报废 隔离 处置 审批 追溯',
            ],
        )
    )

    contexts: list[dict] = []
    try:
        from app.services.quality.capa import build_contexts
        from app.services.rag.retriever import retrieve

        contexts = build_contexts(retrieve(db, query, kb_ids, top_k=None, use_rerank=True))
    except Exception as exc:  # noqa: BLE001 - 检索失败降级为空上下文
        logger.warning('不合格品评估检索失败（降级为空上下文）：%s', exc)

    raw: dict = {}
    try:
        from app.services.rag.llm import get_llm_client
        from app.services.rag.prompts import ncr_assessment_messages

        raw = get_llm_client().chat_json(ncr_assessment_messages(payload, contexts))
    except Exception as exc:  # noqa: BLE001 - 大模型失败走规则兜底
        logger.warning('不合格品评估大模型调用失败（使用规则兜底）：%s', exc)
        raw = {}

    result = dict(fallback_assessment(ncr))
    if raw:
        result.update(
            {
                'severity': str(raw.get('severity') or result['severity']),
                'severity_reason': str(raw.get('severity_reason') or ''),
                'impact_scope': str(raw.get('impact_scope') or ''),
                'containment': [str(item) for item in (raw.get('containment') or [])],
                'disposition': str(raw.get('disposition') or result['disposition']),
                'disposition_reason': str(raw.get('disposition_reason') or ''),
                'need_8d': bool(raw.get('need_8d')),
                'actions': [str(item) for item in (raw.get('actions') or [])],
                'degraded': False,
            }
        )
    else:
        result['degraded'] = True

    try:
        from app.services.quality.capa import citations_from_contexts

        result['citations'] = citations_from_contexts(contexts)
    except Exception:  # noqa: BLE001
        result['citations'] = []
    return result


def load_events(db: Session, ncr_id: str) -> list[NCREvent]:
    '''读取不合格品单的流转事件。

    :param db: 数据库会话
    :param ncr_id: 不合格品单 ID
    :return: 事件列表
    '''
    return list(
        db.scalars(
            select(NCREvent).where(NCREvent.ncr_id == ncr_id).order_by(NCREvent.created_at)
        ).all()
    )


def compute_ncr_impact(db: Session, ncr: NCR, config: dict | None = None) -> dict:
    '''计算不合格品的影响范围（读取数据库后交给纯函数计算）。

    :param db: 数据库会话
    :param ncr: 不合格品单
    :param config: 阈值配置
    :return: 影响范围字典
    '''
    from app.db.models import Inspection
    from app.services.quality.impact import analyze_impact, inspection_snapshot

    inspections = db.scalars(select(Inspection).order_by(Inspection.created_at)).all()
    snapshots = [inspection_snapshot(item) for item in inspections]
    return analyze_impact(
        {
            'code': ncr.code,
            'line': ncr.line,
            'batch_no': ncr.batch_no,
            'characteristic': ncr.characteristic,
            'ng_quantity': ncr.ng_quantity,
            'quantity': ncr.quantity,
        },
        snapshots,
        config,
    )
