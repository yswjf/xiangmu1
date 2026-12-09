"""认证与权限边界测试。

重点覆盖「自助注册提权」这一类越权风险：公开的注册接口不允许客户端
自行指定角色，管理员 / 质量主管的账号只能由 seed 脚本或管理员接口开通。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.v1.auth import DEFAULT_REGISTER_ROLE
from app.schemas.auth import RegisterRequest


def test_register_request_rejects_explicit_role() -> None:
    """注册契约里不应再暴露 role 字段，客户端传了也要被拒绝。"""
    with pytest.raises(ValidationError):
        RegisterRequest(username='someone', password='secret123', role='admin')


def test_register_request_defaults_without_role() -> None:
    """正常注册请求不带 role 时可以正常构造。"""
    payload = RegisterRequest(username='someone', password='secret123')
    assert payload.username == 'someone'
    assert not hasattr(payload, 'role')


def test_extra_role_field_in_body_is_rejected() -> None:
    """即使请求体里塞了 role，也会被拒绝而不是被静默忽略。"""
    with pytest.raises(ValidationError):
        RegisterRequest.model_validate(
            {'username': 'someone', 'password': 'secret123', 'role': 'quality_manager'}
        )


def test_self_register_role_is_fixed_default() -> None:
    """自助注册分配的角色是固定的安全默认值。"""
    assert DEFAULT_REGISTER_ROLE == 'engineer'
    assert DEFAULT_REGISTER_ROLE not in {'admin', 'quality_manager'}


def test_admin_roles_are_not_client_selectable() -> None:
    """特权角色集合与自助注册角色不重叠。"""
    privileged = {'admin', 'quality_manager'}
    assert DEFAULT_REGISTER_ROLE not in privileged
