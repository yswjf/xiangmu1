"""仪表盘接口：知识库、检验质量与过程能力的总览数据。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.logging import get_logger
from app.db.models import (
    Chunk,
    Document,
    Inspection,
    InspectionItem,
    KnowledgeBase,
    QualityReport,
    User,
)
from app.db.session import get_db

logger = get_logger(__name__)

router = APIRouter(prefix="/dashboard", tags=["仪表盘"])

#: 不良类型 Top 的返回条数
DEFECT_TOP_LIMIT = 10
#: 合格率趋势最多返回的批次数
TREND_LIMIT = 30
#: CPK 概览最多返回的特性数
SPC_OVERVIEW_LIMIT = 20


def _defect_top(db: Session) -> list[dict]:
    """按缺陷类型聚合不良数量。

    :param db: 数据库会话
    :return: ``[{'type': ..., 'count': ...}]``
    """
    rows = db.execute(
        select(InspectionItem.defect_type, func.count(InspectionItem.id))
        .where(InspectionItem.defect_type != "")
        .group_by(InspectionItem.defect_type)
        .order_by(func.count(InspectionItem.id).desc())
        .limit(DEFECT_TOP_LIMIT)
    ).all()
    return [{"type": row[0], "count": int(row[1] or 0)} for row in rows]


def _trend(db: Session) -> list[dict]:
    """按检验批次聚合合格率趋势。

    :param db: 数据库会话
    :return: ``[{'code': ..., 'pass_rate': ...}]``
    """
    rows = db.execute(
        select(
            Inspection.code,
            func.count(InspectionItem.id),
            func.sum(case((InspectionItem.judgment == "ok", 1), else_=0)),
        )
        .join(InspectionItem, InspectionItem.inspection_id == Inspection.id)
        .group_by(Inspection.id, Inspection.code)
        .order_by(Inspection.created_at.asc())
    ).all()
    trend: list[dict] = []
    for code, total, ok in rows:
        total = int(total or 0)
        ok = int(ok or 0)
        trend.append(
            {
                "code": code,
                "total": total,
                "ok": ok,
                "pass_rate": round(ok / total, 4) if total else 0.0,
            }
        )
    return trend[-TREND_LIMIT:]


def _recent_reports(db: Session) -> list[dict]:
    """最近的若干份质量报告。

    :param db: 数据库会话
    :return: 报告摘要列表
    """
    reports = db.scalars(
        select(QualityReport).order_by(QualityReport.created_at.desc()).limit(5)
    ).all()
    return [
        {
            "id": r.id,
            "title": r.title,
            "report_type": r.report_type,
            "created_at": r.created_at,
        }
        for r in reports
    ]


def _spc_overview(db: Session) -> list[dict]:
    """各检验特性在最新批次中的过程能力概览。

    :param db: 数据库会话
    :return: ``[{'characteristic': ..., 'cpk': ..., 'mean': ...}]``
    """
    from app.services.quality.spc import compute_capability

    rows = db.execute(
        select(InspectionItem.characteristic, Inspection.id)
        .join(Inspection, InspectionItem.inspection_id == Inspection.id)
        .where(InspectionItem.characteristic != "")
        .order_by(Inspection.created_at.desc())
    ).all()
    latest: dict[str, str] = {}
    for characteristic, inspection_id in rows:
        if characteristic in latest:
            continue
        latest[characteristic] = inspection_id
        if len(latest) >= SPC_OVERVIEW_LIMIT:
            break

    overview: list[dict] = []
    for characteristic, inspection_id in latest.items():
        items = db.scalars(
            select(InspectionItem).where(
                InspectionItem.inspection_id == inspection_id,
                InspectionItem.characteristic == characteristic,
            )
        ).all()
        values = [i.measured for i in items if i.measured is not None]
        lsl = next((i.tol_lower for i in items if i.tol_lower is not None), None)
        usl = next((i.tol_upper for i in items if i.tol_upper is not None), None)
        try:
            capability = compute_capability(values, lsl, usl)
        except Exception as exc:  # noqa: BLE001 - 单个特性计算失败不影响整体
            logger.warning("CPK 计算失败 characteristic=%s: %s", characteristic, exc)
            continue
        overview.append(
            {
                "characteristic": characteristic,
                "cpk": capability.get("cpk"),
                "cp": capability.get("cp"),
                "mean": capability.get("mean"),
                "std": capability.get("std"),
                "ppm": capability.get("ppm"),
                "unit": items[0].unit if items else "",
                "n": capability.get("n", len(values)),
            }
        )
    return overview


@router.get("/overview", summary="仪表盘总览")
def dashboard_overview(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    """汇总知识库规模、检验质量、不良分布、趋势、报告与 CPK 概览。

    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 总览数据字典
    """
    kb_count = int(db.scalar(select(func.count()).select_from(KnowledgeBase)) or 0)
    doc_count = int(db.scalar(select(func.count()).select_from(Document)) or 0)
    chunk_count = int(db.scalar(select(func.count()).select_from(Chunk)) or 0)
    inspection_count = int(db.scalar(select(func.count()).select_from(Inspection)) or 0)
    item_total = int(db.scalar(select(func.count()).select_from(InspectionItem)) or 0)
    ok_count = int(
        db.scalar(
            select(func.count())
            .select_from(InspectionItem)
            .where(InspectionItem.judgment == "ok")
        )
        or 0
    )
    ng_count = int(
        db.scalar(
            select(func.count())
            .select_from(InspectionItem)
            .where(InspectionItem.judgment == "ng")
        )
        or 0
    )
    pass_rate = round(ok_count / item_total, 4) if item_total else 0.0
    return {
        "kb_count": kb_count,
        "doc_count": doc_count,
        "chunk_count": chunk_count,
        "inspection_count": inspection_count,
        "item_total": item_total,
        "ok_count": ok_count,
        "ng_count": ng_count,
        "pass_rate": pass_rate,
        "defect_top": _defect_top(db),
        "trend": _trend(db),
        "recent_reports": _recent_reports(db),
        "spc_overview": _spc_overview(db),
    }
