"""问答 / 会话模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class Citation(BaseModel):
    """一条引用：定位到知识库原文片段。"""

    index: int = 0
    chunk_id: str = ""
    doc_id: str = ""
    doc_title: str = ""
    doc_no: str = ""
    section: str = ""
    page: int = 0
    snippet: str = ""
    score: float = 0.0


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)
    kb_ids: list[str] = Field(default_factory=list)
    conversation_id: str | None = None
    top_k: int | None = None
    use_rerank: bool | None = None
    temperature: float | None = None
    # 显式传入的历史对话（可选）。不传时由服务端按 conversation_id 从库里读取。
    history: list[dict] = Field(default_factory=list)


class ChatAnswer(BaseModel):
    answer: str = ""
    citations: list[Citation] = Field(default_factory=list)
    conversation_id: str = ""
    message_id: str = ""
    elapsed_ms: int = 0
    llm_model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    mock: bool = False


class ChatMessageOut(BaseModel):
    id: str
    role: str
    content: str = ""
    citations: list[dict] = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: str
    title: str = ""
    kb_ids: list[str] = Field(default_factory=list)
    created_at: datetime | None = None

    model_config = {"from_attributes": True}
