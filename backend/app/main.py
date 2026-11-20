"""FastAPI 应用入口：装配路由、中间件、静态前端与启动初始化。"""
from __future__ import annotations

import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1 import api_router
from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import SessionLocal, engine, init_db

logger = get_logger(__name__)

#: 数据库连接重试次数与间隔（秒）
DB_RETRY_TIMES = 30
DB_RETRY_INTERVAL = 2.0


def wait_for_database() -> bool:
    """等待数据库可用，最多重试 30 次。

    :return: 数据库可用返回 True
    """
    for attempt in range(1, DB_RETRY_TIMES + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("数据库连接成功（第 %s 次尝试）", attempt)
            return True
        except Exception as exc:  # noqa: BLE001 - 启动阶段重试，等待依赖就绪
            logger.warning("数据库连接失败（第 %s/%s 次）: %s", attempt, DB_RETRY_TIMES, exc)
            time.sleep(DB_RETRY_INTERVAL)
    logger.error("数据库在 %s 次重试后仍不可用", DB_RETRY_TIMES)
    return False


def bootstrap_admin() -> None:
    """创建默认管理员账号（已存在则跳过）。"""
    from app.core.security import hash_password
    from app.db.models import User

    username = settings.bootstrap_admin_username
    with SessionLocal() as db:
        exists = db.query(User).filter(User.username == username).first()
        if exists is not None:
            return
        db.add(
            User(
                username=username,
                password_hash=hash_password(settings.bootstrap_admin_password),
                role="admin",
                full_name="系统管理员",
            )
        )
        db.commit()
    logger.info("已创建默认管理员账号: %s", username)


def warmup_models() -> None:
    """后台预热向量模型与重排模型。

    模型体积较大（重排模型约 1GB），若等首个请求才加载，会让第一次问答
    明显变慢。这里放到后台线程里提前加载，接口保持可用。
    """
    def _run() -> None:
        try:
            from app.services.rag.embedding import get_embedding_provider

            provider = get_embedding_provider()
            provider.embed(["模型预热"])
            logger.info("向量模型预热完成: %s", provider.name)
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响主流程
            logger.warning("向量模型预热失败: %s", exc)
        try:
            from app.services.rag.retriever import preload_reranker

            if preload_reranker():
                logger.info("重排模型预热完成")
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响主流程
            logger.warning("重排模型预热失败: %s", exc)

    threading.Thread(target=_run, name="model-warmup", daemon=True).start()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：启动时初始化数据库、创建管理员并预热模型。"""
    if wait_for_database():
        try:
            init_db()
            bootstrap_admin()
        except Exception as exc:  # noqa: BLE001 - 初始化失败不应阻止进程启动
            logger.exception("数据库初始化失败: %s", exc)
    else:
        logger.error("数据库不可用，已跳过初始化")
    warmup_models()
    yield
    engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="制造业智能质检与质量报告系统",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_prefix)

# 静态前端：挂载在根路径，业务接口（/api/v1）已在挂载前注册，优先级更高
web_dir = Path(settings.web_dir)
if web_dir.exists():
    app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    logger.info("静态前端目录已挂载: %s", web_dir)
else:
    logger.warning("静态前端目录不存在，未挂载: %s", web_dir)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)
