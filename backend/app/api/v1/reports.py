"""质量报告接口：生成、查询、删除与导出。"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.logging import get_logger
from app.db.models import QualityReport, User
from app.db.session import get_db
from app.schemas.report import ReportOut, ReportRequest

logger = get_logger(__name__)

router = APIRouter(prefix="/reports", tags=["质量报告"])

#: 报告类型与中文名映射，用于生成默认标题
REPORT_TYPE_NAMES = {
    "8d": "8D 报告",
    "spc": "SPC 分析报告",
    "inspection": "检验汇总报告",
    "capa": "CAPA 报告",
    "monthly": "月度质量报告",
}


def _generate_code(db: Session) -> str:
    """生成形如 ``RPT-20240101-1A2B`` 的报告编号。

    :param db: 数据库会话
    :return: 唯一报告编号
    :raises HTTPException: 多次重试仍冲突时抛出 500
    """
    stamp = datetime.now().strftime("%Y%m%d")
    for _ in range(20):
        code = f"RPT-{stamp}-{uuid.uuid4().hex[:4].upper()}"
        exists = db.scalar(select(QualityReport.id).where(QualityReport.code == code))
        if exists is None:
            return code
    raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="报告编号生成失败")


def _report_dict(report: QualityReport) -> dict:
    """把报告实体转成可序列化的字典。

    :param report: 报告实体
    :return: 字典
    """
    return {
        "id": report.id,
        "code": report.code,
        "title": report.title,
        "report_type": report.report_type,
        "status": report.status,
        "inspection_id": report.inspection_id,
        "content": report.content or {},
        "markdown": report.markdown or "",
        "citations": report.citations or [],
        "created_at": report.created_at,
    }


def _call_export(func, report: QualityReport) -> object:
    """以兼容多种签名的方式调用导出函数。

    :param func: 导出函数（``report_to_markdown`` 或 ``report_to_docx``）
    :param report: 报告实体
    :return: 导出结果（文本或二进制）
    :raises HTTPException: 所有调用方式均失败时抛出 500
    """
    payload = _report_dict(report)
    attempts = (
        lambda: func(report),
        lambda: func(payload),
        lambda: func(payload, report.markdown or ""),
        lambda: func(report, report.markdown or ""),
    )
    last_error: Exception | None = None
    for attempt in attempts:
        try:
            return attempt()
        except Exception as exc:  # noqa: BLE001 - 兼容不同实现签名
            last_error = exc
            logger.warning("导出函数调用方式不匹配，尝试下一种: %s", exc)
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"报告导出失败: {last_error}",
    )


@router.post("", response_model=ReportOut, status_code=status.HTTP_201_CREATED, summary="生成质量报告")
def create_report(
    payload: ReportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ReportOut:
    """生成质量报告并落库保存。

    :param payload: 报告请求
    :param db: 数据库会话
    :param user: 当前登录用户
    :return: 报告详情
    """
    from app.services.quality.capa import generate_report

    data = payload.model_dump()
    result = generate_report(
        db,
        payload.report_type,
        data,
        list(payload.kb_ids or []) or None,
    )
    code = _generate_code(db)
    type_name = REPORT_TYPE_NAMES.get(payload.report_type, "质量报告")
    title = (payload.title or "").strip() or f"{type_name} {code}"
    record = QualityReport(
        code=code,
        title=title,
        report_type=payload.report_type,
        status="draft",
        inspection_id=payload.inspection_id,
        content=dict(result.get("content") or {}),
        markdown=str(result.get("markdown") or ""),
        citations=list(result.get("citations") or []),
        created_by=user.username,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    logger.info("质量报告生成完成 id=%s code=%s type=%s", record.id, record.code, record.report_type)
    return ReportOut.model_validate(record)


@router.get("", response_model=list[ReportOut], summary="质量报告列表")
def list_reports(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[ReportOut]:
    """分页列出质量报告。

    :param limit: 返回条数上限
    :param offset: 偏移量
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 报告列表
    """
    reports = db.scalars(
        select(QualityReport).order_by(QualityReport.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return [ReportOut.model_validate(r) for r in reports]


@router.get("/{report_id}", response_model=ReportOut, summary="质量报告详情")
def get_report(
    report_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> ReportOut:
    """返回单份质量报告。

    :param report_id: 报告主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 报告详情
    :raises HTTPException: 报告不存在时抛出 404
    """
    report = db.get(QualityReport, report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="质量报告不存在")
    return ReportOut.model_validate(report)


@router.delete("/{report_id}", summary="删除质量报告")
def delete_report(
    report_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    """删除质量报告。

    :param report_id: 报告主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 操作结果
    :raises HTTPException: 报告不存在时抛出 404
    """
    report = db.get(QualityReport, report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="质量报告不存在")
    db.delete(report)
    db.commit()
    return {"ok": True}


@router.get("/{report_id}/export", summary="导出质量报告")
def export_report(
    report_id: str,
    format: str = "md",
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Response:
    """导出质量报告为 Markdown 或 Word 文件。

    :param report_id: 报告主键
    :param format: ``md`` 或 ``docx``
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 文件流响应
    :raises HTTPException: 报告不存在或格式不支持时抛出错误
    """
    from app.services.quality import report_export

    report = db.get(QualityReport, report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="质量报告不存在")

    fmt = (format or "md").strip().lower()
    if fmt == "md":
        result = _call_export(report_export.report_to_markdown, report)
        text = result if isinstance(result, str) else str(result)
        data = text.encode("utf-8")
        return Response(
            content=data,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{report.code}.md"'},
        )
    if fmt == "docx":
        result = _call_export(report_export.report_to_docx, report)
        data = result if isinstance(result, (bytes, bytearray)) else str(result).encode("utf-8")
        return Response(
            content=bytes(data),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{report.code}.docx"'},
        )
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="仅支持 md 与 docx 两种导出格式",
    )
