'''告警规则阈值的读写。

阈值默认写在代码里（`alerts.DEFAULT_ALERT_CONFIG`），运营可以在库里覆盖，
覆盖后立即对新扫描生效，便于按产线调整松紧。
'''
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import AlertThreshold
from app.services.quality.alerts import ALERT_RULES, DEFAULT_ALERT_CONFIG

logger = get_logger(__name__)


def load_thresholds(db: Session) -> dict[str, dict]:
    """读取生效的阈值配置（库里的覆盖值优先）。

    :param db: 数据库会话
    :return: 规则 -> 阈值字典
    """
    effective: dict[str, dict] = {
        rule: dict(config) for rule, config in DEFAULT_ALERT_CONFIG.items()
    }
    try:
        rows = db.scalars(select(AlertThreshold)).all()
    except Exception as exc:  # noqa: BLE001 - 表还没建时退回默认值
        logger.warning('读取告警阈值配置失败，使用默认值：%s', exc)
        return effective
    for row in rows:
        if row.rule not in ALERT_RULES:
            continue
        if not row.enabled:
            effective.pop(row.rule, None)
            continue
        effective.setdefault(row.rule, {}).update(row.config or {})
    return effective


def save_threshold(
    db: Session,
    rule: str,
    config: dict[str, Any],
    level: str = 'warning',
    operator: str = '',
) -> AlertThreshold:
    """保存某条规则的阈值覆盖。

    :param db: 数据库会话
    :param rule: 规则名
    :param config: 阈值字典
    :param level: 告警级别
    :param operator: 操作人
    :return: 阈值记录
    :raises ValueError: 规则名不合法
    """
    if rule not in ALERT_RULES:
        raise ValueError(f'未知规则：{rule}')
    row = db.scalar(select(AlertThreshold).where(AlertThreshold.rule == rule))
    if row is None:
        row = AlertThreshold(rule=rule)
        db.add(row)
    row.config = dict(config or {})
    row.level = level
    row.enabled = True
    row.updated_by = operator
    db.commit()
    db.refresh(row)
    logger.info('告警阈值已更新 rule=%s config=%s', rule, row.config)
    return row


def threshold_overrides(db: Session) -> list[dict]:
    """列出库里已有的阈值覆盖记录。

    :param db: 数据库会话
    :return: 覆盖记录列表
    """
    rows = db.scalars(select(AlertThreshold)).all()
    return [
        {
            'rule': row.rule,
            'level': row.level,
            'config': row.config or {},
            'enabled': row.enabled,
            'updated_by': row.updated_by,
            'updated_at': row.updated_at,
        }
        for row in rows
    ]
