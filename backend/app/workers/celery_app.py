"""Celery 应用实例：统一 broker / backend / 序列化与时区配置。"""
from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "mfgqc",
    broker=settings.broker_url,
    backend=settings.result_backend,
)

celery_app.conf.update(
    include=["app.workers.tasks"],
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=False,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    result_expires=3600,
)

__all__ = ["celery_app"]
