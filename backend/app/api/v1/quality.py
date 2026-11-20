"""质量分析接口：缺陷根因分析与纠正预防措施。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.logging import get_logger
from app.db.models import DefectAnalysis, User
from app.db.session import get_db
from app.schemas.report import DefectAnalysisOut, DefectAnalysisRequest

logger = get_logger(__name__)

router = APIRouter(prefix="/quality", tags=["质量分析"])


@router.post(
    "/defect-analysis",
    response_model=DefectAnalysisOut,
    status_code=status.HTTP_201_CREATED,
    summary="缺陷根因分析",
)
def create_defect_analysis(
    payload: DefectAnalysisRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DefectAnalysisOut:
    """生成 5Why、鱼骨图、根因与 CAPA，并落库保存。

    :param payload: 缺陷分析请求
    :param db: 数据库会话
    :param user: 当前登录用户
    :return: 缺陷分析结果
    """
    from app.services.quality.capa import analyze_defect

    data = payload.model_dump()
    result = analyze_defect(db, data)
    record = DefectAnalysis(
        inspection_id=payload.inspection_id,
        defect_type=str(result.get("defect_type") or payload.defect_type or ""),
        phenomenon=str(result.get("phenomenon") or payload.phenomenon or ""),
        five_why=list(result.get("five_why") or []),
        fishbone=dict(result.get("fishbone") or {}),
        root_cause=str(result.get("root_cause") or ""),
        capa=list(result.get("capa") or []),
        citations=list(result.get("citations") or []),
        created_by=user.username,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    logger.info("缺陷分析完成 id=%s defect_type=%s", record.id, record.defect_type)
    return DefectAnalysisOut.model_validate(record)


@router.get(
    "/defect-analyses",
    response_model=list[DefectAnalysisOut],
    summary="缺陷分析列表",
)
def list_defect_analyses(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[DefectAnalysisOut]:
    """分页列出缺陷分析记录。

    :param limit: 返回条数上限
    :param offset: 偏移量
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 缺陷分析列表
    """
    records = db.scalars(
        select(DefectAnalysis).order_by(DefectAnalysis.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return [DefectAnalysisOut.model_validate(r) for r in records]
