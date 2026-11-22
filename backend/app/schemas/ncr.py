'''不合格品处置（NCR）相关的请求与响应模型。'''
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class NCRCreate(BaseModel):
    """开立不合格品单。"""

    title: str = ''
    product: str = ''
    product_no: str = ''
    line: str = ''
    batch_no: str = ''
    quantity: int = 0
    ng_quantity: int = 0
    severity: str = 'MI'
    defect_type: str = ''
    characteristic: str = ''
    phenomenon: str = ''
    inspection_id: str = ''
    note: str = ''


class NCRTransitionIn(BaseModel):
    """状态流转请求。"""

    action: str = Field(description='状态机动作名，如 submit / isolate / decide / close')
    note: str = ''
    extra: dict = Field(default_factory=dict)


class NCRAssessIn(BaseModel):
    """AI 处置评估请求。"""

    kb_ids: list[str] = Field(default_factory=list)


class NCREventOut(BaseModel):
    """流转事件。"""

    id: str
    action: str = ''
    action_label: str = ''
    from_status: str = ''
    to_status: str = ''
    from_status_label: str = ''
    to_status_label: str = ''
    actor: str = ''
    actor_role: str = ''
    note: str = ''
    created_at: datetime | None = None

    model_config = {'from_attributes': True}


class NCROut(BaseModel):
    """不合格品单输出。"""

    id: str
    code: str = ''
    title: str = ''
    product: str = ''
    product_no: str = ''
    line: str = ''
    batch_no: str = ''
    quantity: int = 0
    ng_quantity: int = 0
    isolation_quantity: int = 0
    severity: str = 'MI'
    severity_label: str = ''
    defect_type: str = ''
    characteristic: str = ''
    phenomenon: str = ''
    inspection_id: str | None = None
    status: str = 'draft'
    status_label: str = ''
    allowed_actions: list[str] = Field(default_factory=list)
    disposition: str = ''
    disposition_label: str = ''
    disposition_note: str = ''
    root_cause: str = ''
    reviewer: str = ''
    report_id: str | None = None
    ai_assessment: dict = Field(default_factory=dict)
    impact: dict = Field(default_factory=dict)
    citations: list = Field(default_factory=list)
    created_by: str = ''
    created_at: datetime | None = None
    closed_at: datetime | None = None
    events: list[NCREventOut] = Field(default_factory=list)

    model_config = {'from_attributes': True}
