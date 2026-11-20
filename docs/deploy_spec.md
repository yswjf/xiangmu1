# 部署与文档编写规格（给部署 agent）

项目根目录：`C:/Users/yangf/mfg-qc-rag`。制造业智能质检系统（FastAPI + PostgreSQL/pgvector + Celery/Redis + DeepSeek + 本地 BGE embedding），需 docker compose 本地跑通。

提示：写文件时若报 JSON 解析错误，把内容拆成多次写入（每次约 1.5KB），优先使用单引号。不要创建本任务之外的文件。

先读 `backend/app/core/config.py`（环境变量名以它为准）、`backend/app/db/models.py`、`backend/app/services/ingest.py`、`docs/contracts.md`。

## 要创建的文件

```
backend/requirements.txt
backend/requirements-ml.txt
backend/Dockerfile
backend/.dockerignore
backend/scripts/download_models.py
docker-compose.yml
.env.example
Makefile
.gitignore
README.md
scripts/smoke_test.sh
```

## 要求

requirements.txt 每行一个包：fastapi, uvicorn[standard], sqlalchemy>=2.0, psycopg[binary]>=3.1, pgvector>=0.2.5, pydantic>=2.6, pydantic-settings>=2.2, PyJWT>=2.8, passlib[bcrypt]>=1.7, bcrypt<4.1, python-multipart, celery>=5.3, redis>=5.0, openai>=1.30, jieba>=0.42, numpy>=1.26, httpx, pypdf>=4.0, python-docx>=1.1, pytest, pytest-asyncio。

requirements-ml.txt 第一行 extra-index-url 指向 https://download.pytorch.org/whl/cpu，然后 torch==2.5.1+cpu 与 sentence-transformers>=3.0。

Dockerfile 多阶段：基础镜像 python:3.12-slim。builder 阶段装 gcc 与 libpq-dev，装 requirements.txt，按构建参数 INSTALL_ML（默认 1）决定是否装 requirements-ml.txt。runtime 阶段装 libpq5 与 curl，复制 venv 与代码，非 root 用户 appuser，环境变量 PYTHONPATH=/app、PYTHONUNBUFFERED=1、HF_ENDPOINT=https://hf-mirror.com、HF_HOME=/models/hf、SENTENCE_TRANSFORMERS_HOME=/models/st，EXPOSE 8000，CMD 为 uvicorn app.main:app --host 0.0.0.0 --port 8000。清理缓存。

backend/scripts/download_models.py：用 huggingface_hub.snapshot_download 下载 BAAI/bge-small-zh-v1.5 与 BAAI/bge-reranker-base 到 settings.models_dir，失败只告警并正常退出，支持环境变量 SKIP_MODEL_DOWNLOAD=1 跳过。

docker-compose.yml：服务 db（镜像 ${IMAGE_PREFIX:-}pgvector/pgvector:pg16，POSTGRES_USER/PASSWORD/DB 均为 mfgqc，pgdata 卷，pg_isready 健康检查）、redis（${IMAGE_PREFIX:-}redis:7-alpine，挂卷，redis-cli ping 健康检查）、api（build backend，参数 IMAGE_PREFIX 与 INSTALL_ML，depends_on db 与 redis healthy，端口 8000:8000，挂载 ./data 到 /data 与 models 卷到 /models，command 先跑 download_models 再启动 uvicorn）、worker（同镜像，command 为 celery -A app.workers.celery_app.celery_app worker --loglevel=info，同样挂载 data 与 models 卷，depends_on db 与 redis healthy）。所有服务 restart: unless-stopped。注释说明 IMAGE_PREFIX 用于国内镜像加速（例如 docker.m.daocloud.io/）。

.env.example：列出 config.py 全部配置项示例，含 DEEPSEEK_API_KEY（留空走 mock 演示模式）、DEEPSEEK_BASE_URL、LLM_MODEL、EMBEDDING_PROVIDER、EMBEDDING_MODEL、HF_ENDPOINT、POSTGRES_*、REDIS_URL、JWT_SECRET、BOOTSTRAP_ADMIN_*、IMAGE_PREFIX。

Makefile：目标 up（docker compose up -d --build）、down、logs、test（docker compose exec api pytest -q）、smoke（bash scripts/smoke_test.sh）、clean（down -v）。缩进用真实制表符。

scripts/smoke_test.sh：bash 加 curl 冒烟测试，set -euo pipefail；步骤为 health、登录取 token、列知识库、发起问答、创建检验批次并查 SPC、生成报告；每步打印 PASS 或 FAIL，最后汇总并以非零退出码表示失败。JSON 解析用 python3 或 grep 均可。

README.md：中文，面向使用者与面试官。包含：项目简介、核心功能清单、系统架构 Mermaid 图、技术选型表、目录结构树、快速开始（Docker 一键启动、IMAGE_PREFIX 镜像加速、默认账号 admin 与 admin12345、访问地址、常见问题：Docker Hub 拉不动、模型下载慢、没有 DeepSeek API key 怎么办）、配置项说明表、API 一览表、RAG 设计说明（分块策略、混合召回与 RRF 融合、可选 rerank、引用溯源、幻觉抑制、评测指标定义）、质量业务说明（公差判定、SPC 判异规则、CPK 判读、8D 流程）、测试与评测运行方式、可写进简历的项目描述（3 条 bullet，含技术栈，指标留占位说明不要编造）、常见面试问题与回答要点（为什么用 pgvector、混合检索为何优于纯向量、如何防幻觉、为什么 RRF、embedding 选型、扩展方向）。

## 约束
- 只创建上面列出的文件，不改 backend 下已有代码。
- YAML 与 JSON 语法正确；Makefile 用制表符。
- 自检：`bash -n scripts/smoke_test.sh`；compose 文件若有 python yaml 模块则用 yaml.safe_load 校验。

完成后用不超过 20 行总结产出与部署注意事项。
