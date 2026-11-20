# 内部模块契约（各服务层必须严格遵守）

> 所有路径相对 `backend/`。Python 3.12，类型注解 required，中文 docstring，
> 日志统一 `from app.core.logging import get_logger`。

## 0. 公共

```python
# app/core/config.py -> settings (单例)
settings.deepseek_api_key, settings.llm_model, settings.llm_reasoner_model
settings.embedding_provider, settings.embedding_model, settings.embedding_dim
settings.chunk_size, settings.chunk_overlap
settings.retrieval_top_k, settings.rerank_top_k, settings.context_top_k
settings.rerank_enabled, settings.rerank_model, settings.rrf_k
```

## 1. app/services/rag/embedding.py

```python
EMBED_DIM = settings.embedding_dim  # 512

class EmbeddingProvider(Protocol):
    name: str
    dim: int
    def embed(self, texts: list[str]) -> list[list[float]]: ...

def fit_dim(vec: list[float], dim: int) -> list[float]:
    """截断/补零到 dim 并做 L2 归一化；全零向量返回 dim 维单位基向量。"""

def get_embedding_provider() -> EmbeddingProvider:
    """按 settings.embedding_provider 返回 local / openai / hashing 实现（进程内单例缓存）。"""

class LocalEmbeddingProvider:  # sentence-transformers, 模型缓存到 settings.models_dir
class OpenAICompatibleEmbeddingProvider:  # 任意 OpenAI 兼容 /v1/embeddings
class HashingEmbeddingProvider:  # 纯离线：jieba 词 + 字符 2-gram 哈希到 dim 维
```

- `local` 加载失败（模型未下载/依赖缺失）必须抛出 `RuntimeError`，由上层降级；
  但 `get_embedding_provider()` 在 `local` 不可用时**自动降级为 hashing**并打 warning，
  保证系统永远可用。
- 批量接口 `embed(texts)` 必须返回与输入等长的列表。

## 2. app/services/rag/chunking.py

```python
@dataclass(slots=True)
class TextChunk:
    content: str
    ordinal: int
    section: str   # 标题路径，如 "3.2 表面粗糙度"
    page: int
    token_count: int

def chunk_text(text: str, chunk_size: int | None = None,
               overlap: int | None = None) -> list[TextChunk]:
    """按 Markdown 标题层级切块；同一标题下内容超长时按字符窗口滑动切分，
    相邻块保留 overlap 字符；section 记录标题路径；token_count 用
    len(text)//2 + 1 近似即可。"""

def split_sections(text: str) -> list[tuple[str, str]]:
    """返回 [(标题路径, 正文)]，无标题时返回 [("", text)]。"""
```

## 3. app/services/rag/store.py

```python
def upsert_document_chunks(db: Session, doc_id: str, kb_id: str,
                            chunks: list[TextChunk],
                            embeddings: list[list[float]]) -> int:
    """删除该文档旧分块后批量写入，返回写入条数。同时用 jieba 分词生成 tsv。"""

def delete_document_chunks(db: Session, doc_id: str) -> None: ...

def dense_search(db: Session, embedding: list[float], kb_ids: list[str] | None,
                 top_k: int) -> list[tuple[Chunk, float]]:
    """余弦距离检索（embedding <=> :vec），返回 [(chunk, similarity=1-distance)]。"""

def keyword_search(db: Session, query: str, kb_ids: list[str] | None,
                   top_k: int) -> list[tuple[Chunk, float]]:
    """jieba 分词 -> to_tsquery('simple', 'tok1 | tok2 | ...') 检索 tsv，
    返回 [(chunk, rank_score=1/(60+rank))]。"""
```

- tsvector 生成方式：`to_tsvector('simple', jieba 切词后用空格连接的中文串)`。
- 查询 token 只保留字母数字与中文，最多 30 个，用 `|` 连接后交给 `to_tsquery`，
  必须做转义避免 SQL 语法错误（用 `tsquery` 拼装时过滤掉非法字符）。

## 4. app/services/rag/llm.py

```python
@dataclass(slots=True)
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    mock: bool = False

class LLMClient:
    def chat(self, messages: list[dict[str, str]], *, temperature: float | None = None,
             max_tokens: int | None = None, model: str | None = None,
             json_mode: bool = False) -> LLMResponse: ...
    def chat_json(self, messages: list[dict[str, str]], **kw) -> dict: ...
    def stream(self, messages: list[dict[str, str]], **kw) -> Iterator[str]: ...

def get_llm_client() -> LLMClient: ...
```

- 使用 `openai` SDK，base_url=`settings.deepseek_base_url`，api_key=`settings.deepseek_api_key`。
- **无 API Key 时进入 mock 模式**：`LLMResponse.mock=True`，`chat` 返回一段说明
  "未配置 DEEPSEEK_API_KEY，当前为演示模式" 的可读文本（并把用户问题原文回显）；
  `chat_json` 返回 `{}`；`stream` 分片吐出 mock 文本。
- `chat_json` 要能解析 ` ```json ... ``` ` 包裹的输出，解析失败返回 `{}` 且不抛异常。
- `stream` 使用 `stream=True`，逐段 yield 增量文本。

## 5. app/services/rag/prompts.py

提供以下函数，全部返回 `list[dict[str,str]]`（system + user）：

```python
def qa_messages(question: str, contexts: list[dict]) -> list[dict]
def qa_stream_messages(question: str, contexts: list[dict]) -> list[dict]
def defect_analysis_messages(payload: dict, contexts: list[dict]) -> list[dict]
def spc_narrative_messages(summary: dict, contexts: list[dict]) -> list[dict]
def report_messages(report_type: str, payload: dict, contexts: list[dict]) -> list[dict]
```

- 统一要求模型用 `[S1] [S2]` 标注引用来源；无依据时必须说明"知识库中未找到相关规定"。
- 质检问答 system prompt 需要包含角色设定："你是资深制造业质量工程师（SQE）"、
  回答结构要求（结论→依据→判定→建议）、安全提示（不得凭空编造标准条款）。

## 6. app/services/rag/retriever.py

```python
@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    doc_title: str
    doc_no: str
    section: str
    page: int
    content: str
    score: float          # 融合分（RRF）
    dense_rank: int | None
    keyword_rank: int | None
    rerank_score: float | None = None

def retrieve(db: Session, query: str, kb_ids: list[str] | None = None,
             top_k: int | None = None, use_rerank: bool | None = None) -> list[RetrievedChunk]:
    """稠密 + 关键词双路召回 -> RRF 融合(k=settings.rrf_k) -> 可选 cross-encoder rerank
    -> 截断到 rerank_top_k。embedding 不可用时自动退化为纯关键词检索。"""
```

- rerank 使用 `sentence_transformers.CrossEncoder(settings.rerank_model)`，
  模型不可用则跳过 rerank（保留 RRF 顺序），并打 warning。

## 7. app/services/rag/pipeline.py

```python
@dataclass(slots=True)
class RAGAnswer:
    answer: str
    citations: list[dict]     # 与 app.schemas.chat.Citation 字段一致
    llm_model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    mock: bool = False
    elapsed_ms: int = 0

def answer_question(db: Session, question: str, kb_ids: list[str] | None = None,
                    history: list[dict] | None = None,
                    top_k: int | None = None,
                    use_rerank: bool | None = None) -> RAGAnswer: ...

def stream_answer(db: Session, question: str, kb_ids: list[str] | None = None,
                  history: list[dict] | None = None,
                  top_k: int | None = None) -> Iterator[dict]:
    """产出事件 dict：
       {"type": "citations", "citations": [...]}   检索完成后先推
       {"type": "delta", "content": "..."}          逐字增量
       {"type": "done", "answer": "...", "elapsed_ms": int, "mock": bool, "llm_model": str}
       {"type": "error", "message": "..."}
    """
```

- 上下文按 `settings.context_top_k` 拼装，格式：
  `[S1] 《文档标题》(文档编号 章节, 第N页)\n内容...`
- citations 的 snippet 取 chunk 内容前 200 字，score 保留融合分。

## 8. app/services/quality/spc.py

```python
def judge_item(measured: float | None, nominal: float | None,
               tol_lower: float | None, tol_upper: float | None) -> str:
    """返回 'ok' / 'ng' / 'pending'；边界值算合格（闭区间）。"""

def compute_capability(values: list[float], lsl: float | None,
                        usl: float | None) -> dict:
    """返回 {'n','mean','std','cp','cpk','ppm','out_of_spec'}；
    std 用样本标准差(n-1)；n<2 或缺规格时 cp/cpk 为 None；ppm 用正态近似
    (单侧 Φ 近似 erf 实现，不引入 scipy)。"""

def xbar_r_chart(values: list[float], subgroup: int = 5) -> dict:
    """X-bar/R 控制图：返回 {'cl','ucl','lcl','points','violations'}；
    违反判据：点超出 3σ、单侧连续 9 点偏离中心线、连续 6 点递增/递减。"""

def analyze_inspection(db: Session, inspection) -> dict:
    """按 characteristic 聚合 items，输出
    {'characteristics': [{'characteristic','unit','nominal','lsl','usl','mean','std',
                          'cp','cpk','ppm','out_of_spec','points','violations'}],
     'summary': {'total','ok','ng','pass_rate'}}"""
```

## 9. app/services/quality/capa.py

```python
def analyze_defect(db: Session, payload: dict) -> dict:
    """RAG 检索缺陷判定/处置相关条款 -> LLM 生成 5Why + 鱼骨图 + 根因 + CAPA。
    返回 {'defect_type','phenomenon','five_why':[{'step','reason','citation_ids'}],
           'fishbone':{'人机料法环测':[{'factor','cause','citation_ids'}]},
           'root_cause','capa':[{'action','type','owner','due','effectiveness','citation_ids'}],
           'citations':[...]}"""

def generate_report(db: Session, report_type: str, payload: dict,
                    kb_ids: list[str] | None = None) -> dict:
    """report_type in {'8d','spc','inspection','capa'}。
    返回 {'content': {...结构化章节...}, 'markdown': str, 'citations': [...]}。
    8D 报告章节：D1~D8；SPC 报告章节：数据概览/过程能力/控制图结论/改善建议；
    inspection 报告：检验汇总/不良 Top/判定明细/结论；capa 报告：问题/根因/措施/验证。"""
```

## 10. HTTP API（前端依赖）

所有路径前缀 `/api/v1`；除 `/auth/*`、`/health` 外需 `Authorization: Bearer <token>`。

| 方法 | 路径 | 请求体 | 响应 |
| --- | --- | --- | --- |
| POST | /auth/register | {username,password,full_name,role} | UserOut |
| POST | /auth/login | {username,password} | {access_token,token_type,expires_in,user} |
| GET | /auth/me | - | UserOut |
| GET | /knowledge-bases | - | [KnowledgeBaseOut] |
| POST | /knowledge-bases | {name,description,domain} | KnowledgeBaseOut |
| GET | /knowledge-bases/{id} | - | KnowledgeBaseOut |
| DELETE | /knowledge-bases/{id} | - | {ok:bool} |
| GET | /knowledge-bases/{id}/documents | - | [DocumentOut] |
| POST | /documents | multipart: file, kb_id | DocumentOut |
| POST | /documents/text | {kb_id,title,content,doc_no,version} | DocumentOut |
| GET | /documents?kb_id=&status= | - | [DocumentOut] |
| GET | /documents/{id} | - | DocumentOut |
| GET | /documents/{id}/chunks | - | [ChunkOut] |
| GET | /documents/{id}/status | - | {document_id,status,chunk_count,error} |
| DELETE | /documents/{id} | - | {ok:bool} |
| POST | /chat | {question,kb_ids,conversation_id,top_k} | ChatAnswer |
| POST | /chat/stream | 同上（SSE） | 事件流 |
| GET | /conversations | - | [ConversationOut] |
| GET | /conversations/{id}/messages | - | [ChatMessageOut] |
| DELETE | /conversations/{id} | - | {ok:bool} |
| POST | /inspections | InspectionCreate | InspectionOut |
| POST | /inspections/import | multipart csv | {ok,count} |
| GET | /inspections | - | [InspectionOut] |
| GET | /inspections/{id} | - | InspectionOut |
| GET | /inspections/{id}/summary | - | {total,ok,ng,pass_rate} |
| GET | /inspections/{id}/spc | - | SPCResult |
| DELETE | /inspections/{id} | - | {ok:bool} |
| POST | /quality/defect-analysis | DefectAnalysisRequest | DefectAnalysisOut |
| GET | /quality/defect-analyses | - | [DefectAnalysisOut] |
| POST | /reports | {report_type,inspection_id,title,kb_ids,extra} | ReportOut |
| GET | /reports | - | [ReportOut] |
| GET | /reports/{id} | - | ReportOut |
| GET | /reports/{id}/export?format=md\|docx | - | 文件下载 |
| DELETE | /reports/{id} | - | {ok:bool} |
| GET | /eval/cases | - | [EvalCaseOut] |
| POST | /eval/cases | EvalCaseCreate | EvalCaseOut |
| POST | /eval/run | {limit?} | EvalRunOut |
| GET | /eval/runs | - | [EvalRunOut] |
| GET | /eval/runs/{id} | - | EvalRunOut |
| GET | /dashboard/overview | - | 见 schema |
| GET | /health | - | {status,db,redis,llm,embedding,version} |

SSE 事件格式（`/chat/stream`）：

```
event: message
data: {"type":"citations","citations":[{"index":1,"chunk_id":"","doc_title":"","doc_no":"","section":"","page":0,"snippet":"","score":0.0}]}

event: message
data: {"type":"delta","content":"答"}

event: message
data: {"type":"done","answer":"...","elapsed_ms":123,"mock":false,"llm_model":"deepseek-chat"}
```
