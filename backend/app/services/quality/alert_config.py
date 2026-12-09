'''告警规则阈值的读写。

阈值默认写在代码里（`alerts.DEFAULT_ALERT_CONFIG`），运营可以在库里覆盖，
覆盖后立即对新扫描生效，便于按产线调整松紧。

停用规则的做法：把 ``AlertThreshold.enabled`` 置为 False，该规则就不会出现在
:func:`load_thresholds` 的返回结果里，评估引擎（`alerts.evaluate_alerts`）
以返回结果为准，因此被停用的规则不会再按默认阈值复活。
'''
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import AlertThreshold
from app.services.quality.alerts import (
    ALERT_RULES,
    DEFAULT_ALERT_CONFIG,
    MAX_ALERTS_PER_INSPECTION,
    MAX_PER_INSPECTION_KEY,
)

logger = get_logger(__name__)

#: 预留的全局参数规则名：不是判异规则，只存放全局参数（单批次告警条数上限）
GLOBAL_RULE = MAX_PER_INSPECTION_KEY


def load_thresholds(db: Session) -> dict[str, Any]:
    """读取生效的阈值配置（库里的覆盖值优先）。

    返回 ``{规则名: 阈值字典}``：

    - 每条规则的阈值都是"默认值 + 库中覆盖值"的完整合并结果；
    - 被停用（``enabled=False``）的规则不会出现在返回结果里，调用方据此判定
      该规则不生效；
    - 顶层另有全局参数 ``max_per_inspection``（单批次最多告警条数）。

    :param db: 数据库会话
    :return: 规则 -> 阈值字典（外加顶层的 max_per_inspection）
    """
    effective: dict[str, Any] = {
        rule: dict(config) for rule, config in DEFAULT_ALERT_CONFIG.items()
    }
    effective[GLOBAL_RULE] = MAX_ALERTS_PER_INSPECTION
    try:
        rows = db.scalars(select(AlertThreshold)).all()
    except Exception as exc:  # noqa: BLE001 - 表还没建时退回默认值
        logger.warning('读取告警阈值配置失败，使用默认值：%s', exc)
        return effective
    for row in rows:
        if row.rule == GLOBAL_RULE:
            if not row.enabled:
                effective.pop(GLOBAL_RULE, None)
                continue
            value = (row.config or {}).get(GLOBAL_RULE)
            if value is None:
                continue
            try:
                effective[GLOBAL_RULE] = int(value)
            except (TypeError, ValueError):
                logger.warning('全局参数 %s 取值非法：%s', GLOBAL_RULE, value)
            continue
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
    enabled: bool = True,
) -> AlertThreshold:
    """保存某条规则的阈值覆盖。

    :param db: 数据库会话
    :param rule: 规则名（也可用全局参数名 ``max_per_inspection``）
    :param config: 阈值字典
    :param level: 告警级别
    :param operator: 操作人
    :param enabled: 是否启用该规则（False 表示停用该规则）
    :return: 阈值记录
    :raises ValueError: 规则名不合法
    """
    if rule not in ALERT_RULES and rule != GLOBAL_RULE:
        raise ValueError(f'未知规则：{rule}')
    row = db.scalar(select(AlertThreshold).where(AlertThreshold.rule == rule))
    if row is None:
        row = AlertThreshold(rule=rule)
        db.add(row)
    row.config = dict(config or {})
    row.level = level
    row.enabled = bool(enabled)
    row.updated_by = operator
    db.commit()
    db.refresh(row)
    logger.info(
        '告警阈值已更新 rule=%s config=%s enabled=%s', rule, row.config, row.enabled
    )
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
