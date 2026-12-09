"""认证接口：注册、登录、当前用户。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import AuditLog, User
from app.db.session import get_db
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut

router = APIRouter(prefix="/auth", tags=["认证"])

#: 自助注册一律分配的角色；管理员账号由 seed 脚本单独开通
DEFAULT_REGISTER_ROLE = 'engineer'


@router.post("/register", response_model=UserOut, summary="注册用户")
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> User:
    exists = db.query(User).filter(User.username == payload.username).first()
    if exists:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名已存在")
    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        # 角色固定由服务端分配：客户端无法自行提权成 admin / quality_manager
        role=DEFAULT_REGISTER_ROLE,
        full_name=payload.full_name or payload.username,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add(AuditLog(user=user.username, action="register", target=user.username))
    db.commit()
    return user


@router.post("/login", response_model=TokenResponse, summary="登录获取令牌")
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.query(User).filter(User.username == payload.username).first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    token = create_access_token(user.username, user.role)
    db.add(AuditLog(user=user.username, action="login", target=user.username))
    db.commit()
    return TokenResponse(
        access_token=token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserOut.model_validate(user),
    )


@router.get("/me", response_model=UserOut, summary="当前登录用户")
def me(user: User = Depends(get_current_user)) -> User:
    return user
