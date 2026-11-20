"""质量域服务层：SPC 统计、缺陷根因分析（CAPA）、质量报告生成与导出。

模块划分：
- :mod:`app.services.quality.spc`：检验判定、过程能力、X-bar/R 控制图、检验批次聚合。
- :mod:`app.services.quality.capa`：缺陷 5Why/鱼骨图/CAPA 生成、质量报告内容生成。
- :mod:`app.services.quality.report_export`：质量报告的 Markdown / Word / HTML 导出。

日志统一走 :func:`app.core.logging.get_logger`；当该模块因环境缺少依赖
（典型情况：单独运行单元测试、缺少 pydantic-settings）无法导入时，降级为
标准库 :mod:`logging`，保证质量域纯函数可独立测试。
"""

from __future__ import annotations

import logging as _logging

try:  # 优先使用项目统一日志实现
    from app.core.logging import get_logger
except Exception:  # pragma: no cover - 独立测试环境下的降级分支
    def get_logger(name: str) -> _logging.Logger:
        """降级版 get_logger：未安装项目依赖时回退到标准库 logging。

        :param name: logger 名称
        :return: 标准库 logger 实例
        """
        return _logging.getLogger(name)


__all__ = ["get_logger", "spc", "capa", "report_export"]
