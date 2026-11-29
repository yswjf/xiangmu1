'''知识闭环：把已关闭的质量事件沉淀成可检索的知识条目。

闭环链路：不合格品单（已关闭）-> 生成案例 Markdown -> 精确去重（sha256）
-> 相似度去重（向量检索）-> 落成文档并建立向量索引 -> 之后可被问答引用。
'''
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import NCR, Document, EvalCase, KnowledgePublication, NCREvent, QaFeedback

logger = get_logger(__name__)

#: 相似度超过该阈值认为可能重复
DUPLICATE_SIMILARITY_THRESHOLD = 0.90


def build_ncr_markdown(
    ncr: dict,
    events: list[dict] | None = None,
    assessment: dict | None = None,
    impact: dict | None = None,
    citations: list[dict] | None = None,
) -> str:
    '''把不合格品单渲染成可沉淀为知识条目的 Markdown。

    :param ncr: 不合格品单信息
    :param events: 流转事件
    :param assessment: AI 处置评估
    :param impact: 影响范围分析
    :param citations: 引用列表
    :return: Markdown 文本
    '''
    ncr = ncr or {}
    assessment = assessment or {}
    impact = impact or {}
    events = events or []
    citations = citations or []

    lines: list[str] = []
    lines.append(f'# {ncr.get("code", "NCR")} {ncr.get("title", "")}'.strip())
    lines.append('')
    lines.append('## 基本信息')
    lines.append('')
    lines.append('| 项目 | 内容 |')
    lines.append('| --- | --- |')
    lines.append(f'| 产品 | {ncr.get("product", "-")} |')
    lines.append(f'| 产线 | {ncr.get("line", "-")} |')
    lines.append(f'| 批次 | {ncr.get("batch_no", "-")} |')
    lines.append(f'| 缺陷类型 | {ncr.get("defect_type", "-")} |')
    lines.append(f'| 检验特性 | {ncr.get("characteristic", "-")} |')
    lines.append(f'| 严重度 | {ncr.get("severity", "-")} |')
    lines.append(f'| 涉及数量 | {ncr.get("quantity", 0)} |')
    lines.append(f'| 不合格数量 | {ncr.get("ng_quantity", 0)} |')
    lines.append(f'| 处置方式 | {ncr.get("disposition", "-")} |')
    lines.append('')
    lines.append('## 问题描述')
    lines.append('')
    lines.append(ncr.get('phenomenon') or '（未填写）')
    lines.append('')

    lines.append('## 影响范围分析')
    lines.append('')
    lines.append((impact or {}).get('summary') or '（未计算）')
    isolation = (impact or {}).get('isolation') or {}
    if isolation:
        lines.append('')
        lines.append(f'- 建议隔离：{isolation.get("suggested_quantity", "-")} 件（{isolation.get("reason", "")}）')
    for item in (impact or {}).get('capability') or []:
        lines.append(
            f'- 特性 {item.get("characteristic")}：n={item.get("n")}，CPk={item.get("cp")}，'
            f'Cpk={item.get("cpk")}，PPM={item.get("ppm")}'
        )
    lines.append('')

    if assessment:
        lines.append('## 处置评估')
        lines.append('')
        if assessment.get('severity_reason'):
            lines.append(f'- 严重度判定：{assessment["severity"]}（{assessment["severity_reason"]}）')
        if assessment.get('disposition_reason'):
            lines.append(f'- 处置方案：{assessment.get("disposition", "-")}（{assessment["disposition_reason"]}）')
        for item in assessment.get('containment') or []:
            lines.append(f'- 临时遏制：{item}')
        for item in assessment.get('actions') or []:
            lines.append(f'- 后续动作：{item}')
        lines.append('')

    lines.append('## 处置过程')
    lines.append('')
    if events:
        lines.append('| 时间 | 状态变化 | 操作人 | 备注 |')
        lines.append('| --- | --- | --- | --- |')
        for item in events:
            lines.append(
                f'| {item.get("created_at", "")} | {item.get("from_status_label", "")} -> '
                f'{item.get("to_status_label", "")} | {item.get("actor", "")} | {item.get("note", "")} |'
            )
    else:
        lines.append('（暂无流转记录）')
    lines.append('')

    lines.append('## 根因与纠正措施')
    lines.append('')
    lines.append(ncr.get('root_cause') or '（未填写根本原因）')
    if ncr.get('disposition_note'):
        lines.append('')
        lines.append(ncr['disposition_note'])
    lines.append('')

    if citations:
        lines.append('## 依据引用')
        lines.append('')
        for item in citations:
            lines.append(
                f'- [S{item.get("index", "")}] 《{item.get("doc_title", "")}》'
                f'({item.get("doc_no", "")} {item.get("section", "")})'
            )
        lines.append('')

    return '\n'.join(lines).strip() + '\n'


def find_duplicates(
    db: Session,
    text: str,
    kb_ids: list[str] | None = None,
    top_k: int = 5,
    threshold: float = DUPLICATE_SIMILARITY_THRESHOLD,
) -> list[dict]:
    '''用稠密检索找最相似的文档，判断是否可能重复。

    :param db: 数据库会话
    :param text: 待比对文本
    :param kb_ids: 限定知识库范围
    :param top_k: 取前几条
    :param threshold: 相似度阈值
    :return: 相似文档列表
    '''
    try:
        from app.services.rag.embedding import get_embedding_provider
        from app.services.rag.store import dense_search

        vector = get_embedding_provider().embed([text or ''])[0]
        rows = dense_search(db, vector, kb_ids, top_k)
    except Exception as exc:  # noqa: BLE001 - 向量检索不可用时降级为不做相似度检测
        logger.warning('相似度检测不可用：%s', exc)
        return []

    result: list[dict] = []
    for chunk, similarity in rows:
        document = getattr(chunk, 'document', None)
        result.append(
            {
                'doc_id': chunk.doc_id,
                'title': getattr(document, 'title', '') or '',
                'doc_no': getattr(document, 'doc_no', '') or '',
                'similarity': round(float(similarity), 4),
            }
        )
    return [item for item in result if item['similarity'] >= threshold]


def publish_to_knowledge(
    db: Session,
    source_type: str,
    source_id: str,
    kb_id: str,
    title: str = '',
    actor: str = '',
    allow_duplicate: bool = False,
) -> dict:
    '''把质量事件沉淀为知识条目。

    :param db: 数据库会话
    :param source_type: 来源类型（ncr / capa / 8d）
    :param source_id: 来源记录 ID
    :param kb_id: 目标知识库 ID
    :param title: 标题
    :param actor: 操作人
    :param allow_duplicate: 疑似重复时是否仍然创建
    :return: 沉淀结果
    :raises LookupError: 来源记录不存在
    :raises ValueError: 来源状态不满足沉淀条件
    '''
    from app.services.ingest import compute_sha256, ingest_document
    from app.services.quality.ncr import NCR_STATUS_LABELS

    if source_type == 'ncr':
        ncr = db.get(NCR, source_id)
        if ncr is None:
            raise LookupError('不合格品单不存在')
        if ncr.status != 'closed':
            raise ValueError('仅已关闭的不合格品单可以沉淀为知识条目')
        events = db.scalars(
            select(NCREvent).where(NCREvent.ncr_id == ncr.id).order_by(NCREvent.created_at)
        ).all()
        markdown = build_ncr_markdown(
            {
                'code': ncr.code,
                'title': ncr.title,
                'product': ncr.product,
                'line': ncr.line,
                'batch_no': ncr.batch_no,
                'defect_type': ncr.defect_type,
                'characteristic': ncr.characteristic,
                'severity': ncr.severity,
                'quantity': ncr.quantity,
                'ng_quantity': ncr.ng_quantity,
                'disposition': ncr.disposition,
                'phenomenon': ncr.phenomenon,
                'root_cause': ncr.root_cause,
                'disposition_note': ncr.disposition_note,
            },
            [
                {
                    'created_at': item.created_at,
                    'from_status_label': NCR_STATUS_LABELS.get(item.from_status, item.from_status),
                    'to_status_label': NCR_STATUS_LABELS.get(item.to_status, item.to_status),
                    'actor': item.actor,
                    'note': item.note,
                }
                for item in events
            ],
            ncr.ai_assessment or {},
            ncr.impact or {},
            ncr.citations or [],
        )
        source_code = ncr.code
        default_title = f'{ncr.code} {ncr.title}'.strip()
    else:
        raise ValueError('暂仅支持不合格品单沉淀')

    digest = compute_sha256(markdown)
    existing = db.scalar(select(Document).where(Document.sha256 == digest))
    if existing is not None:
        publication = KnowledgePublication(
            source_type=source_type,
            source_id=source_id,
            source_code=source_code,
            title=title or default_title,
            doc_id=existing.id,
            kb_id=existing.kb_id,
            status='duplicate',
            similarity=1.0,
            duplicate_of=existing.id,
            chunk_count=existing.chunk_count,
            created_by=actor,
        )
        db.add(publication)
        db.commit()
        db.refresh(publication)
        return {
            'publication': publication_to_dict(publication),
            'document': document_to_dict(existing),
            'markdown': markdown,
            'duplicates': [{'doc_id': existing.id, 'title': existing.title, 'doc_no': existing.doc_no, 'similarity': 1.0}],
            'chunk_count': existing.chunk_count,
        }

    duplicates = find_duplicates(db, markdown, [kb_id])
    if duplicates and not allow_duplicate:
        publication = KnowledgePublication(
            source_type=source_type,
            source_id=source_id,
            source_code=source_code,
            title=title or default_title,
            kb_id=kb_id,
            status='duplicate',
            similarity=duplicates[0]['similarity'],
            duplicate_of=duplicates[0]['doc_id'],
            created_by=actor,
        )
        db.add(publication)
        db.commit()
        db.refresh(publication)
        return {
            'publication': publication_to_dict(publication),
            'document': None,
            'markdown': markdown,
            'duplicates': duplicates,
            'chunk_count': 0,
        }

    document = Document(
        kb_id=kb_id,
        title=title or default_title,
        filename=f'{source_code}.md',
        source_type='closure',
        doc_no=f'CL-{source_code}',
        version='V1.0',
        status='pending',
        raw_text=markdown,
        sha256=digest,
    )
    db.add(document)
    db.commit()
    db.refresh(document)

    chunks = 0
    try:
        chunks = ingest_document(db, document.id)
    except Exception as exc:  # noqa: BLE001 - 索引失败登记为 failed
        logger.exception('知识条目索引失败 doc_id=%s', document.id)
        publication = KnowledgePublication(
            source_type=source_type,
            source_id=source_id,
            source_code=source_code,
            title=title or default_title,
            doc_id=document.id,
            kb_id=kb_id,
            status='failed',
            similarity=duplicates[0]['similarity'] if duplicates else 0.0,
            created_by=actor,
        )
        db.add(publication)
        db.commit()
        db.refresh(publication)
        return {
            'publication': publication_to_dict(publication),
            'document': document_to_dict(document),
            'markdown': markdown,
            'duplicates': duplicates,
            'chunk_count': 0,
            'error': str(exc),
        }

    publication = KnowledgePublication(
        source_type=source_type,
        source_id=source_id,
        source_code=source_code,
        title=title or default_title,
        doc_id=document.id,
        kb_id=kb_id,
        status='published',
        similarity=duplicates[0]['similarity'] if duplicates else 0.0,
        duplicate_of=duplicates[0]['doc_id'] if duplicates else None,
        chunk_count=chunks,
        created_by=actor,
    )
    db.add(publication)
    db.commit()
    db.refresh(publication)
    logger.info('知识条目沉淀完成 source=%s doc_id=%s chunks=%s', source_code, document.id, chunks)
    return {
        'publication': publication_to_dict(publication),
        'document': document_to_dict(document),
        'markdown': markdown,
        'duplicates': duplicates,
        'chunk_count': chunks,
    }


def publication_to_dict(publication: KnowledgePublication) -> dict:
    '''把沉淀记录转成接口输出结构。'''
    return {
        'id': publication.id,
        'source_type': publication.source_type,
        'source_id': publication.source_id,
        'source_code': publication.source_code,
        'title': publication.title,
        'doc_id': publication.doc_id,
        'kb_id': publication.kb_id,
        'status': publication.status,
        'similarity': publication.similarity,
        'duplicate_of': publication.duplicate_of,
        'chunk_count': publication.chunk_count,
        'created_by': publication.created_by,
        'created_at': publication.created_at,
    }


def document_to_dict(document: Document) -> dict:
    '''把文档转成简要输出结构。'''
    return {
        'id': document.id,
        'kb_id': document.kb_id,
        'title': document.title,
        'doc_no': document.doc_no,
        'status': document.status,
        'chunk_count': document.chunk_count,
    }


def build_case_from_feedback(feedback: dict) -> dict:
    '''把问答反馈映射成评测用例字段（纯函数）。

    :param feedback: 反馈字典
    :return: 评测用例字段字典
    '''
    feedback = feedback or {}
    rating = int(feedback.get('rating') or 0)
    citations = feedback.get('citations') or []
    doc_ids = []
    for item in citations:
        doc_id = item.get('doc_id') if isinstance(item, dict) else None
        if doc_id and doc_id not in doc_ids:
            doc_ids.append(doc_id)
    return {
        'question': str(feedback.get('question') or ''),
        'expected_answer': str(feedback.get('answer') or '') if rating > 0 else '',
        'expected_keywords': [],
        'expected_doc_ids': doc_ids,
        'expected_kb_ids': [],
        'category': '反馈沉淀',
        'enabled': True,
    }


def feedback_to_eval_case(db: Session, feedback_id: str, category: str = '反馈沉淀') -> EvalCase:
    '''把一条问答反馈转成评测用例。

    :param db: 数据库会话
    :param feedback_id: 反馈 ID
    :param category: 用例分类
    :return: 新建的评测用例
    :raises LookupError: 反馈不存在
    '''
    feedback = db.get(QaFeedback, feedback_id)
    if feedback is None:
        raise LookupError('反馈不存在')
    payload = build_case_from_feedback(
        {
            'question': feedback.question,
            'answer': feedback.answer,
            'rating': feedback.rating,
            'citations': feedback.citations or [],
        }
    )
    payload['category'] = category or payload['category']
    case = EvalCase(**payload)
    db.add(case)
    db.commit()
    db.refresh(case)
    feedback.converted_case_id = case.id
    db.commit()
    logger.info('反馈已转为评测用例 feedback=%s case=%s', feedback_id, case.id)
    return case
