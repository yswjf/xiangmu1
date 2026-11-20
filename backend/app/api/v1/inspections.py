"""检验批次接口：录入、CSV 导入、汇总统计与 SPC 分析。"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import Inspection, InspectionItem, User
from app.db.session import get_db
from app.schemas.inspection import (
    InspectionCreate,
    InspectionOut,
    InspectionSummary,
    SPCCharacteristic,
    SPCResult,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/inspections", tags=["检验"])

#: CSV 导入支持的表头顺序
CSV_COLUMNS = [
    "code",
    "product",
    "product_no",
    "line",
    "batch_no",
    "quantity",
    "operator",
    "characteristic",
    "nominal",
    "tol_lower",
    "tol_upper",
    "measured",
    "unit",
    "defect_type",
    "defect_level",
    "note",
]


def _generate_code(db: Session, prefix: str) -> str:
    """生成形如 ``INS-20240101-1A2B`` 的业务单号。

    :param db: 数据库会话
    :param prefix: 单号前缀
    :return: 唯一单号
    :raises HTTPException: 多次重试仍冲突时抛出 500
    """
    stamp = datetime.now().strftime("%Y%m%d")
    for _ in range(20):
        code = f"{prefix}-{stamp}-{uuid.uuid4().hex[:4].upper()}"
        exists = db.scalar(select(Inspection.id).where(Inspection.code == code))
        if exists is None:
            return code
    raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="业务单号生成失败")


def _to_float(value: str | None) -> float | None:
    """把 CSV 文本转成浮点数，空值返回 None。

    :param value: 原始文本
    :return: 浮点数或 None
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        logger.warning("无法解析为数值: %s", text)
        return None


def _judge(measured: float | None, nominal: float | None, lower: float | None, upper: float | None) -> str:
    """判定单个检验项的合格性。

    :param measured: 实测值
    :param nominal: 公称值
    :param lower: 公差下限
    :param upper: 公差上限
    :return: ``ok`` / ``ng`` / ``pending``
    """
    from app.services.quality.spc import judge_item

    return judge_item(measured, nominal, lower, upper)


def _build_item(
    ordinal: int,
    characteristic: str,
    nominal: float | None,
    tol_lower: float | None,
    tol_upper: float | None,
    measured: float | None,
    unit: str,
    defect_type: str,
    defect_level: str,
    note: str,
) -> InspectionItem:
    """构造并完成判定的检验项。

    :param ordinal: 序号
    :param characteristic: 检验特性
    :param nominal: 公称值
    :param tol_lower: 公差下限
    :param tol_upper: 公差上限
    :param measured: 实测值
    :param unit: 单位
    :param defect_type: 缺陷类型
    :param defect_level: 缺陷等级
    :param note: 备注
    :return: 检验项实体
    """
    lower, upper = tol_lower, tol_upper
    if lower is None and upper is None and nominal is not None:
        # 未给出公差时按契约把公称值视为上下限
        lower, upper = nominal, nominal
        logger.warning("检验特性 %s 未提供公差，按公称值 %s 作为上下限判定", characteristic, nominal)
    judgment = _judge(measured, nominal, lower, upper)
    return InspectionItem(
        ordinal=ordinal,
        characteristic=characteristic,
        nominal=nominal,
        tol_lower=lower,
        tol_upper=upper,
        measured=measured,
        unit=unit or "mm",
        judgment=judgment,
        defect_type=defect_type,
        defect_level=defect_level,
        note=note,
    )


@router.post("", response_model=InspectionOut, status_code=status.HTTP_201_CREATED, summary="创建检验批次")
def create_inspection(
    payload: InspectionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> InspectionOut:
    """创建检验批次并逐项完成合格判定。

    :param payload: 检验批次内容
    :param db: 数据库会话
    :param user: 当前登录用户
    :return: 检验批次详情
    :raises HTTPException: 单号重复时抛出 409
    """
    code = (payload.code or "").strip() or _generate_code(db, "INS")
    if db.scalar(select(Inspection.id).where(Inspection.code == code)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="检验单号已存在")
    inspection = Inspection(
        code=code,
        product=payload.product,
        product_no=payload.product_no,
        line=payload.line,
        batch_no=payload.batch_no,
        quantity=payload.quantity,
        operator=payload.operator,
        note=payload.note,
        source="manual",
        created_by=user.username,
    )
    for index, item in enumerate(payload.items):
        inspection.items.append(
            _build_item(
                index,
                item.characteristic,
                item.nominal,
                item.tol_lower,
                item.tol_upper,
                item.measured,
                item.unit,
                item.defect_type,
                item.defect_level,
                item.note,
            )
        )
    db.add(inspection)
    db.commit()
    db.refresh(inspection)
    return InspectionOut.model_validate(inspection)


@router.post("/import", summary="导入 CSV 检验数据")
async def import_inspections(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """导入 CSV 检验数据，同一 code 的多行合并为一个检验批次。

    :param file: CSV 文件
    :param db: 数据库会话
    :param user: 当前登录用户
    :return: 导入结果统计
    :raises HTTPException: 文件格式不合法时抛出 400
    """
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="CSV 文件必须为 UTF-8 编码"
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in ("code", "characteristic", "measured") if c not in headers]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"CSV 缺少必要列: {'、'.join(missing)}",
        )

    groups: dict[str, dict] = {}
    for row in reader:
        code = (row.get("code") or "").strip()
        if not code:
            logger.warning("CSV 第 %s 行缺少 code，已跳过", reader.line_num)
            continue
        group = groups.setdefault(code, {"meta": row, "rows": []})
        group["rows"].append(row)

    if not groups:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV 中没有可导入的数据")

    item_count = 0
    for code, group in groups.items():
        meta = group["meta"]
        inspection = db.scalar(select(Inspection).where(Inspection.code == code))
        if inspection is None:
            inspection = Inspection(
                code=code,
                product=(meta.get("product") or "").strip(),
                product_no=(meta.get("product_no") or "").strip(),
                line=(meta.get("line") or "").strip(),
                batch_no=(meta.get("batch_no") or "").strip(),
                quantity=int(_to_float(meta.get("quantity")) or 0),
                operator=(meta.get("operator") or "").strip(),
                note="",
                source="csv",
                created_by=user.username,
            )
            db.add(inspection)
            db.flush()
        base = len(inspection.items)
        for offset, row in enumerate(group["rows"]):
            inspection.items.append(
                _build_item(
                    base + offset,
                    (row.get("characteristic") or "").strip(),
                    _to_float(row.get("nominal")),
                    _to_float(row.get("tol_lower")),
                    _to_float(row.get("tol_upper")),
                    _to_float(row.get("measured")),
                    (row.get("unit") or "mm").strip(),
                    (row.get("defect_type") or "").strip(),
                    (row.get("defect_level") or "").strip(),
                    (row.get("note") or "").strip(),
                )
            )
            item_count += 1
    db.commit()
    logger.info("CSV 检验数据导入完成 batches=%s items=%s", len(groups), item_count)
    return {"ok": True, "count": item_count, "batches": len(groups)}


@router.get("", response_model=list[InspectionOut], summary="检验批次列表")
def list_inspections(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[InspectionOut]:
    """分页列出检验批次。

    :param limit: 返回条数上限
    :param offset: 偏移量
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 检验批次列表
    """
    inspections = db.scalars(
        select(Inspection).order_by(Inspection.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return [InspectionOut.model_validate(i) for i in inspections]


@router.get("/{inspection_id}", response_model=InspectionOut, summary="检验批次详情")
def get_inspection(
    inspection_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> InspectionOut:
    """返回单个检验批次及其检验项。

    :param inspection_id: 检验批次主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 检验批次详情
    :raises HTTPException: 批次不存在时抛出 404
    """
    inspection = db.get(Inspection, inspection_id)
    if inspection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="检验批次不存在")
    return InspectionOut.model_validate(inspection)


@router.delete("/{inspection_id}", summary="删除检验批次")
def delete_inspection(
    inspection_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    """删除检验批次及其检验项。

    :param inspection_id: 检验批次主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 操作结果
    :raises HTTPException: 批次不存在时抛出 404
    """
    inspection = db.get(Inspection, inspection_id)
    if inspection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="检验批次不存在")
    db.delete(inspection)
    db.commit()
    return {"ok": True}


@router.get("/{inspection_id}/summary", response_model=InspectionSummary, summary="检验批次汇总")
def inspection_summary(
    inspection_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> InspectionSummary:
    """统计检验批次的总数、合格数、不合格数与合格率。

    :param inspection_id: 检验批次主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 汇总结果
    :raises HTTPException: 批次不存在时抛出 404
    """
    inspection = db.get(Inspection, inspection_id)
    if inspection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="检验批次不存在")
    total = len(inspection.items)
    ok = sum(1 for i in inspection.items if i.judgment == "ok")
    ng = sum(1 for i in inspection.items if i.judgment == "ng")
    pass_rate = round(ok / total, 4) if total else 0.0
    return InspectionSummary(total=total, ok=ok, ng=ng, pass_rate=pass_rate)


def _template_narrative(analysis: dict) -> str:
    """大模型不可用时的 SPC 模板解读文案。

    :param analysis: :func:`analyze_inspection` 的输出
    :return: 文案
    """
    summary = analysis.get("summary", {}) or {}
    lines = [
        "本次检验共 {total} 项，合格 {ok} 项，不合格 {ng} 项，合格率 {rate}%。".format(
            total=summary.get("total", 0),
            ok=summary.get("ok", 0),
            ng=summary.get("ng", 0),
            rate=round(float(summary.get("pass_rate", 0) or 0) * 100, 2),
        )
    ]
    for item in analysis.get("characteristics", []) or []:
        violations = len(item.get("violations") or [])
        lines.append(
            "- {name}：均值 {mean}，标准差 {std}，Cp {cp}，Cpk {cpk}，超差 {oos} 项，"
            "控制图违规 {viol} 处。".format(
                name=item.get("characteristic", ""),
                mean=item.get("mean"),
                std=item.get("std"),
                cp=item.get("cp"),
                cpk=item.get("cpk"),
                oos=item.get("out_of_spec", 0),
                viol=violations,
            )
        )
    return "\n".join(lines)


@router.get("/{inspection_id}/spc", response_model=SPCResult, summary="检验批次 SPC 分析")
def inspection_spc(
    inspection_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> SPCResult:
    """计算检验批次的 SPC 指标，并由大模型生成解读文案。

    :param inspection_id: 检验批次主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: SPC 分析结果
    :raises HTTPException: 批次不存在时抛出 404
    """
    from app.services.quality.spc import analyze_inspection

    inspection = db.get(Inspection, inspection_id)
    if inspection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="检验批次不存在")

    analysis = analyze_inspection(db, inspection)
    warnings: list[str] = []
    characteristics: list[SPCCharacteristic] = []
    for raw in analysis.get("characteristics", []) or []:
        data = {k: v for k, v in raw.items() if k in SPCCharacteristic.model_fields}
        characteristics.append(SPCCharacteristic(**data))
        points = data.get("points") or []
        if len(points) < 2:
            warnings.append(f"检验特性 {data.get('characteristic', '')} 样本量不足（n={len(points)}），无法评估过程能力")
        if data.get("lsl") is None and data.get("usl") is None:
            warnings.append(f"检验特性 {data.get('characteristic', '')} 缺少规格上下限，无法计算 Cp/Cpk")

    contexts: list[dict] = []
    citations: list[dict] = []
    try:
        from app.services.rag.retriever import retrieve

        chunks = retrieve(
            db,
            "SPC 过程能力 CPK 控制图 判定标准 质量要求",
            kb_ids=None,
            top_k=settings.context_top_k,
            use_rerank=False,
        )
        for index, chunk in enumerate(chunks, start=1):
            content = getattr(chunk, "content", "") or ""
            contexts.append(
                {
                    "index": index,
                    "doc_title": getattr(chunk, "doc_title", ""),
                    "doc_no": getattr(chunk, "doc_no", ""),
                    "section": getattr(chunk, "section", ""),
                    "page": getattr(chunk, "page", 0),
                    "content": content,
                }
            )
            citations.append(
                {
                    "index": index,
                    "chunk_id": getattr(chunk, "chunk_id", ""),
                    "doc_title": getattr(chunk, "doc_title", ""),
                    "doc_no": getattr(chunk, "doc_no", ""),
                    "section": getattr(chunk, "section", ""),
                    "page": getattr(chunk, "page", 0),
                    "snippet": content[:200],
                    "score": float(getattr(chunk, "score", 0.0) or 0.0),
                }
            )
    except Exception as exc:  # noqa: BLE001 - 检索失败仅影响引用，不影响 SPC 结果
        logger.warning("SPC 引用检索失败 inspection_id=%s: %s", inspection_id, exc)

    narrative = ""
    try:
        from app.services.rag.llm import get_llm_client
        from app.services.rag.prompts import spc_narrative_messages

        messages = spc_narrative_messages(analysis, contexts)
        response = get_llm_client().chat(messages)
        narrative = response.content or ""
    except Exception as exc:  # noqa: BLE001 - 大模型不可用时降级为模板文案
        logger.warning("SPC 解读生成失败，降级为模板文案: %s", exc)
        warnings.append("大模型解读不可用，已降级为模板文案")
    if not narrative.strip():
        narrative = _template_narrative(analysis)

    return SPCResult(
        characteristics=characteristics,
        narrative=narrative,
        citations=citations,
        warnings=warnings,
    )
