"""基线版本：建立当前全部表结构。

本项目此前用 Base.metadata.create_all 建表，这里用一条 baseline 迁移把
当前结构固化下来：存量库执行 `alembic stamp head` 即可，不需要重建。
"""
from __future__ import annotations

from alembic import op

from app.db import models  # noqa: F401  确保模型被注册
from app.db.session import Base

revision = '0001_baseline'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """按当前模型建表（幂等，已存在的表会跳过）。"""
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    """删除全部表。"""
    Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
