"""ORM 模型：知识库 / 文档 / 分块 / 检验批次 / 缺陷 / 报告 / 评测。"""
from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def _uuid() -> str:
    return uuid.uuid4().hex


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="engineer")
    full_name: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    domain: Mapped[str] = mapped_column(String(64), default="机加工")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    documents: Mapped[list["Document"]] = relationship(back_populates="kb", cascade="all, delete-orphan")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    filename: Mapped[str] = mapped_column(String(255), default="")
    source_type: Mapped[str] = mapped_column(String(32), default="markdown")
    doc_no: Mapped[str] = mapped_column(String(64), default="")  # 规范编号，如 QC-SPEC-001
    version: Mapped[str] = mapped_column(String(32), default="")
    source_path: Mapped[str] = mapped_column(String(255), default="")  # 原始文件落地路径
    raw_text: Mapped[str] = mapped_column(Text, default="")  # 文本类文档的原文（避免重复解析）
    status: Mapped[str] = mapped_column(String(32), default="pending")  # pending/parsing/indexing/ready/failed
    error: Mapped[str] = mapped_column(Text, default="")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    kb: Mapped[KnowledgeBase] = relationship(back_populates="documents")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class Chunk(Base):
    """分块：同时存稠密向量与全文检索向量，用于混合召回。"""

    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    doc_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    kb_id: Mapped[str] = mapped_column(String(32), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, default=0)
    section: Mapped[str] = mapped_column(String(255), default="")
    page: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(512), nullable=True)
    tsv: Mapped[str | None] = mapped_column(TSVECTOR, nullable=True)

    document: Mapped[Document] = relationship(back_populates="chunks")

    __table_args__ = (
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv_gin", "tsv", postgresql_using="gin"),
    )


class Inspection(Base):
    """检验批次（一张检验单/一个生产批）。"""

    __tablename__ = "inspections"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    product: Mapped[str] = mapped_column(String(128), default="")
    product_no: Mapped[str] = mapped_column(String(64), default="")
    line: Mapped[str] = mapped_column(String(64), default="")  # 产线
    batch_no: Mapped[str] = mapped_column(String(64), default="")
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    operator: Mapped[str] = mapped_column(String(64), default="")
    source: Mapped[str] = mapped_column(String(32), default="manual")  # manual/csv/api
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["InspectionItem"]] = relationship(
        back_populates="inspection", cascade="all, delete-orphan"
    )


class InspectionItem(Base):
    """检验项：实测值对公差上下限的判定结果。"""

    __tablename__ = "inspection_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    inspection_id: Mapped[str] = mapped_column(
        ForeignKey("inspections.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0)
    characteristic: Mapped[str] = mapped_column(String(128), default="")  # 检验特性，如 Φ50h7
    nominal: Mapped[float | None] = mapped_column(Float, nullable=True)
    tol_lower: Mapped[float | None] = mapped_column(Float, nullable=True)
    tol_upper: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(16), default="mm")
    judgment: Mapped[str] = mapped_column(String(16), default="pending")  # ok/ng/pending
    defect_type: Mapped[str] = mapped_column(String(64), default="")
    defect_level: Mapped[str] = mapped_column(String(16), default="")  # critical/major/minor
    note: Mapped[str] = mapped_column(Text, default="")

    inspection: Mapped[Inspection] = relationship(back_populates="items")


class DefectAnalysis(Base):
    """缺陷根因分析与纠正预防措施（5Why / 鱼骨图 / CAPA）。"""

    __tablename__ = "defect_analyses"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    inspection_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    defect_type: Mapped[str] = mapped_column(String(128), default="")
    phenomenon: Mapped[str] = mapped_column(Text, default="")
    five_why: Mapped[list] = mapped_column(JSONB, default=list)
    fishbone: Mapped[dict] = mapped_column(JSONB, default=dict)
    root_cause: Mapped[str] = mapped_column(Text, default="")
    capa: Mapped[list] = mapped_column(JSONB, default=list)
    citations: Mapped[list] = mapped_column(JSONB, default=list)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QualityReport(Base):
    """质量报告：8D / SPC 分析 / 检验汇总 / CAPA。"""

    __tablename__ = "quality_reports"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    report_type: Mapped[str] = mapped_column(String(32), default="8d")  # 8d/spc/inspection/capa/monthly
    status: Mapped[str] = mapped_column(String(32), default="draft")
    inspection_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    content: Mapped[dict] = mapped_column(JSONB, default=dict)
    markdown: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[list] = mapped_column(JSONB, default=list)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Conversation(Base):
    """多轮会话。"""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(255), default="")
    kb_ids: Mapped[list] = mapped_column(JSONB, default=list)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="ChatMessage.created_at"
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))  # user/assistant/system
    content: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class EvalCase(Base):
    """RAG 评测用例。"""

    __tablename__ = "eval_cases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    question: Mapped[str] = mapped_column(Text)
    expected_answer: Mapped[str] = mapped_column(Text, default="")
    expected_keywords: Mapped[list] = mapped_column(JSONB, default=list)
    expected_doc_ids: Mapped[list] = mapped_column(JSONB, default=list)
    expected_kb_ids: Mapped[list] = mapped_column(JSONB, default=list)
    category: Mapped[str] = mapped_column(String(64), default="通用")
    # 问法类型：factoid / colloquial / multi_part / boundary / followup
    answer_type: Mapped[str] = mapped_column(
        String(32), default="factoid", server_default="factoid"
    )
    # 答案里必须出现的关键事实
    must_include: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    # 多部件用例的期望子问题
    expected_subquestions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    # 多轮用例的既往对话
    turns: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), default="")
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    by_type: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    metrics_by_chain: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    gates: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    details: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """操作审计（质量体系可追溯性要求）。"""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user: Mapped[str] = mapped_column(String(64), default="")
    action: Mapped[str] = mapped_column(String(64), default="")
    target: Mapped[str] = mapped_column(String(128), default="")
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NCR(Base):
    """不合格品单（MRB）：开立 -> 隔离 -> 评审 -> 决策 -> 验证 -> 关闭。"""

    __tablename__ = "ncrs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    product: Mapped[str] = mapped_column(String(128), default="")
    product_no: Mapped[str] = mapped_column(String(64), default="")
    line: Mapped[str] = mapped_column(String(64), default="", index=True)
    batch_no: Mapped[str] = mapped_column(String(64), default="", index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    ng_quantity: Mapped[int] = mapped_column(Integer, default=0)
    isolation_quantity: Mapped[int] = mapped_column(Integer, default=0)
    severity: Mapped[str] = mapped_column(String(8), default="MI", index=True)
    defect_type: Mapped[str] = mapped_column(String(64), default="")
    characteristic: Mapped[str] = mapped_column(String(128), default="", index=True)
    phenomenon: Mapped[str] = mapped_column(Text, default="")
    inspection_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    disposition: Mapped[str] = mapped_column(String(24), default="")
    disposition_note: Mapped[str] = mapped_column(Text, default="")
    root_cause: Mapped[str] = mapped_column(Text, default="")
    reviewer: Mapped[str] = mapped_column(String(64), default="")
    reviewer_role: Mapped[str] = mapped_column(String(32), default="")
    report_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    ai_assessment: Mapped[dict] = mapped_column(JSONB, default=dict)
    impact: Mapped[dict] = mapped_column(JSONB, default=dict)
    citations: Mapped[list] = mapped_column(JSONB, default=list)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    events: Mapped[list["NCREvent"]] = relationship(
        back_populates="ncr", cascade="all, delete-orphan", order_by="NCREvent.created_at"
    )


class NCREvent(Base):
    """不合格品单的状态流转事件，保证处置过程可追溯。"""

    __tablename__ = "ncr_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    ncr_id: Mapped[str] = mapped_column(ForeignKey("ncrs.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str] = mapped_column(String(16), default="")
    to_status: Mapped[str] = mapped_column(String(16), default="")
    action: Mapped[str] = mapped_column(String(32), default="")
    actor: Mapped[str] = mapped_column(String(64), default="")
    actor_role: Mapped[str] = mapped_column(String(32), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    ncr: Mapped[NCR] = relationship(back_populates="events")



class QualityAlert(Base):
    """质量预警告警：由统计规则引擎自动产生。"""

    __tablename__ = "quality_alerts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    rule: Mapped[str] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(16), default="warning", index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    inspection_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    inspection_code: Mapped[str] = mapped_column(String(64), default="")
    line: Mapped[str] = mapped_column(String(64), default="")
    batch_no: Mapped[str] = mapped_column(String(64), default="")
    characteristic: Mapped[str] = mapped_column(String(128), default="")
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    interpretation: Mapped[str] = mapped_column(Text, default="")
    actions: Mapped[list] = mapped_column(JSONB, default=list)
    citations: Mapped[list] = mapped_column(JSONB, default=list)
    degraded: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    ack_by: Mapped[str] = mapped_column(String(64), default="")
    ack_note: Mapped[str] = mapped_column(Text, default="")
    ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str] = mapped_column(String(64), default="")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AlertThreshold(Base):
    """告警规则阈值配置（运营可调，默认取代码内置值）。"""

    __tablename__ = "alert_thresholds"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    rule: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    level: Mapped[str] = mapped_column(String(16), default="warning")
    config: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class QaFeedback(Base):
    """质检问答的点赞点踩反馈，可转成评测用例。"""

    __tablename__ = "qa_feedback"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    message_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text, default="")
    answer: Mapped[str] = mapped_column(Text, default="")
    rating: Mapped[int] = mapped_column(Integer, default=0)  # 1 赞 / -1 踩
    comment: Mapped[str] = mapped_column(Text, default="")
    user: Mapped[str] = mapped_column(String(64), default="")
    citations: Mapped[list] = mapped_column(JSONB, default=list)
    converted_case_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KnowledgePublication(Base):
    """知识闭环沉淀记录：质量事件 -> 知识条目。"""

    __tablename__ = "knowledge_publications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    source_type: Mapped[str] = mapped_column(String(24), default="ncr", index=True)
    source_id: Mapped[str] = mapped_column(String(32), index=True)
    source_code: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    doc_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    kb_id: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(24), default="published", index=True)
    similarity: Mapped[float] = mapped_column(Float, default=0.0)
    duplicate_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


Index("ix_documents_kb_status", Document.kb_id, Document.status)
Index("ix_inspection_items_batch", InspectionItem.inspection_id, InspectionItem.characteristic)
