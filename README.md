# 基于 RAG 与 DeepSeek 大模型的制造业智能质检与质量报告系统

面向离散制造（机加工 / 汽车零部件）场景的质量工程辅助系统：把企业的检验规范、工艺规程、缺陷手册与体系文件沉淀为可检索、可溯源的知识库，结合 DeepSeek 大模型输出带条款引用的质检结论、缺陷根因分析与 8D/CAPA 质量报告，同时用 SPC 统计为结论提供硬数据支撑。

适合作为 AI 应用工程加制造业业务方向的简历项目：包含完整的检索增强生成链路、统计过程控制算法、异步任务管道、Docker 一键部署与可量化评测体系。

## 核心能力

| 能力 | 说明 |
| --- | --- |
| 知识库与混合检索 | 文档上传即自动切块、向量化、索引；稠密向量与全文关键词双路召回，RRF 融合，可选 cross-encoder 重排 |
| 智能质检问答 | 以资深 SQE 角色作答，结论均带 S1 条款级引用，检索无依据时明确拒答，抑制幻觉 |
| 问答智能体 | LangGraph 编排：问题改写消歧 → 子问题拆分 → 逐问题检索 → 依据充分性自检（不足自动补检索）→ 逐子问题作答 → 汇总，多轮追问自动补全上下文 |
| 检验数据管理 | 检验批次录入、CSV 导入、公差自动判定（边界值合格）、不良类型归类 |
| 统计过程控制 | X-bar 控制图判异、超差统计、CP 与 CPK、PPM 过程能力计算并给出模型解读 |
| 缺陷根因分析 | RAG 检索判定与处置条款，生成 5Why 链路、鱼骨图（人机料法环测）与 CAPA 措施清单 |
| 质量报告生成 | 8D、SPC、检验汇总、CAPA 四类报告，结构化章节加 Markdown 加 Word 导出，数字由代码计算、模型只做解释 |
| RAG 评测看板 | 内置评测集，一键输出 Hit@K、Recall@K、MRR、关键词覆盖率、平均耗时等指标与逐条明细 |
| 不合格品闭环 | 不合格品单状态机（开立 → 隔离 → 评审 → 处置决策 → 验证 → 关闭），AI 处置评估给出严重度/遏制措施/处置方案与条款引用，影响范围分析算出建议隔离件数 |
| 主动预警 | 五条统计规则引擎扫描 CPK 不足、合格率突降、控制图判异、不良集中、连续超差，按特性去重控噪，AI 解读可一键转不合格品单 |
| 知识闭环 | 已关闭的不合格品单一键沉淀为案例知识条目并建向量索引（sha256 + 相似度双重去重），问答点赞点踩可转评测用例 |
| 回归门禁 | 评测同时跑「原始链路 vs 智能体」两条链路做对照，8 条硬门禁（数值接地性 ≥0.95 等）自动给红绿结论 |
| 前端实测 | 用 CDP 真实驱动 Edge 无头浏览器跑登录/评测/阈值编辑/导入四条路径，收集控制台报错并截图存档（`scripts/ui_check.mjs`） |
| 真实数据导入 | 企业自有 CSV 表头自动映射、脏数据清洗、逐行导入报告；命令行与接口双入口 |
| 阈值配置化 | 告警规则阈值可存库覆盖，运营在界面直接改，保存后对新扫描立即生效 |
| 工程质量 | JWT 认证、角色权限、操作审计日志、Celery 异步索引、Redis 缓存、全链路结构化日志 |

## 交付材料

| 文档 | 用途 | 适合谁看 |
| --- | --- | --- |
| [docs/contracts.md](docs/contracts.md) | 内部模块契约：服务层函数签名与 HTTP 接口清单 | 开发者 |
| [docs/deploy_spec.md](docs/deploy_spec.md) | 部署规格说明 | 运维 |
| [docs/kb_content_spec.md](docs/kb_content_spec.md) | 知识库语料编写规范 | 知识库维护者 |

推荐阅读顺序：本文「核心能力」→「系统架构」与「RAG 设计说明」→ 按 [快速开始](#快速开始) 把系统跑起来。

## 系统架构

```mermaid
flowchart LR
    U[浏览器 SPA] -->|REST / SSE| API[FastAPI 应用]
    API --> DB[(PostgreSQL + pgvector)]
    API --> R[(Redis)]
    API -->|异步任务| W[Celery Worker]
    W --> DB
    W --> R
    API --> E[本地 BGE 向量模型]
    API --> L[DeepSeek 大模型]
    subgraph 检索链路
        C[文档解析与切块] --> V[向量化] --> DB
        Q[问题] --> D[稠密召回] --> RRF[RRF 融合] --> R1[可选重排] --> CTX[上下文组装]
        Q --> K[关键词召回] --> RRF
    end
    API --> 检索链路
    检索链路 --> L
```

关键链路：上传文档 → 解析（md/txt/csv/pdf/docx）→ 按标题层级切块 → jieba 分词写 tsvector 与 BGE 向量写 pgvector → 提问时双路召回 → RRF 融合 → cross-encoder 重排 → 组装带 S 编号的上下文 → DeepSeek 生成带引用的答案 → 引用与答案落库可溯源。

## 技术选型

| 层次 | 选型 | 选型理由 |
| --- | --- | --- |
| 后端框架 | FastAPI + Pydantic v2 | 类型化契约、自动生成 OpenAPI 文档、原生 async 与 SSE |
| 业务服务 | SQLAlchemy 2.0 ORM | 同步清晰、可控事务，便于复杂统计查询 |
| 存储 | PostgreSQL 16 + pgvector | 业务数据与向量同库，减少组件数量；支持 HNSW 索引与余弦检索 |
| 全文检索 | PostgreSQL tsvector + jieba | 中文分词后落 tsvector，零额外依赖实现关键词召回 |
| 异步任务 | Celery + Redis | 文档解析与向量化耗时较长，异步化避免阻塞请求 |
| 向量模型 | BAAI/bge-small-zh-v1.5（本地） | 中文语义检索效果好，CPU 可跑，512 维体积小 |
| 重排模型 | BAAI/bge-reranker-base（可选） | 交叉编码器精排，显著提升 Top-K 命中率 |
| 大模型 | DeepSeek（OpenAI 兼容） | 成本低、推理稳定；接口协议通用，可平滑切到本地模型 |
| 前端 | 原生 ES Module + 手写 SVG 图表 | 零构建、零 CDN 依赖，容器内直接静态托管 |
| 部署 | Docker Compose | db、redis、api、worker 四服务一键拉起 |

## 目录结构

```text
mfg-qc-rag/
├── backend/
│   ├── app/
│   │   ├── api/v1/          # 路由层：认证、知识库、文档、问答、检验、质量、报告、评测、看板、健康
│   │   ├── core/            # 配置、日志、鉴权
│   │   ├── db/              # 会话与 ORM 模型
│   │   ├── schemas/         # Pydantic 契约
│   │   ├── services/
│   │   │   ├── rag/         # 切块、向量化、混合检索、提示词、问答流水线
│   │   │   ├── quality/     # SPC 统计、根因分析、报告渲染与导出
│   │   │   ├── doc_parser.py
│   │   │   ├── ingest.py
│   │   │   └── evaluation.py
│   │   ├── workers/         # Celery 应用与任务
│   │   └── main.py          # 应用入口
│   ├── scripts/             # seed.py、download_models.py
│   └── tests/               # 单元测试
├── web/                     # 零构建前端（index.html + css + js）
│   ├── js/config.js         # 运行时 API 基址配置（前后端解耦）
│   ├── Dockerfile           # 前端独立部署镜像（nginx 静态托管）
│   └── nginx.conf           # 静态托管 + /api 反向代理（含 SSE 配置）
├── data/
│   ├── knowledge_base/      # 示例规范语料（含 index.json 元数据）
│   └── samples/             # 检验样例、SPC 样例、评测用例
├── scripts/smoke_test.sh    # 接口冒烟测试
├── docker-compose.yml
└── Makefile
```

## 数据库迁移与 CI

**迁移**：项目早期用 `Base.metadata.create_all` 建表，存量库的新增列靠 `init_db()` 里的幂等 `ALTER TABLE` 兜底；现在已引入 [Alembic](https://alembic.sqlalchemy.org)，把当前结构固化为基线版本 `0001_baseline`。

```bash
# 存量库：打上基线标记（不改数据）
docker compose exec -T api alembic stamp head

# 新库：按迁移建表
docker compose exec -T api alembic upgrade head

# 后续改表：生成并执行迁移
docker compose exec -T api alembic revision --autogenerate -m "描述"
```

**CI**：`.github/workflows/ci.yml` 在每次 push / PR 上执行 ruff 代码检查、pytest 单元测试与覆盖率门槛（全局 ≥ 40%，核心算法模块 spc / alerts / impact / chunking ≥ 85%），并起一个 pgvector 服务作为依赖。

```bash
# 本地跑一遍同样的检查
cd backend
ruff check app tests scripts
pytest -q --cov=app --cov-report=term-missing --cov-fail-under=60
```

## 快速开始

### 环境要求

- Docker 24+ 与 Docker Compose v2
- 建议至少 8GB 可用内存（向量模型与推理模型常驻内存）
- 首次启动需要下载约 400MB 的 BGE 向量模型（可通过镜像加速或预热镜像跳过）

### 一键启动

```bash
cp .env.example .env
# 可选：填入 DeepSeek API Key，不填也能跑通全流程（进入演示模式）
echo "DEEPSEEK_API_KEY=sk-xxxxxxxx" >> .env

# 国内网络拉不动镜像时，打开 .env 里的 IMAGE_PREFIX
# IMAGE_PREFIX=docker.m.daocloud.io/

docker compose up -d --build
docker compose ps          # 等待 db、redis 健康、api 启动
docker compose exec api python scripts/seed.py --all   # 导入知识库与演示数据
```

打开 http://localhost:8000 ，使用默认账号登录：用户名 `admin`，密码 `admin12345`。

### 前端独立部署（前后端解耦）

前端是纯静态资源（原生 ES Module，无构建），默认由 API 容器在 `/` 路径下托管；也可以拆出来单独部署：

```bash
docker compose up -d web       # 只起前端（nginx 静态托管 + /api 反向代理到 api 容器）
docker compose --profile full up -d   # 或与后端一起起
```

- 前端入口：http://localhost:8080（端口用 `WEB_PORT` 覆盖）
- `/api/` 由 nginx 反代到 `api:8000`，**不需要后端放开 CORS**，SSE（`/chat/stream`）已关闭代理缓冲
- 若把前端放到别的域名/端口，改 `web/js/config.js` 里的 `apiBase`（或 `index.html` 里的 `<meta name="api-base">`），此时后端需放开 `CORS_ORIGINS`
- `web/Dockerfile` + `web/nginx.conf` 可直接复用到任意静态托管环境
- 前端自检脚本支持指定地址：`BASE_URL=http://127.0.0.1:8080/ node scripts/ui_check.mjs`

### 常用命令

```bash
make up       # 构建并启动
make logs     # 查看日志
make seed     # 导入知识库、评测用例、演示检验数据
make test     # 运行单元测试
make eval     # 执行一次 RAG 评测并打印指标
make smoke    # 接口冒烟测试
make web-up   # 只启动独立前端（8080）
make web-down # 停止独立前端
make down     # 停止
make clean    # 停止并清空数据卷
```

### 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| 拉镜像超时 | 设置 `IMAGE_PREFIX=docker.m.daocloud.io/` 或 `dockerproxy.net/`；也可在 Docker Desktop 配置 registry mirror |
| 首次启动很慢 | 需要下载 BGE 模型；可设置 `SKIP_MODEL_DOWNLOAD=1` 跳过，此时向量走离线哈希降级方案，检索仍可用 |
| 镜像太大 | 构建时传 `INSTALL_ML=0` 跳过 torch 与 sentence-transformers 安装 |
| 回答是演示提示 | 未配置 `DEEPSEEK_API_KEY`，检索、统计、报告等链路照常工作，只是模型回答被降级 |
| 端口冲突 | 修改 `.env` 里的 `API_PORT` 与 `POSTGRES_PORT` |

## 配置项

所有配置通过环境变量注入，见 `.env.example` 与 `backend/app/core/config.py`。常用项：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 空 | 大模型密钥，留空进入演示模式 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容端点，可换成任意兼容服务 |
| `LLM_MODEL` | `deepseek-chat` | 对话模型；思考型场景可换 `deepseek-reasoner` |
| `EMBEDDING_PROVIDER` | `local` | `local` 本地模型、`openai` 兼容接口、`hashing` 纯离线降级 |
| `EMBEDDING_MODEL` | `BAAI/bge-small-zh-v1.5` | 向量模型名 |
| `EMBEDDING_DIM` | `512` | 向量维度，需与模型一致 |
| `HF_ENDPOINT` | `https://hf-mirror.com` | HuggingFace 镜像地址，模型下载加速 |
| `RERANK_ENABLED` | `true` | 是否启用 cross-encoder 重排 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `600` / `100` | 切块字符数与重叠字符数 |
| `RETRIEVAL_TOP_K` / `RERANK_TOP_K` / `CONTEXT_TOP_K` | `20` / `6` / `6` | 召回、融合后、送入模型的片段数量 |
| `RRF_K` | `60` | RRF 融合平滑常数 |
| `JWT_SECRET` | 占位值 | 生产必须替换 |

## API 一览

前缀 `/api/v1`，除认证与健康检查外都需要 `Authorization: Bearer <token>`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/auth/register` `/auth/login` | 注册与登录 |
| GET | `/auth/me` | 当前用户 |
| GET POST | `/knowledge-bases` | 知识库列表与新建 |
| GET DELETE | `/knowledge-bases/{id}` | 知识库详情与删除 |
| GET | `/knowledge-bases/{id}/documents` | 知识库下的文档 |
| POST | `/documents` | 上传文档（multipart） |
| POST | `/documents/text` | 以纯文本新增文档 |
| GET | `/documents` | 文档列表（可按 kb_id 与 status 过滤） |
| GET | `/documents/{id}` `/documents/{id}/chunks` `/documents/{id}/status` | 文档详情、分块预览、索引状态 |
| POST | `/documents/{id}/reindex` | 重建索引 |
| DELETE | `/documents/{id}` | 删除文档 |
| POST | `/chat` | 同步问答，返回答案与引用 |
| POST | `/chat/stream` | SSE 流式问答（citations、delta、done） |
| GET | `/conversations` `/conversations/{id}/messages` | 会话与消息历史 |
| POST | `/inspections` | 新建检验批次并自动判定 |
| POST | `/inspections/import` | 导入 CSV 检验数据（支持企业自有表头与脏数据清洗），返回逐行导入报告 |
| GET | `/inspections` `/inspections/{id}` | 检验批次列表与详情 |
| GET | `/inspections/{id}/summary` `/inspections/{id}/spc` | 合格率汇总与 SPC 分析 |
| POST | `/quality/defect-analysis` | 缺陷根因分析（5Why + 鱼骨图 + CAPA） |
| POST | `/reports` | 生成质量报告（8D、SPC、inspection、capa） |
| GET | `/reports` `/reports/{id}` | 报告列表与详情 |
| GET | `/reports/{id}/export?format=md\|docx` | 导出 Markdown 或 Word |
| GET POST | `/eval/cases` | 评测用例管理 |
| POST | `/eval/run` | 执行评测，支持 `chains` 同时跑 legacy 与 agent 两条链路并给出回归门禁结论 |
| GET POST | `/ncrs` | 不合格品单列表与开立 |
| GET | `/ncrs/{id}` | 不合格品单详情（含流转事件与可执行动作） |
| POST | `/ncrs/{id}/transitions` | 状态流转（非法流转返回 409） |
| POST | `/ncrs/{id}/assessment` | AI 处置评估（严重度/遏制/处置方案 + 引用） |
| GET | `/ncrs/{id}/impact` | 影响范围分析（同批次/同产线/同特性 + 隔离建议） |
| POST | `/ncrs/{id}/report` | 生成关联 8D 报告 |
| GET | `/alerts` | 质量预警列表 |
| GET | `/alerts/summary` `/alerts/rules` | 预警统计、生效规则阈值与库内覆盖记录 |
| POST | `/alerts/scan` | 手动扫描检验数据生成预警 |
| POST | `/alerts/{id}/interpret` | AI 解读预警 |
| POST | `/alerts/{id}/acknowledge` `/close` | 确认或关闭预警 |
| POST | `/alerts/{id}/to-ncr` | 由预警开立不合格品单 |
| GET POST | `/loop/publications` `/loop/publish` | 知识沉淀记录与把质量事件沉淀为知识条目 |
| GET POST | `/loop/feedback` | 问答反馈 |
| POST | `/loop/feedback/{id}/to-eval-case` | 反馈转评测用例 |
| PUT | `/alerts/rules/{rule}` | 覆盖某条预警规则的阈值（质量主管权限） |
| GET | `/dashboard/overview` | 仪表盘汇总数据 |
| GET | `/health` | 健康检查（数据库、队列、模型状态） |

## 智能体设计说明（问答链路）

问答链路在检索增强之上加了一层 LangGraph 状态机，解决"检索到了但答非所问"的问题：

```mermaid
flowchart LR
    A[用户问题 + 历史对话] --> B[规划：改写消歧 + 子问题拆分]
    B --> C[每个子问题独立检索]
    C --> D[依据充分性自检]
    D -->|不足且未超轮次| C
    D -->|充分| E[组装上下文 统一编号 S1..Sn]
    E --> F[逐子问题作答 每段带引用]
    F --> G[汇总：逐子问题成段 依据不足的显式声明]
```

- **状态机只在后端维护**，前端不复制流程；
- **每个子问题只喂自己的片段**，物理阻断跨子问题串味；**每个子问题至少保留 1 条片段**，不会被别的子问题挤掉；
- **检索层加固**：符号归一（φ→直径）、数值 token 保留（50.026 不再被丢弃）、中文停用词表、关键词最低命中词数、稠密最低相似度 0.3、BGE 查询前缀，上下文从 6 条扩到 10 条；
- **多轮**：会话级知识库作用域回填；历史消息写入显式时间戳，保证顺序；
- **可退回**：`AGENT_ENABLED=false` 退回原始单轮检索问答链路。

实测（25 条评测用例，按 13 个功能类别均分、覆盖事实型/口语型/多部件型/边界型/多轮型五种问法）：Hit@20 **100%**、Recall **94%**、要点召回率 **89.3%**、子问题覆盖率 **100%**、引用标注有效率 **100%**；按问法看，口语型、边界型、多轮型的要点召回率均为 100%，事实型与多部件型为 83.3%。评测看板按问法分组展示这些指标，能直接看出哪种问法是弱项。

## RAG 设计说明

### 1. 切块策略

按 Markdown 标题层级切分，维护标题路径（形如 `3 检验要求 > 3.2 极限偏差判定规则`），同节内容超长时按字符窗口滑动切分并保留 100 字符重叠。标题路径会随分块入库，检索时作为引用定位信息展示，避免出现无法回溯的碎片。

### 2. 混合召回

- **稠密召回**：BGE 小模型编码后用 pgvector 余弦距离检索（`<=>`），语义相近但用词不同的查询命中率高。
- **关键词召回**：jieba 分词后写 `tsvector`，查询用 `to_tsquery` 以 OR 语义召回，标准号、条款号、缺陷代码这类专有名词必命中。
- **RRF 融合**：两路排名按 `score = sum(1 / (k + rank))`（k 默认 60）融合，不需要对两路分数做归一化，天然规避量纲差异。
- **交叉编码器重排**：可选阶段，用 `bge-reranker-base` 对融合后的候选精排，模型不可用时自动跳过并保持融合顺序。

### 3. 引用溯源与防幻觉

- 上下文按 `[S1] [S2]` 编号注入提示词，模型输出的每条依据都要标注编号；
- 前端把引用渲染成可展开的溯源面板，展示文档名、文档编号、章节、页码与原文片段；
- 提示词明确要求：不得编造标准编号与数值，检索不到依据时必须写明并给出核查建议；
- 统计数字（合格率、CPK、不良分布）全部由代码计算后注入，模型只负责解释，杜绝模型编造数字。

### 4. 评测指标

| 指标 | 含义 | 最近一次实测 |
| --- | --- | --- |
| Hit@K | Top-K 召回中是否至少命中一份期望文档 | 1.0（K=20） |
| Recall@K | 期望文档被召回的比例（按文档去重，取值 0 到 1） | 0.940 |
| MRR | 首个正确结果的倒数排名，越接近 1 越好 | 0.8115 |
| 关键词覆盖率 | 期望答案要点在召回片段中的覆盖比例 | 0.780 |
| 引用标注有效率 | 回答是否用 [Sn] 标注了检索到的片段 | 1.0 |
| 引用编号有效率 | 回答中的引用编号指向真实召回结果的比例 | 1.0 |
| 依据不足提示率 | 回答中主动声明知识库依据不足的比例（属于期望行为） | 1.0 |
| 平均耗时 | 单条用例端到端耗时（关闭重排） | 0.21 s |

评测集随项目分发（`data/samples/eval_cases.json`，25 条用例，覆盖尺寸判定、公差等级、粗糙度、缺陷处置、8D 流程、5Why、CPK、量具选择、追溯要求等主题），也支持在界面里追加用例。评测默认关闭重排（`use_rerank=False`），用于单独衡量召回质量；接口链路上开启重排后，CPU 环境单次问答端到端约 2 秒（检索加重排约 1.5 秒，模型生成约 0.5 秒），首问会额外包含模型加载时间，服务启动时已做后台预热。

## 质量业务说明

| 主题 | 规则 |
| --- | --- |
| 公差判定 | 实测值落在闭区间 `[LSL, USL]` 内判定合格，边界值算合格；缺少规格上下限的检验项标记为待判定 |
| 严重度 | 关键（CR）、主要（MA）、次要（MI）三级，处置动作包含返工、返修、报废、让步接收与隔离标识 |
| 控制图判异 | 超 3 倍标准差、连续 9 点在中心线同侧、连续 6 点递增或递减 |
| 过程能力 | `CP = (USL-LSL)/(6σ)`，`CPK = min((USL-μ)/(3σ), (μ-LSL)/(3σ))`，PPM 用正态近似 |
| CPK 判读 | 大于等于 1.33 为受控，1.0 到 1.33 需改进，小于 1.0 判为过程能力不足 |
| 8D 流程 | D1 团队、D2 问题描述、D3 临时遏制、D4 根本原因、D5 永久纠正、D6 验证、D7 预防再发、D8 关闭 |
| 根因工具 | 5Why 逐层追问、鱼骨图六类（人机料法环测）、4M1E |

## 姊妹项目与技术演进线（logi-dispatch-mas）

> 姊妹项目仓库：[yswjf/xiangmu2](https://github.com/yswjf/xiangmu2)，主题是「多智能体编排框架 + 智慧物流调度与异常闭环处置」。

**技术演进线**：从「单智能体怎么把知识用好」到「多智能体怎么把流程跑对」。

| | 本项目（mfg-qc-rag） | 姊妹项目（logi-dispatch-mas） |
| --- | --- | --- |
| 智能体形态 | 单智能体（LangGraph 问答状态机） | 多智能体协同（Supervisor + 黑板 + 7 个专职 Agent） |
| 解决的核心问题 | 知识稀疏：检索 + 引用溯源 | 流程复杂：约束校验 + 异常闭环 + 人工审批 |
| 检索用途 | 用户问题 → 知识库召回 | 历史异常案例 → 向量召回 → 处置复用 |
| 防幻觉手段 | 提示词四层硬约束 + 统计数字代码化 | 确定性工具层 + 数值接地守卫 + 守卫打回重做 |
| 人在回路 | 不合格品状态机的人工评审节点 | 调度处置动作的审批门（拦截率 100%） |

两者共享同一条设计哲学：**代码算事实、模型做解释**——本项目里是 SPC/CPK/PPM 统计代码化，
姊妹项目里是 ETA/里程/成本/载重/时间窗代码化；两者都把"模型不参与算数"做成可回归指标
（引用标注有效率 vs 数值接地性）。

工程上也刻意同构：同样的分层约定、配置集中、冒烟 + headless 自检、独立 Docker 命名空间
（镜像/容器/网络/端口/卷零重叠，两套系统可同机并存）。

## 简历写法（可直接改写使用）

下面三条是描述模板。指标为本仓库内置评测集（25 条用例，Top-20 混合召回，CPU 本地 BGE 模型）的实测结果，换成自己的语料后请重新跑 `make eval` 再更新数字。

- 制造业智能质检与质量报告系统（个人项目）：基于 RAG 与 DeepSeek 大模型，面向机加工与汽车零部件场景构建质量工程辅助系统。自主设计标题层级切块、稠密向量与全文关键词双路召回、RRF 融合、交叉编码器重排的检索链路（PostgreSQL + pgvector + jieba + BGE 中文向量模型），使标准条款级问答在 25 条内置评测集上 Top-20 命中率 100%、召回率 94.0%、MRR 0.812、关键词覆盖率 78.0%、回答引用标注有效率 100%，单条平均检索耗时 0.03 秒；沉淀检验数据自动判定、X-bar 控制图判异与 CP/CPK/PPM 过程能力计算模块，并让模型基于统计硬数据生成带条款引用的 5Why 根因分析与 8D/CAPA 报告。
- 工程化与质量保障：使用 FastAPI + SQLAlchemy 2.0 + Celery/Redis 构建异步文档索引管道，支持 md/pdf/docx/csv 多格式解析与向量重建；落地 JWT 认证、角色权限、操作审计日志与结构化日志，内置 RAG 评测看板（Hit@K、Recall@K、MRR、关键词覆盖率），用 Docker Compose 一键部署 db/redis/api/worker 四服务并提供冒烟测试脚本。
- 业务落地：抽象公差判定、SPC 判异规则与缺陷严重度分级等 20 余条可执行规则，形成可回归的单元测试；设计质量知识库模板与示例语料，支撑质检员、QE 与质量主管三类角色按条款溯源，减少口头共识与经验依赖。

## 面试问答要点

| 问题 | 回答方向 |
| --- | --- |
| 为什么用 pgvector 而不是 Milvus 或 Qdrant | 业务数据、检验记录、报告与向量同库，事务一致、部署组件更少；本场景向量规模在十万级以内，HNSW 足够；规模再扩大可平滑迁移到专用向量库，检索层已做抽象 |
| 为什么混合检索优于纯向量 | 制造业查询既有语义描述也有标准号、缺陷代码这类专有词，纯向量容易漏召，纯关键词又答不了口语化问题；RRF 用排名而非分数融合，避免量纲归一化问题 |
| 如何防止模型编造标准条款 | 上下文编号注入加硬性拒答指令、检索为空时的降级路径、统计数字全部由代码计算、答案与引用一起落库可复核、评测集持续回归 |
| 为什么数字不让模型算 | 让模型算 CPK 或合格率必然出现算错或编造；代码算事实、模型做解释是这类系统的核心分工 |
| 检索慢怎么办 | 召回阶段做缓存、向量维度降到 512、重排作为可选开关；后续可调 HNSW 参数或对重排模型做蒸馏 |
| embedding 怎么选 | 中文短文本优先 bge 系列小模型（512 维、CPU 可跑）；需要更强语义可换 bge-m3 或商用接口，provider 抽象后一行配置切换 |
| 未来怎么扩展 | 接入 MES 与 QMS 实时数据做在线监控；引入多模态做缺陷照片识别与图文混合检索；把 8D 报告回流成新知识条目形成闭环；用真实标注数据微调重排模型 |
