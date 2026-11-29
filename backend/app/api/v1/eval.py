"""RAG 评测接口：用例管理与批量评测运行。"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.logging import get_logger
from app.db.models import EvalCase, EvalRun, User
from app.db.session import get_db
from app.schemas.report import EvalCaseCreate, EvalCaseOut, EvalRunOut
from app.services.evaluation import run_evaluation, save_eval_run

logger = get_logger(__name__)

router = APIRouter(prefix="/eval", tags=["评测"])


class EvalRunRequest(BaseModel):
    """评测运行请求。"""

    limit: int = Field(default=50, ge=1, le=500, description="参与评测的用例数量上限")
    name: str = Field(default="", description="评测运行名称")
    # 要跑的链路：legacy（原始单轮检索问答）/ agent（智能体）
    chains: list[str] = ['legacy', 'agent']



@router.get("/cases", response_model=list[EvalCaseOut], summary="评测用例列表")
def list_cases(
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[EvalCaseOut]:
    """分页列出评测用例。

    :param limit: 返回条数上限
    :param offset: 偏移量
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 用例列表
    """
    cases = db.scalars(
        select(EvalCase).order_by(EvalCase.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return [EvalCaseOut.model_validate(c) for c in cases]


@router.post(
    "/cases",
    response_model=EvalCaseOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增评测用例",
)
def create_case(
    payload: EvalCaseCreate,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> EvalCaseOut:
    """新增一条评测用例。

    :param payload: 用例内容
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 新建的用例
    """
    case = EvalCase(
        question=payload.question,
        expected_answer=payload.expected_answer,
        expected_keywords=list(payload.expected_keywords),
        expected_doc_ids=list(payload.expected_doc_ids),
        expected_kb_ids=list(payload.expected_kb_ids),
        category=payload.category,
        enabled=True,
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return EvalCaseOut.model_validate(case)


@router.delete("/cases/{case_id}", summary="删除评测用例")
def delete_case(
    case_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    """删除评测用例。

    :param case_id: 用例主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 操作结果
    :raises HTTPException: 用例不存在时抛出 404
    """
    case = db.get(EvalCase, case_id)
    if case is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="评测用例不存在")
    db.delete(case)
    db.commit()
    return {"ok": True}


@router.post("/run", response_model=EvalRunOut, status_code=status.HTTP_201_CREATED, summary="执行评测")
def run_eval(
    payload: EvalRunRequest = EvalRunRequest(),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> EvalRunOut:
    """批量执行评测并保存运行记录。

    :param payload: 评测运行参数
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 评测运行记录
    """
    chains = tuple(payload.chains) if payload.chains else ('agent',)
    result = run_evaluation(db, limit=payload.limit, chains=chains)
    name = (payload.name or "").strip() or f"评测 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    run = save_eval_run(db, name, result)
    return EvalRunOut.model_validate(run)


@router.get("/runs", response_model=list[EvalRunOut], summary="评测运行列表")
def list_runs(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[EvalRunOut]:
    """分页列出评测运行记录。

    :param limit: 返回条数上限
    :param offset: 偏移量
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 评测运行列表
    """
    runs = db.scalars(
        select(EvalRun).order_by(EvalRun.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return [EvalRunOut.model_validate(r) for r in runs]


@router.get("/runs/{run_id}", response_model=EvalRunOut, summary="评测运行详情")
def get_run(
    run_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> EvalRunOut:
    """返回单次评测运行的指标与明细。

    :param run_id: 运行主键
    :param db: 数据库会话
    :param _: 当前登录用户
    :return: 评测运行详情
    :raises HTTPException: 运行记录不存在时抛出 404
    """
    run = db.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="评测运行记录不存在")
    return EvalRunOut.model_validate(run)
