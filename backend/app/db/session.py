"""数据库引擎与会话。"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

engine = create_engine(
    settings.sqlalchemy_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """建表 + 启用 pgvector 扩展。"""
    from app.db import models  # noqa: F401  确保模型被注册

    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        _apply_idempotent_columns(conn)


#: 需要给存量表补齐的列（项目没有迁移框架，用幂等 DDL 兜底）
_IDEMPOTENT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("eval_cases", "answer_type", "VARCHAR(32) DEFAULT 'factoid'"),
    ("eval_cases", "must_include", "JSONB DEFAULT '[]'::jsonb"),
    ("eval_cases", "expected_subquestions", "JSONB DEFAULT '[]'::jsonb"),
    ("eval_cases", "turns", "JSONB DEFAULT '[]'::jsonb"),
    ("eval_runs", "by_type", "JSONB DEFAULT '{}'::jsonb"),
    ("eval_runs", "metrics_by_chain", "JSONB DEFAULT '{}'::jsonb"),
    ("eval_runs", "gates", "JSONB DEFAULT '[]'::jsonb"),
    ("alert_thresholds", "config", "JSONB DEFAULT '{}'::jsonb"),
)


#: 需要与模型保持一致的 NOT NULL 约束（模型里 Mapped[list] / Mapped[dict] 隐含非空）
_NOT_NULL_COLUMNS: tuple[tuple[str, str], ...] = (
    ("eval_cases", "answer_type"),
    ("eval_cases", "must_include"),
    ("eval_cases", "expected_subquestions"),
    ("eval_cases", "turns"),
    ("eval_runs", "by_type"),
    ("eval_runs", "metrics_by_chain"),
    ("eval_runs", "gates"),
    ("alert_thresholds", "config"),
)


def _apply_idempotent_columns(conn) -> None:
    """给已存在的表补齐新增列（可重复执行）。

    :param conn: 数据库连接
    """
    for table, column, ddl in _IDEMPOTENT_COLUMNS:
        conn.execute(
            text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl}")
        )
    # 与 ORM 模型对齐非空约束（模型里 Mapped[list] / Mapped[dict] 隐含 NOT NULL）
    for table, column in _NOT_NULL_COLUMNS:
        conn.execute(
            text(f"ALTER TABLE {table} ALTER COLUMN {column} SET NOT NULL")
        )
