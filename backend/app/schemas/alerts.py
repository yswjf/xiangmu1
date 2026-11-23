'''质量预警与知识闭环的请求响应模型。'''
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ScanIn(BaseModel):
    """手动触发预警扫描。"""

    lookback_days: int = 30
    inspection_ids: list[str] = Field(default_factory=list)


class AlertInterpretIn(BaseModel):
    """AI 解读请求。"""

    kb_ids: list[str] = Field(default_factory=list)


class AlertAckIn(BaseModel):
    """确认或关闭告警。"""

    note: str = ''


class AlertToNcrIn(BaseModel):
    """由告警开立不合格品单。"""

    title: str = ''
    severity: str = ''


class AlertOut(BaseModel):
    """告警输出。"""

    id: str
    code: str = ''
    rule: str = ''
    level: str = 'warning'
    level_label: str = ''
    title: str = ''
    detail: str = ''
    suggestion: str = ''
    inspection_id: str | None = None
    inspection_code: str = ''
    line: str = ''
    batch_no: str = ''
    characteristic: str = ''
    metrics: dict = Field(default_factory=dict)
    interpretation: str = ''
    actions: list = Field(default_factory=list)
    citations: list = Field(default_factory=list)
    degraded: bool = False
    status: str = 'open'
    ack_by: str = ''
    ack_note: str = ''
    closed_by: str = ''
    created_at: datetime | None = None
    closed_at: datetime | None = None

    model_config = {'from_attributes': True}


class PublishIn(BaseModel):
    """知识沉淀请求。"""

    source_type: str = 'ncr'
    source_id: str = ''
    kb_id: str = ''
    title: str = ''
    allow_duplicate: bool = False


class FeedbackIn(BaseModel):
    """问答反馈请求。"""

    message_id: str = ''
    conversation_id: str = ''
    question: str = ''
    answer: str = ''
    rating: int = 0
    comment: str = ''
    citations: list = Field(default_factory=list)


class FeedbackOut(BaseModel):
    """问答反馈输出。"""

    id: str
    message_id: str | None = None
    conversation_id: str | None = None
    question: str = ''
    answer: str = ''
    rating: int = 0
    comment: str = ''
    user: str = ''
    converted_case_id: str | None = None
    created_at: datetime | None = None

    model_config = {'from_attributes': True}


class PublicationOut(BaseModel):
    """知识沉淀记录输出。"""

    id: str
    source_type: str = 'ncr'
    source_id: str = ''
    source_code: str = ''
    title: str = ''
    doc_id: str | None = None
    kb_id: str = ''
    status: str = 'published'
    similarity: float = 0.0
    duplicate_of: str | None = None
    chunk_count: int = 0
    created_by: str = ''
    created_at: datetime | None = None

    model_config = {'from_attributes': True}
