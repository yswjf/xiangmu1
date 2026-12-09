"""认证相关模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)


class RegisterRequest(BaseModel):
    """注册请求。

    刻意**不包含 role 字段**：角色由服务端按固定默认值分配，
    避免客户端自行注册成 admin / quality_manager 造成越权。
    管理员的开通由 seed 脚本或后续的管理员接口完成。

    ``extra='forbid'`` 让多余的字段（例如 role）直接被拒绝，
    而不是被静默忽略——避免调用方误以为自己的 role 生效了。
    """

    model_config = ConfigDict(extra='forbid')

    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    full_name: str = ""


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: "UserOut"


class UserOut(BaseModel):
    id: str
    username: str
    role: str
    full_name: str = ""
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


TokenResponse.model_rebuild()
