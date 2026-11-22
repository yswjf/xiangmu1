'''不合格品处置闭环接口（MRB / NCR）。'''
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_admin_user, get_current_user
from app.db.models import NCR, QualityReport, User
from app.db.session import get_db
from app.schemas.ncr import NCRAssessIn, NCRCreate, NCROut, NCRTransitionIn

router = APIRouter(prefix='/ncrs', tags=['不合格品'])

#: 需要质量主管权限的动作
PRIVILEGED_ACTIONS = {'decide', 'close', 'reject'}


def _get_ncr(db: Session, ncr_id: str) -> NCR:
    '''取出不合格品单，不存在则报 404。'''
    ncr = db.get(NCR, ncr_id)
    if ncr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='不合格品单不存在')
    return ncr


@router.get('', summary='不合格品单列表')
def list_ncrs(
    status_filter: str = '',
    severity: str = '',
    line: str = '',
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    '''按状态、严重度与产线过滤不合格品单。'''
    query = select(NCR).order_by(NCR.created_at.desc())
    if status_filter:
        query = query.where(NCR.status == status_filter)
    if severity:
        query = query.where(NCR.severity == severity)
    if line:
        query = query.where(NCR.line == line)
    rows = db.scalars(query.offset(offset).limit(limit)).all()
    return [_to_out(item) for item in rows]


@router.post('', response_model=NCROut, status_code=status.HTTP_201_CREATED, summary='开立不合格品单')
def create_ncr(
    payload: NCRCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> NCROut:
    '''开立一张不合格品单，默认处于草稿状态。'''
    from app.services.quality.ncr import create_ncr as service_create

    ncr = service_create(db, payload.model_dump(), actor=user.username, actor_role=user.role)
    return NCROut(**_to_out(ncr))


@router.get('/{ncr_id}', response_model=NCROut, summary='不合格品单详情')
def get_ncr(
    ncr_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> NCROut:
    '''返回不合格品单详情，含流转事件与可执行动作。'''
    from app.services.quality.ncr import load_events

    ncr = _get_ncr(db, ncr_id)
    return NCROut(**_to_out(ncr, load_events(db, ncr_id)))


@router.post('/{ncr_id}/transitions', response_model=NCROut, summary='执行状态流转')
def transition(
    ncr_id: str,
    payload: NCRTransitionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> NCROut:
    '''按状态机执行流转，非法流转返回 409。'''
    from app.services.quality.ncr import NCRStateError
    from app.services.quality.ncr import transition_ncr

    if payload.action in PRIVILEGED_ACTIONS and user.role not in {'admin', 'quality_manager'}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='该动作需要质量主管权限',
        )
    try:
        ncr = transition_ncr(
            db,
            ncr_id,
            payload.action,
            note=payload.note,
            actor=user.username,
            actor_role=user.role,
            extra=payload.extra,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except NCRStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return NCROut(**_to_out(ncr))


@router.post('/{ncr_id}/assessment', summary='AI 处置评估')
def assess(
    ncr_id: str,
    payload: NCRAssessIn,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''检索处置条款并给出严重度、遏制措施与处置方案建议。'''
    from app.services.quality.ncr import assess_ncr

    try:
        result = assess_ncr(db, ncr_id, payload.kb_ids or None)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return result


@router.get('/{ncr_id}/impact', summary='影响范围分析')
def impact(
    ncr_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''基于检验数据计算同批次、同产线与同特性的影响范围与隔离建议。'''
    from app.services.quality.ncr import compute_ncr_impact

    ncr = _get_ncr(db, ncr_id)
    return compute_ncr_impact(db, ncr)


@router.post('/{ncr_id}/report', summary='生成关联质量报告')
def create_report(
    ncr_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    '''为该不合格品单生成 8D 报告并回写关联关系。'''
    from app.services.quality.capa import generate_report

    ncr = _get_ncr(db, ncr_id)
    payload = {
        'title': ncr.title or f'{ncr.code} 不合格品 8D 报告',
        'inspection_id': ncr.inspection_id or '',
        'defect_type': ncr.defect_type,
        'phenomenon': ncr.phenomenon,
        'extra': {
            'inspection_id': ncr.inspection_id or '',
            'defect_type': ncr.defect_type,
            'phenomenon': ncr.phenomenon,
            'ncr_code': ncr.code,
        },
    }
    try:
        result = generate_report(db, '8d', payload, None)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    from datetime import datetime, timezone

    report = QualityReport(
        code=f'RPT-{datetime.now().strftime("%Y%m%d")}-{ncr.code[-4:]}',
        title=payload['title'],
        report_type='8d',
        status='draft',
        inspection_id=ncr.inspection_id,
        content=result.get('content') or {},
        markdown=result.get('markdown') or '',
        citations=result.get('citations') or [],
        created_by=user.username,
    )
    db.add(report)
    db.flush()
    ncr.report_id = report.id
    db.commit()
    return {
        'report_id': report.id,
        'code': report.code,
        'markdown': report.markdown,
        'citations': report.citations,
        'degraded': result.get('degraded', False),
    }


@router.delete('/{ncr_id}', summary='删除不合格品单')
def delete_ncr(
    ncr_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    '''仅草稿状态允许删除。'''
    ncr = _get_ncr(db, ncr_id)
    if ncr.status != 'draft':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='仅草稿状态的不合格品单可删除')
    db.delete(ncr)
    db.commit()
    return {'ok': True}


def _to_out(ncr: NCR, events: list | None = None) -> dict:
    '''把不合格品单转成接口输出结构。'''
    from app.services.quality.ncr import ncr_to_dict

    return ncr_to_dict(ncr, events)
