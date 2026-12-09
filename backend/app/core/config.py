"""应用配置：全部通过环境变量 / .env 注入，禁止硬编码密钥。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # backend/
REPO_DIR = BASE_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_DIR / ".env", BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------- 基础 ----------
    app_name: str = "制造业智能质检与质量报告系统"
    app_env: str = Field(default="dev", alias="APP_ENV")
    debug: bool = False
    api_prefix: str = "/api/v1"
    cors_origins: str = "*"

    # ---------- 数据层 ----------
    postgres_user: str = "mfgqc"
    postgres_password: str = "mfgqc"
    postgres_db: str = "mfgqc"
    postgres_host: str = "db"
    postgres_port: int = 5432
    database_url: str = ""  # 留空则按上面的分项拼接

    redis_url: str = "redis://redis:6379/0"
    celery_broker_url: str = ""
    celery_result_backend: str = ""

    # ---------- 认证 ----------
    jwt_secret: str = "please-change-this-jwt-secret-to-a-random-32-bytes-plus-string"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 12
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = "admin12345"

    # ---------- 大模型（OpenAI 兼容协议） ----------
    # 统一的 LLM_* 配置项；兼容旧的 DEEPSEEK_* 命名（后者作为回退）。
    # 已验证可用的接入方：
    #   阿里云百炼 / 通义千问：
    #     LLM_API_KEY=sk-...
    #     LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
    #     LLM_MODEL=qwen-plus
    #   DeepSeek：
    #     LLM_BASE_URL=https://api.deepseek.com
    #     LLM_MODEL=deepseek-chat
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "qwen-plus"
    llm_reasoner_model: str = "deepseek-reasoner"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 2048
    llm_timeout: float = 60.0
    llm_max_retries: int = 2
    # 供 LLM 内部调用时区分"演示模式"（无 key 时的降级提示词）
    llm_mock_enabled: bool = True
    # 旧命名，保留兼容（LLM_* 为空时回退到这两个）
    deepseek_api_key: str = ""
    deepseek_base_url: str = ""

    # ---------- 向量 / Embedding ----------
    # local: 本地 sentence-transformers（BAAI/bge-small-zh-v1.5）
    # openai: 任意 OpenAI 兼容 embedding 接口（SiliconFlow / DashScope / Ollama）
    # hashing: 纯离线字符 n-gram 哈希向量（无模型依赖的降级方案）
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_dim: int = 512
    embedding_batch_size: int = 16
    embedding_api_base: str = ""
    embedding_api_key: str = ""
    hf_endpoint: str = "https://hf-mirror.com"
    models_dir: str = "/models"

    # ---------- 检索 ----------
    chunk_size: int = 600
    chunk_overlap: int = 100
    retrieval_top_k: int = 20
    rerank_top_k: int = 6
    rerank_candidate_k: int = 12  # 送入重排的候选片段数（CPU 上重排较慢，需要限量）
    context_top_k: int = 10
    rerank_enabled: bool = True
    rerank_model: str = "BAAI/bge-reranker-base"
    rrf_k: int = 60
    # 关键词召回的最低命中词数（过滤只命中一个高频虚词的噪声片段）
    keyword_min_match: int = 2
    # 稠密召回的最低相似度（低于该值视为不相关，丢弃）
    dense_min_similarity: float = 0.3
    # 稠密检索使用的查询前缀（BGE 系列官方推荐，提升检索召回质量）
    bge_query_prefix: str = "为这个句子生成表示以用于检索相关文章："

    # ---------- 智能体 ----------
    agent_enabled: bool = True  # 关闭后退回原始单轮检索问答链路
    agent_max_rounds: int = 2  # 检索充分性自检不通过时的最大补充检索轮数
    agent_max_sub_questions: int = 3  # 单个问题最多拆成几个子问题
    agent_fast_path: bool = True  # 单子问题且依据充分时跳过汇总调用
    agent_sufficiency_fast_gate: bool = True  # 片段足够时跳过自检的模型调用
    agent_sufficient_min_chunks: int = 3  # 每个子问题至少这么多片段即视为依据充分

    # ---------- 缓存 ----------
    cache_ttl: int = 600

    # ---------- 路径 ----------
    data_dir: str = "/data"
    upload_dir: str = "/data/uploads"
    web_dir: str = str(BASE_DIR / "web")

    @property
    def resolved_llm_api_key(self) -> str:
        """返回实际生效的大模型 API Key。

        优先使用统一的 ``LLM_API_KEY``，为空时回退到旧命名 ``DEEPSEEK_API_KEY``。

        :return: API Key 字符串，未配置时为空串
        """
        return self.llm_api_key.strip() or self.deepseek_api_key.strip()

    @property
    def resolved_llm_base_url(self) -> str:
        """返回实际生效的大模型 Base URL（OpenAI 兼容协议根地址）。

        优先使用 ``LLM_BASE_URL``，为空时回退到 ``DEEPSEEK_BASE_URL``。

        :return: Base URL（不含结尾斜杠）
        """
        raw = self.llm_base_url.strip() or self.deepseek_base_url.strip()
        return raw.rstrip('/') or 'https://api.deepseek.com'

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url:
            return self.database_url
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url

    @property
    def result_backend(self) -> str:
        return self.celery_result_backend or self.redis_url

    @property
    def cors_origin_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
