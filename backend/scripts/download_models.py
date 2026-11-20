"""启动前预热本地 embedding / rerank 模型。

模型下载失败不会阻塞服务启动，系统会自动降级为离线哈希向量，
因此本脚本始终以退出码 0 结束。
"""
from __future__ import annotations

import os
import sys

from app.core.config import settings
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)

MODELS = [
    ("BAAI/bge-small-zh-v1.5", "本地向量模型"),
    ("BAAI/bge-reranker-base", "重排模型"),
]


def main() -> int:
    """下载模型到 models 目录。

    :return: 始终返回 0，保证容器可以继续启动
    """
    setup_logging()
    if os.getenv("SKIP_MODEL_DOWNLOAD", "").strip() in {"1", "true", "yes"}:
        logger.info("已跳过模型下载（SKIP_MODEL_DOWNLOAD=1）")
        return 0

    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        logger.warning("未安装 huggingface_hub，跳过模型下载")
        return 0

    for repo_id, label in MODELS:
        try:
            logger.info("正在下载 %s（%s）", repo_id, label)
            snapshot_download(repo_id=repo_id)
            logger.info("模型 %s 就绪", repo_id)
        except Exception as exc:  # noqa: BLE001 - 下载失败不阻塞启动
            logger.warning("模型 %s 下载失败：%s（系统将降级运行）", repo_id, exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
