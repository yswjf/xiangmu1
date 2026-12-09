"""健康检查接口：数据库、Redis、大模型与向量化服务状态。"""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import engine

logger = get_logger(__name__)

router = APIRouter(tags=["健康检查"])


def _check_database() -> bool:
    """探测数据库连通性。

    :return: 数据库可用返回 True
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001 - 健康检查不应因探测失败而报错
        logger.warning("数据库探测失败: %s", exc)
        return False


def _check_redis() -> bool:
    """探测 Redis 连通性。

    :return: Redis 可用返回 True
    """
    client = None
    try:
        import redis as redis_lib

        client = redis_lib.Redis.from_url(
            settings.redis_url, socket_connect_timeout=1, socket_timeout=1
        )
        return bool(client.ping())
    except Exception as exc:  # noqa: BLE001 - Redis 不可用不影响整体健康状态
        logger.warning("Redis 探测失败: %s", exc)
        return False
    finally:
        if client is not None:
            try:
                client.close()
            except Exception as exc:  # noqa: BLE001 - 关闭连接失败无需中断
                logger.debug("关闭 Redis 连接失败: %s", exc)


@router.get("/health", summary="健康检查")
def health() -> dict:
    """返回服务各依赖组件的运行状态。

    :return: 状态字典
    """
    db_ok = _check_database()
    redis_ok = _check_redis()
    return {
        "status": "ok" if db_ok else "degraded",
        "db": db_ok,
        "redis": redis_ok,
        "llm": "configured" if settings.resolved_llm_api_key else "mock",
        "embedding": settings.embedding_provider,
        "version": f"{settings.app_name} {settings.app_env}",
    }
