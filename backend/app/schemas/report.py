"""报告 / 缺陷分析 / 评测模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class DefectAnalysisRequest(BaseModel):
    inspection_id: str | None = None
    defect_type: str = ""
    phenomenon: str = ""
    product: str = ""
    line: str = ""
    batch_no: str = ""
    quantity: int = 0
    extra: dict = Field(default_factory=dict)


class DefectAnalysisOut(BaseModel):
    id: str
    defect_type: str = ""
    phenomenon: str = ""
    five_why: list = Field(default_factory=list)
    fishbone: dict = Field(default_factory=dict)
    root_cause: str = ""
    capa: list = Field(default_factory=list)
    citations: list = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


class ReportRequest(BaseModel):
    report_type: str = "8d"  # 8d / spc / inspection / capa
    inspection_id: str | None = None
    title: str | None = None
    kb_ids: list[str] = Field(default_factory=list)
    extra: dict = Field(default_factory=dict)


class ReportOut(BaseModel):
    id: str
    code: str = ""
    title: str = ""
    report_type: str = "8d"
    status: str = "draft"
    inspection_id: str | None = None
    content: dict = Field(default_factory=dict)
    markdown: str = ""
    citations: list = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


class EvalCaseCreate(BaseModel):
    question: str
    expected_answer: str = ""
    expected_keywords: list[str] = Field(default_factory=list)
    expected_doc_ids: list[str] = Field(default_factory=list)
    expected_kb_ids: list[str] = Field(default_factory=list)
    category: str = "通用"


class EvalCaseOut(BaseModel):
    id: str
    question: str
    expected_answer: str = ""
    expected_keywords: list[str] = Field(default_factory=list)
    expected_doc_ids: list[str] = Field(default_factory=list)
    expected_kb_ids: list[str] = Field(default_factory=list)
    category: str = "通用"
    enabled: bool = True

    model_config = {"from_attributes": True}


class EvalRunOut(BaseModel):
    id: str
    name: str = ""
    metrics: dict = Field(default_factory=dict)
    by_type: dict = Field(default_factory=dict)
    metrics_by_chain: dict = Field(default_factory=dict)
    gates: list = Field(default_factory=list)
    details: list = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = {"from_attributes": True}
