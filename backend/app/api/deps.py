"""FastAPI 公共依赖。"""
from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.models import User
from app.db.session import get_db

bearer_scheme = HTTPBearer(auto_error=False)

CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="登录状态已失效，请重新登录",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or not credentials.credentials:
        raise CREDENTIALS_ERROR
    try:
        payload = decode_access_token(credentials.credentials)
    except Exception as exc:  # noqa: BLE001
        raise CREDENTIALS_ERROR from exc
    username = payload.get("sub")
    if not username:
        raise CREDENTIALS_ERROR
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise CREDENTIALS_ERROR
    return user


def get_admin_user(user: User = Depends(get_current_user)) -> User:
    if user.role not in {"admin", "quality_manager"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要质量主管权限")
    return user
