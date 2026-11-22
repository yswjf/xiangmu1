"""缺陷根因分析（5Why / 鱼骨图 / CAPA）与质量报告内容生成。

流程：RAG 检索知识库中的判定 / 处置条款 -> LLM 生成结构化分析 -> 本地代码计算硬数据
（检验汇总、不良 Top、CPK、控制图违规点）-> 合并生成章节、Markdown 与引用。

LLM 不可用（未配置 API Key、返回空内容或解析失败）时自动降级为本地模板，
并在返回结构中标记 ``degraded=True``。
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from app.services.quality import get_logger
from app.services.quality.report_export import report_to_markdown
from app.services.quality.spc import analyze_inspection, judge_item

if TYPE_CHECKING:  # pragma: no cover - 仅用于类型检查
    from sqlalchemy.orm import Session

logger = get_logger(__name__)

#: 鱼骨图固定六大类：人机料法环测
FISHBONE_CATEGORIES: tuple[str, ...] = ("人", "机", "料", "法", "环", "测")

#: 支持的报告类型
REPORT_TYPES: tuple[str, ...] = ("8d", "spc", "inspection", "capa")

#: 8D 报告固定章节
EIGHT_D_SECTIONS: tuple[tuple[str, str], ...] = (
    ("D1", "D1 团队"),
    ("D2", "D2 问题描述"),
    ("D3", "D3 临时遏制措施"),
    ("D4", "D4 根本原因"),
    ("D5", "D5 永久纠正措施"),
    ("D6", "D6 实施验证"),
    ("D7", "D7 预防再发"),
    ("D8", "D8 关闭与表彰"),
)

#: SPC 报告章节
SPC_SECTIONS: tuple[tuple[str, str], ...] = (
    ("overview", "数据概览"),
    ("capability", "过程能力(CPK)"),
    ("chart", "控制图结论"),
    ("action", "改善建议"),
)

#: 检验汇总报告章节
INSPECTION_SECTIONS: tuple[tuple[str, str], ...] = (
    ("summary", "检验汇总"),
    ("defect_top", "不良 Top"),
    ("detail", "判定明细"),
    ("conclusion", "结论"),
)

#: CAPA 报告章节
CAPA_SECTIONS: tuple[tuple[str, str], ...] = (
    ("issue", "问题描述"),
    ("root_cause", "根因分析"),
    ("action", "纠正预防措施"),
    ("verify", "验证方式"),
)

def _chunk_to_context(chunk: Any, index: int) -> dict:
    """把检索到的分块转换为上下文 dict 与引用 dict 的合并体。

    上下文 dict 同时提供 ``content``（原文）、``text``（带 ``[S1]`` 标记的引用文本）
    以及引用所需字段，方便不同提示词实现直接取用。

    :param chunk: 检索结果（RetrievedChunk 或 dict）
    :param index: 引用序号（从 1 开始）
    :return: 上下文字典
    """
    if isinstance(chunk, dict):
        data = dict(chunk)
    else:
        data = {
            field: getattr(chunk, field, None)
            for field in (
                "chunk_id",
                "doc_id",
                "doc_title",
                "doc_no",
                "section",
                "page",
                "content",
                "score",
            )
        }
    content = str(data.get("content") or "")
    title = str(data.get("doc_title") or "")
    doc_no = str(data.get("doc_no") or "")
    section = str(data.get("section") or "")
    try:
        page = int(data.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    try:
        score = float(data.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    citation = {
        "index": index,
        "chunk_id": str(data.get("chunk_id") or ""),
        "doc_id": str(data.get("doc_id") or ""),
        "doc_title": title,
        "doc_no": doc_no,
        "section": section,
        "page": page,
        "snippet": content[:200],
        "score": score,
    }
    context = dict(citation)
    context["content"] = content
    context["text"] = f"[S{index}] 《{title}》({doc_no} {section}, 第{page}页)\n{content}"
    return context


def _build_contexts(chunks: Any) -> list[dict]:
    """把检索结果转换为上下文列表。

    :param chunks: 检索结果列表
    :return: 上下文列表
    """
    contexts: list[dict] = []
    for index, chunk in enumerate(chunks or [], start=1):
        try:
            contexts.append(_chunk_to_context(chunk, index))
        except Exception as exc:  # pragma: no cover - 防御性分支
            logger.warning("构造检索上下文失败（第%d条）：%s", index, exc)
    return contexts


def _citations_from_contexts(contexts: list[dict]) -> list[dict]:
    """从上下文列表生成去重后的引用列表。

    :param contexts: 上下文列表
    :return: 引用列表（字段同 app.schemas.chat.Citation）
    """
    citations: list[dict] = []
    seen: set[str] = set()
    for context in contexts:
        key = context.get("chunk_id") or f"{context.get('doc_id')}|{context.get('section')}"
        if key in seen:
            continue
        seen.add(key)
        citations.append(
            {
                "index": context.get("index", len(citations) + 1),
                "chunk_id": context.get("chunk_id", ""),
                "doc_id": context.get("doc_id", ""),
                "doc_title": context.get("doc_title", ""),
                "doc_no": context.get("doc_no", ""),
                "section": context.get("section", ""),
                "page": context.get("page", 0),
                "snippet": context.get("snippet", ""),
                "score": context.get("score", 0.0),
            }
        )
    return citations


def _normalize_citation_ids(value: Any) -> list[Any]:
    """把 LLM 给出的引用标识规范化为序号列表。

    :param value: 原始值（list / str / int）
    :return: 规范化后的列表
    """
    if value is None:
        return []
    if isinstance(value, (str, int)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    result: list[Any] = []
    for item in value:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            result.append(item)
            continue
        text = str(item).strip()
        if not text:
            continue
        if text.upper().startswith("S"):
            text = text[1:]
        if text.isdigit():
            result.append(int(text))
        else:
            result.append(text)
    return result


def _normalize_five_why(raw: Any) -> list[dict]:
    """规范化 5Why 结构。

    :param raw: LLM 返回的 five_why
    :return: ``[{'step','reason','citation_ids'}]``
    """
    items = raw if isinstance(raw, list) else []
    result: list[dict] = []
    for index, item in enumerate(items):
        if isinstance(item, dict):
            reason = str(item.get("reason") or item.get("why") or item.get("text") or "").strip()
            step = item.get("step", index + 1)
            citation_ids = _normalize_citation_ids(
                item.get("citation_ids") or item.get("citations") or item.get("citations_ids")
            )
        else:
            reason = str(item).strip()
            step = index + 1
            citation_ids = []
        if not reason:
            continue
        try:
            step_value = int(step)
        except (TypeError, ValueError):
            step_value = index + 1
        result.append({"step": step_value, "reason": reason, "citation_ids": citation_ids})
    return result


def _normalize_fishbone(raw: Any) -> dict[str, list[dict]]:
    """规范化鱼骨图结构，固定输出人机料法环测六类。

    :param raw: LLM 返回的 fishbone
    :return: ``{'人': [{'factor','cause','citation_ids'}], ...}``
    """
    buckets: dict[str, list[Any]] = {category: [] for category in FISHBONE_CATEGORIES}
    if isinstance(raw, dict):
        for key, value in raw.items():
            label = str(key).strip()
            match = None
            for category in FISHBONE_CATEGORIES:
                if category in label:
                    match = category
                    break
            if match is None:
                continue
            if isinstance(value, (list, tuple)):
                buckets[match].extend(list(value))
            elif isinstance(value, dict):
                buckets[match].append(value)
            elif isinstance(value, str) and value.strip():
                buckets[match].append({"factor": label, "cause": value.strip()})
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            label = str(item.get("category") or item.get("type") or item.get("name") or "").strip()
            match = None
            for category in FISHBONE_CATEGORIES:
                if category in label:
                    match = category
                    break
            if match is None:
                continue
            factors = item.get("factors") or item.get("causes") or item.get("items") or []
            if isinstance(factors, (list, tuple)):
                buckets[match].extend(list(factors))
            elif isinstance(factors, str):
                buckets[match].append({"factor": label, "cause": factors})

    result: dict[str, list[dict]] = {}
    for category in FISHBONE_CATEGORIES:
        entries: list[dict] = []
        for item in buckets[category]:
            if isinstance(item, dict):
                factor = str(item.get("factor") or item.get("name") or "").strip()
                cause = str(item.get("cause") or item.get("description") or "").strip()
                citation_ids = _normalize_citation_ids(
                    item.get("citation_ids") or item.get("citations")
                )
            else:
                factor = category
                cause = str(item).strip()
                citation_ids = []
            if not factor and not cause:
                continue
            entries.append(
                {
                    "factor": factor or category,
                    "cause": cause,
                    "citation_ids": citation_ids,
                }
            )
        result[category] = entries
    return result


def _normalize_capa(raw: Any) -> list[dict]:
    """规范化 CAPA 措施结构。

    :param raw: LLM 返回的 capa
    :return: ``[{'action','type','owner','due','effectiveness','citation_ids'}]``
    """
    items = raw if isinstance(raw, list) else []
    result: list[dict] = []
    for item in items:
        if isinstance(item, dict):
            action = str(item.get("action") or item.get("measure") or item.get("content") or "").strip()
            measure_type = str(item.get("type") or item.get("category") or "").strip()
            if "预防" in measure_type or "prevent" in measure_type.lower():
                measure_type = "预防"
            else:
                measure_type = "纠正"
            owner = str(item.get("owner") or item.get("responsible") or "").strip()
            due = str(item.get("due") or item.get("deadline") or item.get("due_date") or "").strip()
            effectiveness = str(
                item.get("effectiveness") or item.get("verify") or item.get("verification") or ""
            ).strip()
            citation_ids = _normalize_citation_ids(
                item.get("citation_ids") or item.get("citations")
            )
        else:
            action = str(item).strip()
            measure_type = ""
            owner = ""
            due = ""
            effectiveness = ""
            citation_ids = []
        if not action:
            continue
        if measure_type not in {"纠正", "预防"}:
            measure_type = "纠正"
        result.append(
            {
                "action": action,
                "type": measure_type,
                "owner": owner,
                "due": due,
                "effectiveness": effectiveness,
                "citation_ids": citation_ids,
            }
        )
    return result


def _fallback_five_why(defect_type: str, phenomenon: str) -> list[dict]:
    """生成 5Why 占位结构（LLM 不可用时使用）。

    :param defect_type: 缺陷类型
    :param phenomenon: 缺陷现象
    :return: ``[{'step','reason','citation_ids'}]``
    """
    subject = defect_type or "该缺陷"
    detail = phenomenon or "（未填写缺陷现象）"
    templates = [
        f"第1问：{subject} 的直接原因是 {detail}。",
        "第2问：导致上述现象的直接工序或操作环节存在偏差。",
        "第3问：该偏差通常来源于工艺参数、作业方法或设备状态未受控。",
        "第4问：过程参数与作业标准未形成闭环监控与异常预警。",
        f"第5问：现行文件与管理机制对 {subject} 的判定与追溯覆盖不足。",
    ]
    return [
        {"step": index + 1, "reason": text, "citation_ids": []}
        for index, text in enumerate(templates)
    ]


def _fallback_fishbone(defect_type: str) -> dict[str, list[dict]]:
    """生成鱼骨图占位结构（LLM 不可用时使用）。

    :param defect_type: 缺陷类型
    :return: ``{'人': [...], '机': [...], ...}``
    """
    subject = defect_type or "该缺陷"
    causes = {
        "人": ("作业技能", "作业人员对工艺要点理解不充分，培训与考核覆盖不足"),
        "机": ("设备状态", "设备精度与稳定性不足，点检与预防性维护执行不严"),
        "料": ("来料质量", "来料特性波动，供应商过程能力不足"),
        "法": ("作业方法", "工艺文件要求不清晰，作业标准与实际执行存在偏差"),
        "环": ("作业环境", "温湿度、清洁度等作业环境条件未受控"),
        "测": ("测量能力", "量具校准与测量系统能力不足，判定基准存在偏差"),
    }
    result: dict[str, list[dict]] = {}
    for category in FISHBONE_CATEGORIES:
        factor, cause = causes[category]
        result[category] = [
            {
                "factor": factor,
                "cause": f"{cause}（针对 {subject} 的通用分析项，需现场确认）",
                "citation_ids": [],
            }
        ]
    return result


def _fallback_capa(defect_type: str) -> list[dict]:
    """生成通用 CAPA 清单（LLM 不可用时使用）。

    :param defect_type: 缺陷类型
    :return: ``[{'action','type','owner','due','effectiveness','citation_ids'}]``
    """
    subject = defect_type or "该缺陷"
    return [
        {
            "action": f"隔离并标识当前批次 {subject} 不良品，停止流出并完成影响范围评估。",
            "type": "纠正",
            "owner": "生产/质量工程师",
            "due": "发现后 24 小时内",
            "effectiveness": "核对隔离清单与库存，确认无不合格品流出。",
            "citation_ids": [],
        },
        {
            "action": f"对 {subject} 相关工序进行全数复检，记录实测值并更新检验记录。",
            "type": "纠正",
            "owner": "检验员",
            "due": "发现后 48 小时内",
            "effectiveness": "复检记录完整，超差项全部有处置结论。",
            "citation_ids": [],
        },
        {
            "action": "对关键工序参数增加过程监控与超差报警，必要时实施首件确认。",
            "type": "预防",
            "owner": "工艺工程师",
            "due": "一周内",
            "effectiveness": "连续三批过程能力指数达标且无超差报警。",
            "citation_ids": [],
        },
        {
            "action": "修订对应作业指导书与检验规范，补充判定示例并组织培训。",
            "type": "预防",
            "owner": "质量工程师",
            "due": "两周内",
            "effectiveness": "文件发布并完成培训考核记录归档。",
            "citation_ids": [],
        },
        {
            "action": "将该缺陷纳入月度质量回顾与趋势监控，跟踪同类缺陷再发率。",
            "type": "预防",
            "owner": "质量经理",
            "due": "一个月内",
            "effectiveness": "连续两个月同类缺陷再发率低于目标值。",
            "citation_ids": [],
        },
    ]


#: 公开别名：供其它模块复用上下文与引用构造逻辑，避免跨模块导入下划线私有符号
build_contexts = _build_contexts
citations_from_contexts = _citations_from_contexts


def analyze_defect(db: "Session | None", payload: dict) -> dict:
    """缺陷根因分析：检索判定/处置条款 -> LLM 生成 5Why + 鱼骨图 + 根因 + CAPA。

    返回结构::

        {
          "defect_type": str,
          "phenomenon": str,
          "five_why": [{"step","reason","citation_ids"}],
          "fishbone": {"人": [{"factor","cause","citation_ids"}], ...},
          "root_cause": str,
          "capa": [{"action","type","owner","due","effectiveness","citation_ids"}],
          "citations": [...],
          "degraded": bool
        }

    LLM 返回为空或解析失败时使用本地模板兜底（兜底内容不带引用），
    并置 ``degraded=True``。

    :param db: 数据库会话
    :param payload: 请求载荷（defect_type / phenomenon / kb_ids 等）
    :return: 缺陷分析结果
    """
    data = dict(payload or {})
    defect_type = str(data.get("defect_type") or "").strip()
    phenomenon = str(data.get("phenomenon") or "").strip()
    kb_ids = data.get("kb_ids") or None
    query_parts = [defect_type, phenomenon, "缺陷判定 处置措施 不合格品 根因分析"]
    query = " ".join(part for part in query_parts if part).strip()

    contexts: list[dict] = []
    try:
        from app.services.rag.retriever import retrieve

        contexts = _build_contexts(retrieve(db, query, kb_ids))
    except Exception as exc:
        logger.warning("缺陷分析检索失败（降级为空上下文）：%s", exc)
        contexts = []

    raw: dict = {}
    try:
        from app.services.rag.llm import get_llm_client
        from app.services.rag.prompts import defect_analysis_messages

        messages = defect_analysis_messages(data, contexts)
        result = get_llm_client().chat_json(messages)
        if isinstance(result, dict):
            raw = result
        else:
            logger.warning("缺陷分析返回格式非法，使用本地兜底")
    except Exception as exc:
        logger.warning("缺陷分析大模型调用失败（使用本地兜底）：%s", exc)
        raw = {}

    five_why = _normalize_five_why(raw.get("five_why"))
    fishbone = _normalize_fishbone(raw.get("fishbone"))
    capa = _normalize_capa(raw.get("capa"))
    root_cause = str(raw.get("root_cause") or raw.get("root_cause_analysis") or "").strip()

    degraded = not bool(raw)
    if not five_why:
        five_why = _fallback_five_why(defect_type, phenomenon)
        degraded = True
    if not any(fishbone.values()):
        fishbone = _fallback_fishbone(defect_type)
        degraded = True
    if not capa:
        capa = _fallback_capa(defect_type)
        degraded = True
    if not root_cause:
        root_cause = (
            "知识库中未找到相关规定，需现场结合 5Why 与鱼骨图确认根本原因。"
        )
        degraded = True

    return {
        "defect_type": defect_type,
        "phenomenon": phenomenon,
        "five_why": five_why,
        "fishbone": fishbone,
        "root_cause": root_cause,
        "capa": capa,
        "citations": _citations_from_contexts(contexts),
        "degraded": degraded,
    }


def _load_inspection(db: "Session | None", payload: dict) -> Any:
    """按 payload 中的 inspection_id 加载检验批次。

    :param db: 数据库会话
    :param payload: 请求载荷
    :return: Inspection 对象；无法加载时返回 None
    """
    extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
    inspection_id = (
        payload.get("inspection_id")
        or extra.get("inspection_id")
        or payload.get("id")
    )
    if not inspection_id or db is None:
        return None
    try:
        from app.db.models import Inspection

        return db.get(Inspection, str(inspection_id))
    except Exception as exc:
        logger.warning("加载检验批次失败（inspection_id=%s）：%s", inspection_id, exc)
        return None


def _load_defect_analysis(db: "Session | None", inspection_id: Any) -> Any:
    """加载与检验批次关联的最新一次缺陷分析。

    :param db: 数据库会话
    :param inspection_id: 检验批次 ID
    :return: DefectAnalysis 对象或 None
    """
    if not inspection_id or db is None:
        return None
    try:
        from app.db.models import DefectAnalysis

        return (
            db.query(DefectAnalysis)
            .filter(DefectAnalysis.inspection_id == str(inspection_id))
            .order_by(DefectAnalysis.created_at.desc())
            .first()
        )
    except Exception as exc:
        logger.warning("加载缺陷分析失败（inspection_id=%s）：%s", inspection_id, exc)
        return None


def _item_judgment(item: Any) -> str:
    """获取检验项判定结果，缺失时用 SPC 规则重新判定。

    :param item: 检验项对象
    :return: ``ok`` / ``ng`` / ``pending``
    """
    judgment = str(getattr(item, "judgment", "") or "").strip().lower()
    if judgment in {"ok", "ng", "pending"}:
        return judgment
    return judge_item(
        getattr(item, "measured", None),
        getattr(item, "nominal", None),
        getattr(item, "tol_lower", None),
        getattr(item, "tol_upper", None),
    )


def _collect_hard_data(
    db: "Session | None", inspection: Any, defect_analysis: Any
) -> dict:
    """用本地代码计算报告所需的硬数据（避免 LLM 编造数字）。

    :param db: 数据库会话
    :param inspection: Inspection 对象或 None
    :param defect_analysis: DefectAnalysis 对象或 None
    :return: 硬数据字典
    """
    from app.services.quality.spc import _load_items

    data: dict[str, Any] = {
        "inspection": {},
        "summary": {"total": 0, "ok": 0, "ng": 0, "pass_rate": 0.0},
        "characteristics": [],
        "defect_top": [],
        "ng_items": [],
        "violations": [],
        "defect_analysis": {},
    }
    if inspection is None:
        return data

    data["inspection"] = {
        "id": str(getattr(inspection, "id", "") or ""),
        "code": str(getattr(inspection, "code", "") or ""),
        "product": str(getattr(inspection, "product", "") or ""),
        "product_no": str(getattr(inspection, "product_no", "") or ""),
        "line": str(getattr(inspection, "line", "") or ""),
        "batch_no": str(getattr(inspection, "batch_no", "") or ""),
        "quantity": getattr(inspection, "quantity", 0) or 0,
        "operator": str(getattr(inspection, "operator", "") or ""),
    }

    analysis = analyze_inspection(db, inspection)
    data["summary"] = analysis["summary"]
    data["characteristics"] = analysis["characteristics"]

    items = _load_items(db, inspection)
    counter: dict[str, int] = {}
    ng_items: list[dict] = []
    for item in items:
        defect_type = str(getattr(item, "defect_type", "") or "").strip()
        if defect_type:
            counter[defect_type] = counter.get(defect_type, 0) + 1
        if _item_judgment(item) != "ng":
            continue
        ng_items.append(
            {
                "characteristic": str(getattr(item, "characteristic", "") or ""),
                "measured": getattr(item, "measured", None),
                "nominal": getattr(item, "nominal", None),
                "tol_lower": getattr(item, "tol_lower", None),
                "tol_upper": getattr(item, "tol_upper", None),
                "unit": str(getattr(item, "unit", "") or ""),
                "defect_type": defect_type,
                "defect_level": str(getattr(item, "defect_level", "") or ""),
                "note": str(getattr(item, "note", "") or ""),
            }
        )
    ng_total = max(1, int(data["summary"].get("ng", 0)))
    data["defect_top"] = [
        {
            "defect_type": defect_type,
            "count": count,
            "ratio": round(count / ng_total * 100.0, 2),
        }
        for defect_type, count in sorted(
            counter.items(), key=lambda pair: (-pair[1], pair[0])
        )[:10]
    ]
    data["ng_items"] = ng_items[:200]
    for characteristic in data["characteristics"]:
        for violation in characteristic.get("violations", []):
            entry = dict(violation)
            entry["characteristic"] = characteristic.get("characteristic", "")
            data["violations"].append(entry)

    if defect_analysis is not None:
        data["defect_analysis"] = {
            "defect_type": str(getattr(defect_analysis, "defect_type", "") or ""),
            "phenomenon": str(getattr(defect_analysis, "phenomenon", "") or ""),
            "five_why": list(getattr(defect_analysis, "five_why", None) or []),
            "fishbone": dict(getattr(defect_analysis, "fishbone", None) or {}),
            "root_cause": str(getattr(defect_analysis, "root_cause", "") or ""),
            "capa": list(getattr(defect_analysis, "capa", None) or []),
        }
    return data


def _section(
    key: str,
    title: str,
    body: str = "",
    bullets: list[str] | None = None,
    table: dict | None = None,
) -> dict:
    """构造一个报告章节。

    :param key: 章节标识
    :param title: 章节标题
    :param body: 正文
    :param bullets: 要点列表
    :param table: 表格结构
    :return: 章节 dict
    """
    return {
        "key": key,
        "title": title,
        "body": str(body or "").strip(),
        "bullets": [str(item).strip() for item in (bullets or []) if str(item).strip()],
        "table": table,
    }


def _extract_llm_text(raw: Any, key: str) -> str:
    """从 LLM 返回结果中取出某个章节的文本。

    兼容 ``{'D1': '...'}``、``{'sections': {'D1': '...'}}``、
    ``{'sections': [{'key':'D1','content':'...'}]}``、``{'content': {'D1': '...'}}`` 等写法。

    :param raw: LLM 返回的 dict
    :param key: 章节标识
    :return: 章节文本；未找到时返回空字符串
    """
    if not isinstance(raw, dict):
        return ""
    candidates: list[dict] = []
    sections = raw.get("sections")
    if isinstance(sections, dict):
        candidates.append(sections)
    elif isinstance(sections, list):
        for item in sections:
            if not isinstance(item, dict):
                continue
            item_key = str(item.get("key") or item.get("name") or "").strip().upper()
            if item_key == key.upper():
                for field in ("content", "body", "text", "description"):
                    value = item.get(field)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
    content = raw.get("content")
    if isinstance(content, dict):
        candidates.append(content)
    candidates.append(raw)
    for container in candidates:
        if key not in container:
            continue
        value = container[key]
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            for field in ("content", "body", "text", "description"):
                inner = value.get(field)
                if isinstance(inner, str) and inner.strip():
                    return inner.strip()
    return ""


def _extract_llm_list(raw: Any, key: str) -> list[str]:
    """从 LLM 返回结果中取出某个章节的要点列表。

    :param raw: LLM 返回的 dict
    :param key: 章节标识
    :return: 要点字符串列表
    """
    text = _extract_llm_text(raw, key)
    if not text:
        return []
    lines = [line.strip(" -·\t") for line in text.splitlines()]
    return [line for line in lines if line]


def _summary_table(data: dict) -> dict | None:
    """构造检验汇总表格。

    :param data: 硬数据
    :return: 表格结构或 None
    """
    inspection = data.get("inspection") or {}
    summary = data.get("summary") or {}
    if not inspection:
        return None
    return {
        "columns": [
            "检验单号",
            "产品",
            "产线",
            "批次",
            "数量",
            "检验项数",
            "合格",
            "不合格",
            "合格率(%)",
        ],
        "rows": [
            [
                inspection.get("code", ""),
                inspection.get("product", ""),
                inspection.get("line", ""),
                inspection.get("batch_no", ""),
                inspection.get("quantity", 0),
                summary.get("total", 0),
                summary.get("ok", 0),
                summary.get("ng", 0),
                summary.get("pass_rate", 0.0),
            ]
        ],
    }


def _capability_table(data: dict) -> dict | None:
    """构造过程能力表格。

    :param data: 硬数据
    :return: 表格结构或 None
    """
    characteristics = data.get("characteristics") or []
    if not characteristics:
        return None
    rows = []
    for item in characteristics:
        cp = item.get("cp")
        cpk = item.get("cpk")
        rows.append(
            [
                item.get("characteristic", ""),
                item.get("unit", ""),
                len(item.get("points") or []),
                round(float(item.get("mean") or 0.0), 4),
                round(float(item.get("std") or 0.0), 4),
                "-" if cp is None else round(float(cp), 4),
                "-" if cpk is None else round(float(cpk), 4),
                round(float(item.get("ppm") or 0.0), 1),
                item.get("out_of_spec", 0),
            ]
        )
    return {
        "columns": [
            "检验特性",
            "单位",
            "样本数",
            "均值",
            "标准差",
            "CP",
            "CPK",
            "PPM",
            "超差数",
        ],
        "rows": rows,
    }


def _violation_table(data: dict) -> dict | None:
    """构造控制图违规点表格。

    :param data: 硬数据
    :return: 表格结构或 None
    """
    violations = data.get("violations") or []
    if not violations:
        return None
    return {
        "columns": ["检验特性", "规则", "说明"],
        "rows": [
            [
                item.get("characteristic", ""),
                item.get("rule", ""),
                item.get("description", ""),
            ]
            for item in violations
        ],
    }


def _defect_top_table(data: dict) -> dict | None:
    """构造不良类型 Top 表格。

    :param data: 硬数据
    :return: 表格结构或 None
    """
    rows = data.get("defect_top") or []
    if not rows:
        return None
    return {
        "columns": ["缺陷类型", "数量", "占比(%)"],
        "rows": [
            [item.get("defect_type", ""), item.get("count", 0), item.get("ratio", 0.0)]
            for item in rows
        ],
    }


def _ng_items_table(data: dict) -> dict | None:
    """构造判定明细（不合格项）表格。

    :param data: 硬数据
    :return: 表格结构或 None
    """
    items = data.get("ng_items") or []
    if not items:
        return None
    rows = []
    for index, item in enumerate(items, start=1):
        rows.append(
            [
                index,
                item.get("characteristic", ""),
                item.get("measured", ""),
                item.get("nominal", ""),
                item.get("tol_lower", ""),
                item.get("tol_upper", ""),
                item.get("unit", ""),
                item.get("defect_type", ""),
                item.get("defect_level", ""),
                item.get("note", ""),
            ]
        )
    return {
        "columns": [
            "序号",
            "检验特性",
            "实测值",
            "标称值",
            "下限",
            "上限",
            "单位",
            "缺陷类型",
            "缺陷等级",
            "备注",
        ],
        "rows": rows,
    }


def _five_why_bullets(five_why: Any) -> list[str]:
    """把 5Why 列表转成要点。

    :param five_why: 5Why 列表
    :return: 要点字符串列表
    """
    bullets: list[str] = []
    for index, item in enumerate(five_why or [], start=1):
        if isinstance(item, dict):
            step = item.get("step", index)
            reason = str(item.get("reason") or "").strip()
        else:
            step = index
            reason = str(item).strip()
        if not reason:
            continue
        bullets.append(f"第{step}问：{reason}")
    return bullets


def _fishbone_table(fishbone: Any) -> dict | None:
    """把鱼骨图转成表格。

    :param fishbone: 鱼骨图 dict
    :return: 表格结构或 None
    """
    if not isinstance(fishbone, dict) or not fishbone:
        return None
    rows: list[list[str]] = []
    for category in FISHBONE_CATEGORIES:
        entries = fishbone.get(category) or []
        if not isinstance(entries, (list, tuple)):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                factor = str(entry.get("factor") or "").strip()
                cause = str(entry.get("cause") or "").strip()
            else:
                factor = category
                cause = str(entry).strip()
            if not factor and not cause:
                continue
            rows.append([category, factor, cause])
    if not rows:
        return None
    return {"columns": ["类别", "因素", "可能原因"], "rows": rows}


def _capa_table(capa: Any) -> dict | None:
    """把 CAPA 清单转成表格。

    :param capa: CAPA 列表
    :return: 表格结构或 None
    """
    rows: list[list[str]] = []
    for item in capa or []:
        if isinstance(item, dict):
            rows.append(
                [
                    str(item.get("type") or ""),
                    str(item.get("action") or ""),
                    str(item.get("owner") or ""),
                    str(item.get("due") or ""),
                    str(item.get("effectiveness") or ""),
                ]
            )
    if not rows:
        return None
    return {
        "columns": ["类型", "措施", "责任人", "完成期限", "有效性验证"],
        "rows": rows,
    }


def _build_8d_sections(raw: Any, data: dict, defect_analysis: dict) -> list[dict]:
    """构造 8D 报告章节（D1~D8）。

    :param raw: LLM 返回内容
    :param data: 硬数据
    :param defect_analysis: 缺陷分析数据
    :return: 章节列表
    """
    inspection = data.get("inspection") or {}
    summary = data.get("summary") or {}
    root_cause = str(defect_analysis.get("root_cause") or "").strip()
    return [
        _section(
            "D1",
            "D1 团队",
            _extract_llm_text(raw, "D1")
            or "组建由工艺、质量、生产、设备及供应商代表组成的 8D 专项小组，"
            "明确组长、组员职责、行动项与完成时限。",
        ),
        _section(
            "D2",
            "D2 问题描述",
            _extract_llm_text(raw, "D2")
            or (
                (
                    f"检验单 {inspection.get('code', '')}（产品 {inspection.get('product', '')}，"
                    f"产线 {inspection.get('line', '')}，批次 {inspection.get('batch_no', '')}）"
                    f"共检验 {summary.get('total', 0)} 项，合格 {summary.get('ok', 0)} 项，"
                    f"不合格 {summary.get('ng', 0)} 项，合格率 {summary.get('pass_rate', 0.0)}%。"
                )
                if inspection
                else "本次报告未关联检验批次，请在生成报告前补充检验单信息。"
            ),
            table=_summary_table(data),
        ),
        _section(
            "D3",
            "D3 临时遏制措施",
            _extract_llm_text(raw, "D3")
            or "对在制品与库存品实施隔离、标识与全数筛选，停止流出；"
            "必要时启动供应商端遏制措施，并保留追溯记录。",
        ),
        _section(
            "D4",
            "D4 根本原因",
            _extract_llm_text(raw, "D4")
            or root_cause
            or "知识库中未找到相关规定，需现场结合 5Why 与鱼骨图确认根本原因。",
            bullets=_five_why_bullets(defect_analysis.get("five_why")),
            table=_fishbone_table(defect_analysis.get("fishbone")),
        ),
        _section(
            "D5",
            "D5 永久纠正措施",
            _extract_llm_text(raw, "D5")
            or "制定永久纠正措施，并同步修订工艺文件、检验规范与作业指导书。",
            table=_capa_table(defect_analysis.get("capa")),
        ),
        _section(
            "D6",
            "D6 实施验证",
            _extract_llm_text(raw, "D6")
            or "对纠正措施实施后的连续批次进行效果验证，确认同类缺陷不再发生且过程能力达标。",
        ),
        _section(
            "D7",
            "D7 预防再发",
            _extract_llm_text(raw, "D7")
            or "更新 PFMEA 与控制计划，将该缺陷模式纳入过程审核、作业文件与培训教材。",
        ),
        _section(
            "D8",
            "D8 关闭与表彰",
            _extract_llm_text(raw, "D8")
            or "确认措施有效、文件归档后关闭 8D，并对相关团队进行表彰与经验推广。",
        ),
    ]


def _build_spc_sections(raw: Any, data: dict) -> list[dict]:
    """构造 SPC 报告章节。

    :param raw: LLM 返回内容
    :param data: 硬数据
    :return: 章节列表
    """
    characteristics = data.get("characteristics") or []
    violations = data.get("violations") or []
    bullets = _extract_llm_list(raw, "action")
    if not bullets:
        bullets = [
            "优先排查超出控制限的失控点，确认工艺参数与设备状态受控后重新评估过程能力。",
            "对过程能力不足的检验特性，缩短抽样间隔并增加过程监控与首件确认。",
            "将控制图判异结果纳入班组日常点检与质量看板，实现异常闭环。",
        ]
    return [
        _section(
            "overview",
            "数据概览",
            _extract_llm_text(raw, "overview")
            or f"本次统计覆盖 {len(characteristics)} 个检验特性，"
            "均值与标准差由本地代码按样本标准差（n-1）计算（见下表）。",
            table=_capability_table(data),
        ),
        _section(
            "capability",
            "过程能力(CPK)",
            _extract_llm_text(raw, "capability")
            or "CP、CPK 与 PPM 由本地代码计算：CP 需要上下规格限齐全，"
            "PPM 采用正态近似估算（见下表）。",
            table=_capability_table(data),
        ),
        _section(
            "chart",
            "控制图结论",
            _extract_llm_text(raw, "chart")
            or (
                f"本次共检出 {len(violations)} 个控制图判异点，明细见下表。"
                if violations
                else "本次未检出控制图判异点，过程处于统计受控状态。"
            ),
            table=_violation_table(data),
        ),
        _section("action", "改善建议", "", bullets=bullets),
    ]


def _build_inspection_sections(raw: Any, data: dict) -> list[dict]:
    """构造检验汇总报告章节。

    :param raw: LLM 返回内容
    :param data: 硬数据
    :return: 章节列表
    """
    summary = data.get("summary") or {}
    defects = data.get("defect_top") or []
    top_text = "、".join(
        f"{item.get('defect_type', '')}（{item.get('count', 0)} 件）" for item in defects[:3]
    )
    return [
        _section(
            "summary",
            "检验汇总",
            _extract_llm_text(raw, "summary")
            or (
                f"本批次共检验 {summary.get('total', 0)} 项，合格 {summary.get('ok', 0)} 项，"
                f"不合格 {summary.get('ng', 0)} 项，合格率 {summary.get('pass_rate', 0.0)}%（见下表）。"
            ),
            table=_summary_table(data),
        ),
        _section(
            "defect_top",
            "不良 Top",
            _extract_llm_text(raw, "defect_top")
            or (
                f"不良类型集中在：{top_text}，占比按不合格检验项统计（见下表）。"
                if top_text
                else "本批次未登记缺陷类型，建议补充缺陷代码以便统计与趋势分析。"
            ),
            table=_defect_top_table(data),
        ),
        _section(
            "detail",
            "判定明细",
            _extract_llm_text(raw, "detail")
            or "以下列出判定为不合格的检验项明细，含实测值、规格与缺陷分类（见下表）。",
            table=_ng_items_table(data),
        ),
        _section(
            "conclusion",
            "结论",
            _extract_llm_text(raw, "conclusion")
            or "结论：不合格项须完成遏制与纠正措施并复检合格后方可放行；"
            "同时将主要不良模式纳入趋势监控，防止再发。",
        ),
    ]


def _build_capa_sections(raw: Any, data: dict, defect_analysis: dict) -> list[dict]:
    """构造 CAPA 报告章节。

    :param raw: LLM 返回内容
    :param data: 硬数据
    :param defect_analysis: 缺陷分析数据
    :return: 章节列表
    """
    inspection = data.get("inspection") or {}
    defect_type = str(defect_analysis.get("defect_type") or "").strip()
    phenomenon = str(defect_analysis.get("phenomenon") or "").strip()
    root_cause = str(defect_analysis.get("root_cause") or "").strip()
    return [
        _section(
            "issue",
            "问题描述",
            _extract_llm_text(raw, "issue")
            or (
                f"缺陷类型：{defect_type or '未填写'}；缺陷现象：{phenomenon or '未填写'}；"
                f"关联检验单 {inspection.get('code', '')}（批次 {inspection.get('batch_no', '')}）。"
            ),
            table=_summary_table(data),
        ),
        _section(
            "root_cause",
            "根因分析",
            _extract_llm_text(raw, "root_cause")
            or root_cause
            or "知识库中未找到相关规定，需现场结合 5Why 与鱼骨图确认根本原因。",
            bullets=_five_why_bullets(defect_analysis.get("five_why")),
            table=_fishbone_table(defect_analysis.get("fishbone")),
        ),
        _section(
            "action",
            "纠正预防措施",
            _extract_llm_text(raw, "action")
            or "纠正措施用于消除已发生问题，预防措施用于防止再发（见下表）。",
            table=_capa_table(defect_analysis.get("capa")),
        ),
        _section(
            "verify",
            "验证方式",
            _extract_llm_text(raw, "verify")
            or "有效性验证方式：连续若干批次无同类缺陷再发、过程能力指数达标、"
            "相关文件修订发布并完成培训考核记录归档。",
        ),
    ]


def _build_sections(report_type: str, raw: Any, data: dict) -> list[dict]:
    """按报告类型分发章节构造。

    :param report_type: 报告类型
    :param raw: LLM 返回内容
    :param data: 硬数据
    :return: 章节列表
    """
    defect_analysis = data.get("defect_analysis") or {}
    if report_type == "8d":
        return _build_8d_sections(raw, data, defect_analysis)
    if report_type == "spc":
        return _build_spc_sections(raw, data)
    if report_type == "inspection":
        return _build_inspection_sections(raw, data)
    return _build_capa_sections(raw, data, defect_analysis)


#: 各报告类型的检索关键词
REPORT_QUERIES: dict[str, str] = {
    "8d": "8D 报告 团队 问题描述 临时遏制 根本原因 永久纠正措施 实施验证 预防再发 关闭",
    "spc": "SPC 控制图 X-bar R 图 过程能力 CPK PPM 计量型数据 判异规则",
    "inspection": "检验记录 判定规则 不合格品 缺陷分类 处置要求 放行",
    "capa": "纠正预防措施 CAPA 有效性验证 8D 根因分析 责任分工",
}


def _report_query(report_type: str, payload: dict, data: dict) -> str:
    """构造报告检索用的查询串。

    :param report_type: 报告类型
    :param payload: 请求载荷
    :param data: 硬数据
    :return: 检索查询串
    """
    parts = [REPORT_QUERIES.get(report_type, "质量报告 判定 处置")]
    for key in ("defect_type", "phenomenon", "product", "product_no", "line", "batch_no"):
        value = str(payload.get(key) or "").strip()
        if value:
            parts.append(value)
    inspection = data.get("inspection") or {}
    for key in ("code", "product", "product_no", "batch_no"):
        value = str(inspection.get(key) or "").strip()
        if value:
            parts.append(value)
    return " ".join(parts)


def generate_report(
    db: "Session | None",
    report_type: str,
    payload: dict,
    kb_ids: list[str] | None = None,
) -> dict:
    """生成质量报告内容。

    report_type 支持 ``8d`` / ``spc`` / ``inspection`` / ``capa``：

    - 8D：D1 团队、D2 问题描述、D3 临时遏制、D4 根本原因、D5 永久纠正措施、
      D6 实施验证、D7 预防再发、D8 关闭与表彰；
    - SPC：数据概览 / 过程能力(CPK) / 控制图结论 / 改善建议；
    - inspection：检验汇总 / 不良 Top / 判定明细 / 结论；
    - capa：问题描述 / 根因分析 / 纠正预防措施 / 验证方式。

    检验汇总、不良 Top、CPK、控制图违规点等硬数据由本地代码计算并写入章节表格，
    大模型只负责解释与建议；大模型不可用时使用本地模板生成全文并标记 ``degraded=True``。

    :param db: 数据库会话
    :param report_type: 报告类型
    :param payload: 报告载荷（title / inspection_id / extra 等）
    :param kb_ids: 限定检索的知识库 ID 列表
    :return: ``{'content': {...}, 'markdown': str, 'citations': [...], 'degraded': bool}``
    """
    kind = str(report_type or "8d").strip().lower()
    if kind not in REPORT_TYPES:
        raise ValueError(f"不支持的报告类型：{report_type}（可选：{', '.join(REPORT_TYPES)}）")

    incoming = dict(payload or {})
    extra = incoming.get("extra") if isinstance(incoming.get("extra"), dict) else {}
    merged: dict[str, Any] = {}
    merged.update(incoming)
    merged.pop("extra", None)
    for key, value in extra.items():
        merged.setdefault(key, value)
    merged["report_type"] = kind

    inspection = _load_inspection(db, merged)
    inspection_id = getattr(inspection, "id", None) or merged.get("inspection_id")
    defect_analysis = _load_defect_analysis(db, inspection_id)
    hard = _collect_hard_data(db, inspection, defect_analysis)

    contexts: list[dict] = []
    try:
        from app.services.rag.retriever import retrieve

        contexts = _build_contexts(retrieve(db, _report_query(kind, merged, hard), kb_ids))
    except Exception as exc:
        logger.warning("质量报告检索失败（降级为空上下文）：%s", exc)
        contexts = []

    raw: dict = {}
    try:
        from app.services.rag.llm import get_llm_client
        from app.services.rag.prompts import report_messages

        llm_payload = dict(merged)
        llm_payload["data"] = hard
        messages = report_messages(kind, llm_payload, contexts)
        result = get_llm_client().chat_json(messages)
        if isinstance(result, dict):
            raw = result
        else:
            logger.warning("质量报告返回格式非法，使用本地模板")
    except Exception as exc:
        logger.warning("质量报告大模型调用失败（使用本地模板）：%s", exc)
        raw = {}

    title = str(merged.get("title") or f"{kind.upper()} 质量报告").strip()
    sections = _build_sections(kind, raw, hard)
    content = {
        "title": title,
        "report_type": kind,
        "summary": hard.get("summary", {}),
        "data": hard,
        "sections": sections,
    }
    citations = _citations_from_contexts(contexts)
    markdown = report_to_markdown({"content": content, "citations": citations})
    return {
        "content": content,
        "markdown": markdown,
        "citations": citations,
        "degraded": not bool(raw),
    }
