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


def evaluate_case(db: Session, case: EvalCase, with_answer: bool = True) -> dict:
    """评测单条用例，返回该用例的各项指标明细。

    :param db: 数据库会话
    :param case: 评测用例
    :param with_answer: 是否额外调用大模型生成答案并统计忠实度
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

def _average(values: list[float]) -> float:
    """求平均值，空集合返回 0.0。"""
    if not values:
        return 0.0
    return round(sum(values) / len(values), 4)


def run_evaluation(db: Session, limit: int = 50, with_answer: bool = True) -> dict:
    """批量评测所有启用的用例并汇总指标。

    :param db: 数据库会话
    :param limit: 最多评测的用例数量
    :param with_answer: 是否调用大模型生成答案以统计忠实度
    :return: ``{'metrics': {...}, 'details': [...]}``
    """
    cases = db.scalars(
        select(EvalCase).where(EvalCase.enabled.is_(True)).order_by(EvalCase.created_at).limit(limit)
    ).all()

    details: list[dict] = []
    for case in cases:
        try:
            details.append(evaluate_case(db, case, with_answer=with_answer))
        except Exception as exc:  # noqa: BLE001 - 单条用例异常不中断整轮评测
            logger.exception("评测用例执行失败 case_id=%s: %s", case.id, exc)
            details.append(
                {
                    "case_id": case.id,
                    "question": case.question,
                    "category": case.category,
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

    faithfulness = [d["faithfulness"] for d in details if d.get("faithfulness") is not None]
    # 召回类指标只对「标注了期望文档」的用例求平均：
    # 由反馈转化而来的用例没有期望文档，计入平均会人为拉低指标
    scoped = [d for d in details if d.get("has_expected")]
    metrics = {
        "total": len(details),
        "scored": len(scoped),
        "hit_at_k": _average([d["hit_at_k"] for d in scoped]),
        "recall": _average([d["recall"] for d in scoped]),
        "mrr": _average([d["mrr"] for d in scoped]),
        # 关键词覆盖率只对标注了期望关键词的用例求平均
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
        "citation_coverage": _average([d.get("citation_coverage", 0.0) for d in details]),
        "abstain_rate": _average([1.0 if d.get("abstained") else 0.0 for d in details]),
        "avg_latency_ms": _average([d["latency_ms"] for d in details]),
        "avg_citation_count": _average([d["citation_count"] for d in details]),
        "top_k": settings.retrieval_top_k,
    }
    # 按问法类型分组：口语型、多轮型是否明显弱于事实型，一眼可见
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
        if detail.get("key_fact_recall") is not None:
            bucket["key_fact_recall"].append(detail["key_fact_recall"])
        bucket["latency_ms"].append(detail.get("latency_ms", 0))
    for bucket in by_type.values():
        for key in ("hit_at_k", "recall", "mrr", "key_fact_recall"):
            bucket[key] = _average(bucket[key])
        bucket["avg_latency_ms"] = round(sum(bucket["latency_ms"]) / max(1, bucket["count"]), 1)

    logger.info("评测完成 cases=%s metrics=%s", len(details), metrics)
    return {"metrics": metrics, "by_type": by_type, "details": details}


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
        details=result.get("details", []) or [],
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run
