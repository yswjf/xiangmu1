"""检验批次 / 检验项 / SPC 模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class InspectionItemIn(BaseModel):
    characteristic: str = ""
    nominal: float | None = None
    tol_lower: float | None = None
    tol_upper: float | None = None
    measured: float | None = None
    unit: str = "mm"
    defect_type: str = ""
    defect_level: str = ""
    note: str = ""


class InspectionCreate(BaseModel):
    code: str | None = None
    product: str = ""
    product_no: str = ""
    line: str = ""
    batch_no: str = ""
    quantity: int = 0
    operator: str = ""
    note: str = ""
    items: list[InspectionItemIn] = Field(default_factory=list)


class InspectionItemOut(BaseModel):
    id: str
    ordinal: int = 0
    characteristic: str = ""
    nominal: float | None = None
    tol_lower: float | None = None
    tol_upper: float | None = None
    measured: float | None = None
    unit: str = "mm"
    judgment: str = "pending"
    defect_type: str = ""
    defect_level: str = ""
    note: str = ""

    model_config = {"from_attributes": True}


class InspectionOut(BaseModel):
    id: str
    code: str = ""
    product: str = ""
    product_no: str = ""
    line: str = ""
    batch_no: str = ""
    quantity: int = 0
    operator: str = ""
    note: str = ""
    created_at: datetime | None = None
    items: list[InspectionItemOut] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class InspectionSummary(BaseModel):
    total: int = 0
    ok: int = 0
    ng: int = 0
    pass_rate: float = 0.0


class SPCCharacteristic(BaseModel):
    characteristic: str = ""
    unit: str = "mm"
    nominal: float | None = None
    lsl: float | None = None
    usl: float | None = None
    mean: float = 0.0
    std: float = 0.0
    cp: float | None = None
    cpk: float | None = None
    ppm: float = 0.0
    out_of_spec: int = 0
    points: list[float] = Field(default_factory=list)
    violations: list[dict] = Field(default_factory=list)


class SPCResult(BaseModel):
    characteristics: list[SPCCharacteristic] = Field(default_factory=list)
    narrative: str = ""
    citations: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
