"""Embedding 提供者：本地模型 / OpenAI 兼容接口 / 纯离线哈希向量。

设计要点：
- 所有 provider 都**懒加载**，模块 import 阶段不会发起任何网络请求；
- :func:`get_embedding_provider` 返回进程内单例；
- 当配置的 provider（local / openai）不可用时，自动降级到
  :class:`HashingEmbeddingProvider` 并记录 warning，保证系统永远可用。
"""
from __future__ import annotations

import hashlib
import math
import threading
from typing import Protocol, runtime_checkable

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: 向量维度（与 Chunk.embedding 的 Vector(512) 保持一致）
EMBED_DIM = settings.embedding_dim


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Embedding 提供者协议。"""

    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]:
        """批量向量化，返回与输入等长的向量列表。"""
        ...


def fit_dim(vec: list[float], dim: int) -> list[float]:
    """截断/补零到 ``dim`` 维并做 L2 归一化。

    全零向量返回 ``dim`` 维单位基向量 ``[1, 0, 0, ...]``（避免除零）。
    """
    if dim <= 0:
        raise ValueError("dim 必须为正整数")

    values = list(vec or [])
    if len(values) > dim:
        values = values[:dim]
    elif len(values) < dim:
        values = values + [0.0] * (dim - len(values))

    norm = math.sqrt(sum(v * v for v in values))
    if norm <= 0.0:
        return [1.0] + [0.0] * (dim - 1)
    return [v / norm for v in values]


class HashingEmbeddingProvider:
    """纯离线哈希向量：jieba 词 + 字符 2-gram，稳定映射到 ``dim`` 维。

    使用 ``hashlib.blake2b`` 做稳定哈希（而非内置 ``hash()``），
    保证跨进程、跨机器的向量完全一致，因此可以直接入库并被其它进程检索。
    """

    name = "hashing"

    def __init__(self, dim: int | None = None) -> None:
        self.dim = int(dim or settings.embedding_dim)

    # ------------------------------------------------------------------
    @staticmethod
    def _hash_index(token: str, dim: int) -> int:
        """把 token 稳定映射到 [0, dim) 的下标。"""
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") % dim

    def _tokens(self, text: str) -> list[str]:
        """提取用于哈希的特征：jieba 词 + 字符 2-gram。"""
        from app.services.rag.chunking import tokenize_text

        cleaned = (text or "").strip()
        if not cleaned:
            return []

        features: list[str] = []
        for word in tokenize_text(cleaned):
            if word:
                features.append(word)

        compact = "".join(cleaned.split())
        for i in range(len(compact) - 1):
            features.append(compact[i : i + 2])
        return features

    def embed(self, texts: list[str]) -> list[list[float]]:
        """对文本列表生成归一化的哈希向量。"""
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for token in self._tokens(text):
                vec[self._hash_index(token, self.dim)] += 1.0
            vectors.append(fit_dim(vec, self.dim))
        return vectors


class LocalEmbeddingProvider:
    """本地 sentence-transformers 嵌入模型（模型缓存到 ``settings.models_dir``）。"""

    name = "local"

    def __init__(self, model_name: str | None = None, dim: int | None = None) -> None:
        self.dim = int(dim or settings.embedding_dim)
        self.model_name = model_name or settings.embedding_model
        self._model = None
        self._lock = threading.Lock()

    def _ensure_model(self):
        """懒加载 SentenceTransformer；失败时抛 RuntimeError 供上层降级。"""
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from sentence_transformers import SentenceTransformer
            except Exception as exc:  # pragma: no cover - 依赖缺失路径
                raise RuntimeError(f"sentence-transformers 不可用: {exc}") from exc
            try:
                try:
                    # 优先使用本地缓存，避免每次启动都访问 HuggingFace（国内镜像易被限流）
                    self._model = SentenceTransformer(
                        self.model_name,
                        local_files_only=True,
                    )
                except TypeError:
                    self._model = SentenceTransformer(self.model_name)
            except Exception as exc:  # pragma: no cover - 模型下载失败路径
                try:
                    self._model = SentenceTransformer(self.model_name)
                except Exception as inner:
                    raise RuntimeError(
                        f"加载本地 embedding 模型失败({self.model_name}): {inner}"
                    ) from inner
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        """使用本地模型批量编码，返回归一化向量。"""
        if not texts:
            return []
        model = self._ensure_model()
        raw = model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return [fit_dim([float(x) for x in row], self.dim) for row in raw]


class OpenAICompatibleEmbeddingProvider:
    """任意 OpenAI 兼容的 ``/embeddings`` 接口（SiliconFlow / DashScope / Ollama）。"""

    name = "openai"

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        dim: int | None = None,
    ) -> None:
        self.dim = int(dim or settings.embedding_dim)
        self.base_url = (base_url if base_url is not None else settings.embedding_api_base) or ""
        self.api_key = api_key if api_key is not None else settings.embedding_api_key
        self.model = model or settings.embedding_model
        self._client = None
        self._lock = threading.Lock()

    def _ensure_client(self):
        """懒加载 openai 客户端；失败时抛 RuntimeError。"""
        if self._client is not None:
            return self._client
        with self._lock:
            if self._client is not None:
                return self._client
            try:
                from openai import OpenAI
            except Exception as exc:  # pragma: no cover
                raise RuntimeError(f"openai SDK 不可用: {exc}") from exc
            try:
                self._client = OpenAI(
                    base_url=self.base_url or None,
                    api_key=self.api_key or "not-needed",
                )
            except Exception as exc:  # pragma: no cover
                raise RuntimeError(f"初始化 openai 客户端失败: {exc}") from exc
        return self._client

    def embed(self, texts: list[str]) -> list[list[float]]:
        """调用 ``/embeddings`` 接口批量向量化。"""
        if not texts:
            return []
        client = self._ensure_client()
        response = client.embeddings.create(model=self.model, input=list(texts))
        data = getattr(response, "data", None) or []
        rows = []
        for item in data:
            if isinstance(item, dict):
                rows.append([float(x) for x in item.get("embedding", [])])
            else:
                rows.append([float(x) for x in getattr(item, "embedding", [])])
        return [fit_dim(row, self.dim) for row in rows]


#: 进程内单例缓存
_provider_lock = threading.Lock()
_provider: EmbeddingProvider | None = None


def get_embedding_provider() -> EmbeddingProvider:
    """按 ``settings.embedding_provider`` 返回 local / openai / hashing 实现。

    结果在进程内缓存（单例）。当配置的 provider 不可用（依赖缺失、模型无法下载、
    网络错误等）时，自动降级为 :class:`HashingEmbeddingProvider` 并记录 warning，
    保证系统不会因为模型缺失而不可用；降级后的 ``provider.name`` 为 ``"hashing"``。
    """
    global _provider
    if _provider is not None:
        return _provider

    with _provider_lock:
        if _provider is not None:
            return _provider

        kind = (settings.embedding_provider or "hashing").strip().lower()
        provider: EmbeddingProvider
        try:
            if kind == "local":
                candidate = LocalEmbeddingProvider()
                candidate._ensure_model()
                provider = candidate
            elif kind == "openai":
                if not settings.embedding_api_base:
                    raise RuntimeError("未配置 EMBEDDING_API_BASE")
                candidate = OpenAICompatibleEmbeddingProvider()
                candidate._ensure_client()
                provider = candidate
            else:
                provider = HashingEmbeddingProvider()
        except Exception as exc:  # pragma: no cover - 构造期失败
            logger.warning("embedding provider 初始化失败(%s): %s，降级为 hashing", kind, exc)
            provider = HashingEmbeddingProvider()

        _provider = provider
        return _provider


def reset_embedding_provider() -> None:
    """清空进程内缓存的 provider（主要供测试与配置热更新使用）。"""
    global _provider
    with _provider_lock:
        _provider = None
