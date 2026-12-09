"""RAG 评测：检索命中、召回、MRR、关键词覆盖与忠实度指标计算。"""
from __future__ import annotations

import re
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import Document, EvalCase, EvalRun

logger = get_logger(__name__)

#: 答案中出现该片段即视为模型主动声明“知识库未检索到相关规定”（属于正确行为，单独统计）
NO_ANSWER_MARK = "未检索到"

#: 答案中的引用标记，形如 [S1]
CITATION_RE = re.compile(r"\[S(\d+)\]")


def resolve_expected_targets(db: Session, case: EvalCase) -> tuple[set[str], set[str]]:
    """解析用例期望命中的文档 ID 与文档编号集合。

    :param db: 数据库会话
    :param case: 评测用例
    :return: (文档主键集合, 文档编号集合)
    """
    doc_ids: set[str] = set()
    doc_nos: set[str] = set()
    for raw in case.expected_doc_ids or []:
        target = str(raw).strip()
        if not target:
            continue
        document = db.get(Document, target)
        if document is not None:
            doc_ids.add(document.id)
            if document.doc_no:
                doc_nos.add(document.doc_no)
        else:
            # 用例中可能直接填写了文档编号
            doc_nos.add(target)
    return doc_ids, doc_nos


def _is_relevant(chunk: object, doc_ids: set[str], doc_nos: set[str]) -> bool:
    """判断召回片段是否命中期望文档。

    :param chunk: :class:`app.services.rag.retriever.RetrievedChunk` 实例
    :param doc_ids: 期望的文档主键集合
    :param doc_nos: 期望的文档编号集合
    :return: 命中返回 True
    """
    chunk_id = getattr(chunk, "doc_id", "")
    chunk_no = getattr(chunk, "doc_no", "")
    if chunk_id and chunk_id in doc_ids:
        return True
    return bool(chunk_no) and chunk_no in doc_nos



#: 带单位的数值（如 50.025 mm、30 天、3 批次、12%）
UNIT_NUMBER_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(%|mm|μm|um|nm|℃|度|天|日|小时|件|批次|批|条|次|个月|年|HRC|级|点)"
)


def _numeric_groundedness(answer: str, citations: list[dict], used_indexes: set[str]) -> float:
    """数值接地性：答案里带单位的数值是否原样出现在被引用的片段中。

    这是制造业问答最危险的幻觉形式——数值错一点点就会导致误判，
    因此作为硬门禁指标（要求不低于 0.95）。

    :param answer: 回答文本
    :param citations: 引用列表
    :param used_indexes: 答案里实际用到的引用编号集合
    :return: 0~1 的接地率
    """
    text = CITATION_RE.sub("", answer or "")
    values = {match.group(1) for match in UNIT_NUMBER_RE.finditer(text)}
    # 纯小数也算（没有单位的规格值，如 50.025）
    values |= {value for value in re.findall(r"\d+\.\d+", text)}
    if not values:
        return 1.0
    cited = " ".join(
        str(item.get("snippet") or "")
        for item in (citations or [])
        if str(item.get("index")) in used_indexes
    )
    if not cited:
        return 0.0
    grounded = sum(1 for value in values if value in cited)
    return round(grounded / len(values), 4)

def evaluate_case(
    db: Session,
    case: EvalCase,
    with_answer: bool = True,
    chain: str = "agent",
) -> dict:
    """评测单条用例，返回该用例的各项指标明细。

    :param db: 数据库会话
    :param case: 评测用例
    :param with_answer: 是否额外调用大模型生成答案并统计忠实度
    :param chain: 答题链路，``agent`` 走智能体，``legacy`` 走原始单轮检索问答
    :return: 明细字典
    """
    from app.services.rag.retriever import retrieve

    doc_ids, doc_nos = resolve_expected_targets(db, case)
    kb_ids = list(case.expected_kb_ids or []) or None

    started = time.perf_counter()
    chunks = retrieve(
        db,
        case.question,
        kb_ids=kb_ids,
        top_k=settings.retrieval_top_k,
        use_rerank=False,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)

    hit = 0.0
    recall = 0.0
    mrr = 0.0
    matched_doc_ids: set[str] = set()
    matched_doc_nos: set[str] = set()
    for rank, chunk in enumerate(chunks, start=1):
        if not _is_relevant(chunk, doc_ids, doc_nos):
            continue
        matched_doc_ids.add(getattr(chunk, "doc_id", "") or "")
        matched_doc_nos.add(getattr(chunk, "doc_no", "") or "")
        if hit == 0.0:
            hit = 1.0
            mrr = 1.0 / rank
    expected_total = len(doc_ids | doc_nos)
    if expected_total:
        # 召回率口径：被召回的期望文档占比（按文档去重，取值 0~1）
        covered = sum(1 for target in doc_ids if target in matched_doc_ids)
        covered += sum(1 for target in doc_nos if target in matched_doc_nos)
        recall = covered / expected_total

    joined = "\n".join(getattr(c, "content", "") or "" for c in chunks)
    keywords = [k for k in (case.expected_keywords or []) if k]
    if keywords:
        found = sum(1 for k in keywords if k in joined)
        keyword_coverage = found / len(keywords)
    else:
        keyword_coverage = 0.0

    detail: dict = {
        "case_id": case.id,
        "question": case.question,
        "category": case.category,
        "hit_at_k": hit,
        "recall": round(recall, 4),
        "mrr": round(mrr, 4),
        "has_expected": bool(expected_total),
        "keyword_coverage": round(keyword_coverage, 4),
        "expected_keywords": len(keywords),
        "latency_ms": latency_ms,
        "retrieved": len(chunks),
        "citation_count": 0,
        "faithfulness": None,
        "citation_coverage": None,
        "numeric_groundedness": None,
        "chain": chain,
        "abstained": False,
        "answer_type": getattr(case, "answer_type", "factoid") or "factoid",
        "key_fact_recall": None,
        "subquestion_coverage": None,
        "answer": "",
        "error": "",
    }

    if with_answer:
        try:
            from app.services.rag.pipeline import answer_question

            if chain == "legacy":
                # 对照链路：原始单轮检索问答（不走智能体）
                from app.services.rag.pipeline import _legacy_answer_question

                answer = _legacy_answer_question(
                    db,
                    case.question,
                    kb_ids=kb_ids,
                    history=list(case.turns or []),
                    top_k=settings.context_top_k,
                    use_rerank=False,
                )
            else:
                answer = answer_question(
                    db,
                    case.question,
                    kb_ids=kb_ids,
                    # 多轮用例把既往对话传进去，检验改写消歧能力
                    history=list(case.turns or []),
                    top_k=settings.context_top_k,
                    use_rerank=False,
                )
            answer_text = answer.answer or ""
            detail["citation_count"] = len(answer.citations or [])
            detail["answer"] = answer_text[:500]

            # 忠实度口径：答案是否用 [Sn] 标注了检索到的片段（且编号有效）
            markers = CITATION_RE.findall(answer_text)
            valid_indexes = {str(item.get("index")) for item in (answer.citations or [])}
            used = [mark for mark in markers if mark in valid_indexes]
            detail["faithfulness"] = 1.0 if used else 0.0
            detail["citation_coverage"] = round(len(used) / len(markers), 4) if markers else 0.0
            detail["numeric_groundedness"] = _numeric_groundedness(
                answer_text, answer.citations or [], set(used)
            )
            detail["chain"] = chain
            # 模型主动声明依据不足，属于期望行为，单独统计不计入忠实度
            detail["abstained"] = NO_ANSWER_MARK in answer_text
            detail["answer_type"] = getattr(case, "answer_type", "factoid") or "factoid"
            if case.must_include:
                detail["key_fact_recall"] = _key_fact_recall(answer_text, case.must_include)
            if case.expected_subquestions:
                detail["subquestion_coverage"] = _subquestion_coverage(
                    answer_text, case.expected_subquestions
                )
        except Exception as exc:  # noqa: BLE001 - 单条用例失败不影响整体评测
            logger.exception("评测用例生成答案失败 case_id=%s: %s", case.id, exc)
            detail["error"] = str(exc)[:300]
    return detail



def _normalize(text: str) -> str:
    """归一化文本，便于做子串匹配（去空格、全角转半角、转小写）。"""
    value = (text or "").strip().lower()
    value = value.replace(" ", "").replace("　", "")
    value = value.replace("（", "(").replace("）", ")")
    value = value.replace("，", ",").replace("。", ".")
    value = value.replace("：", ":").replace("；", ";")
    return value


def _key_fact_recall(answer: str, must_include: list[str]) -> float:
    """要点召回率：期望答案里必须出现的事实，有多少出现在回答中。

    :param answer: 回答文本
    :param must_include: 必须出现的事实列表
    :return: 0~1 的召回率
    """
    facts = [str(item).strip() for item in (must_include or []) if str(item).strip()]
    if not facts:
        return 0.0
    normalized = _normalize(answer)
    hits = sum(1 for fact in facts if _normalize(fact) in normalized)
    return round(hits / len(facts), 4)


def _subquestion_coverage(answer: str, expected_subquestions: list[str]) -> float:
    """子问题覆盖率：每个期望子问题是否都在回答里被回答到。

    判定方式：子问题的关键词按顺序出现在回答中，且出现在该子问题的片段之后。

    :param answer: 回答文本
    :param expected_subquestions: 期望子问题列表
    :return: 0~1 的覆盖率
    """
    groups: list[list[str]] = []
    for item in expected_subquestions or []:
        if isinstance(item, (list, tuple)):
            keys = [str(x).strip() for x in item if str(x).strip()]
        else:
            text_value = str(item).strip()
            # 字符串按分隔符切成关键词组，组内任一命中即视为该子问题被回答
            keys = [part for part in re.split(r"[，,、;；?？]|用什么|怎么|如何|多少|什么", text_value) if part]
        if keys:
            groups.append(keys)
    if not groups:
        return 0.0
    normalized = _normalize(answer)
    position = 0
    covered = 0
    for keys in groups:
        for key in keys:
            index = normalized.find(_normalize(key), position)
            if index >= 0:
                covered += 1
                position = index + len(key)
                break
    return round(covered / len(groups), 4)

def _average(values: list[float]) -> float | None:
    """求平均值；空集合返回 ``None``（表示该指标本次不适用）。

    这里不能返回 0.0：只跑检索侧评测（``with_answer=False``）时，答案侧指标
    根本没有样本，若返回 0.0 会让"未测量"看起来像"测了但得 0 分"。
    """
    if not values:
        return None
    return round(sum(values) / len(values), 4)



def _aggregate_metrics(details: list[dict]) -> dict:
    """把逐条明细汇总成指标字典。

    :param details: 明细列表
    :return: 指标字典
    """
    faithfulness = [d["faithfulness"] for d in details if d.get("faithfulness") is not None]
    # 召回类指标只对「标注了期望文档」的用例求平均
    scoped = [d for d in details if d.get("has_expected")]
    return {
        "total": len(details),
        "scored": len(scoped),
        "hit_at_k": _average([d["hit_at_k"] for d in scoped]),
        "recall": _average([d["recall"] for d in scoped]),
        "mrr": _average([d["mrr"] for d in scoped]),
        "keyword_coverage": _average(
            [d["keyword_coverage"] for d in details if (d.get("expected_keywords") or [])]
        ),
        "faithfulness": _average(faithfulness),
        "key_fact_recall": _average(
            [d["key_fact_recall"] for d in details if d.get("key_fact_recall") is not None]
        ),
        "subquestion_coverage": _average(
            [d["subquestion_coverage"] for d in details if d.get("subquestion_coverage") is not None]
        ),
        "numeric_groundedness": _average(
            [d["numeric_groundedness"] for d in details if d.get("numeric_groundedness") is not None]
        ),
        "citation_coverage": _average(
            [d["citation_coverage"] for d in details if d.get("citation_coverage") is not None]
        ),
        "abstain_rate": _average([1.0 if d.get("abstained") else 0.0 for d in details]),
        "avg_latency_ms": _average([d["latency_ms"] for d in details]),
        "avg_citation_count": _average([d["citation_count"] for d in details]),
        "top_k": settings.retrieval_top_k,
    }


def _aggregate_by_type(details: list[dict]) -> dict:
    """按问法类型分组汇总。

    :param details: 明细列表
    :return: 分组指标字典
    """
    by_type: dict[str, dict] = {}
    for detail in details:
        bucket = by_type.setdefault(
            detail.get("answer_type", "factoid"),
            {
                "count": 0,
                "hit_at_k": [],
                "recall": [],
                "mrr": [],
                "key_fact_recall": [],
                "latency_ms": [],
            },
        )
        bucket["count"] += 1
        bucket["hit_at_k"].append(detail.get("hit_at_k", 0.0))
        bucket["recall"].append(detail.get("recall", 0.0))
        bucket["mrr"].append(detail.get("mrr", 0.0))
        bucket["latency_ms"].append(detail.get("latency_ms", 0))
        if detail.get("key_fact_recall") is not None:
            bucket["key_fact_recall"].append(detail["key_fact_recall"])
    for bucket in by_type.values():
        for key in ("hit_at_k", "recall", "mrr", "key_fact_recall"):
            bucket[key] = _average(bucket[key])
        bucket["avg_latency_ms"] = round(sum(bucket["latency_ms"]) / max(1, bucket["count"]), 1)
    return by_type

def run_evaluation(
    db: Session,
    limit: int = 50,
    with_answer: bool = True,
    chains: tuple[str, ...] = ("legacy", "agent"),
) -> dict:
    """批量评测所有启用的用例并汇总指标。

    支持同时跑多条链路（``legacy`` 原始单轮检索问答 / ``agent`` 智能体），
    产出对照数据与回归门禁结果。

    :param db: 数据库会话
    :param limit: 最多评测的用例数量
    :param with_answer: 是否调用大模型生成答案以统计忠实度
    :param chains: 要跑的链路
    :return: ``{'metrics': ..., 'metrics_by_chain': ..., 'gates': ..., 'details': ...}``
    """
    cases = db.scalars(
        select(EvalCase).where(EvalCase.enabled.is_(True)).order_by(EvalCase.created_at).limit(limit)
    ).all()

    metrics_by_chain: dict[str, dict] = {}
    by_type_by_chain: dict[str, dict] = {}
    details_by_chain: dict[str, list[dict]] = {}

    for chain in chains or ("agent",):
        details = _run_chain(db, cases, with_answer=with_answer, chain=chain)
        details_by_chain[chain] = details
        metrics_by_chain[chain] = _aggregate_metrics(details)
        by_type_by_chain[chain] = _aggregate_by_type(details)

    # 以最后一条链路作为主结果（默认 agent），legacy 作为基线
    primary = chains[-1] if chains else "agent"
    metrics = metrics_by_chain.get(primary, {})
    details = details_by_chain.get(primary, [])

    gates: list[dict] = []
    baseline = metrics_by_chain.get("legacy")
    if baseline and primary != "legacy":
        from app.services.evaluation_gates import evaluate_gates

        gates = evaluate_gates(metrics, baseline)

    logger.info("评测完成 cases=%s metrics=%s", len(details), metrics)
    return {
        "metrics": metrics,
        "by_type": by_type_by_chain.get(primary, {}),
        "metrics_by_chain": metrics_by_chain,
        "by_type_by_chain": by_type_by_chain,
        "gates": gates,
        "details": details,
    }


def _run_chain(db: Session, cases: list, with_answer: bool, chain: str) -> list[dict]:
    """跑一条链路的逐用例评测。

    :param db: 数据库会话
    :param cases: 用例列表
    :param with_answer: 是否生成答案
    :param chain: 链路名
    :return: 明细列表
    """
    details: list[dict] = []
    for case in cases:
        try:
            details.append(evaluate_case(db, case, with_answer=with_answer, chain=chain))
        except Exception as exc:  # noqa: BLE001 - 单条用例异常不中断整轮评测
            logger.exception("评测用例执行失败 case_id=%s: %s", case.id, exc)
            details.append(
                {
                    "case_id": case.id,
                    "question": case.question,
                    "category": case.category,
                    "chain": chain,
                    "hit_at_k": 0.0,
                    "recall": 0.0,
                    "mrr": 0.0,
                    "keyword_coverage": 0.0,
                    "latency_ms": 0,
                    "retrieved": 0,
                    "citation_count": 0,
                    "faithfulness": None,
                    "answer": "",
                    "error": str(exc)[:300],
                }
            )
    return details



def save_eval_run(db: Session, name: str, result: dict) -> EvalRun:
    """把评测结果写入 EvalRun 表。

    :param db: 数据库会话
    :param name: 运行名称
    :param result: :func:`run_evaluation` 的返回值
    :return: 持久化后的 EvalRun 记录
    """
    run = EvalRun(
        name=name or "评测运行",
        metrics=result.get("metrics", {}) or {},
        by_type=result.get("by_type", {}) or {},
        metrics_by_chain=result.get("metrics_by_chain", {}) or {},
        gates=result.get("gates", []) or [],
        details=result.get("details", []) or [],
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run
