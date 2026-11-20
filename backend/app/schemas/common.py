"""通用响应模型。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    code: str = "error"
    message: str = ""
    detail: Any | None = None


class PageMeta(BaseModel):
    total: int = 0
    page: int = 1
    page_size: int = 20


class OperationResult(BaseModel):
    ok: bool = True
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
