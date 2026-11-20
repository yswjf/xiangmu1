"""知识库 / 文档 / 分块模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    domain: str = "机加工"


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    domain: str | None = None


class KnowledgeBaseOut(BaseModel):
    id: str
    name: str
    description: str = ""
    domain: str = ""
    document_count: int = 0
    chunk_count: int = 0
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


class DocumentOut(BaseModel):
    id: str
    kb_id: str
    kb_name: str = ""
    title: str
    filename: str = ""
    source_type: str = ""
    doc_no: str = ""
    version: str = ""
    status: str = "pending"
    error: str = ""
    chunk_count: int = 0
    created_at: datetime | None = None
    indexed_at: datetime | None = None

    model_config = {"from_attributes": True}


class ChunkOut(BaseModel):
    id: str
    doc_id: str
    doc_title: str = ""
    ordinal: int = 0
    section: str = ""
    page: int = 0
    content: str = ""
    token_count: int = 0

    model_config = {"from_attributes": True}


class TextDocumentCreate(BaseModel):
    """以纯文本方式新增文档。"""

    kb_id: str
    title: str = ""
    content: str
    doc_no: str = ""
    version: str = ""


class IngestStatus(BaseModel):
    document_id: str
    status: str
    chunk_count: int = 0
    error: str = ""
