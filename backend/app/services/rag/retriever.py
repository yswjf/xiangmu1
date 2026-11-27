'''混合检索：稠密向量与全文关键词双路召回，RRF 融合，可选 cross-encoder 重排。'''
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import Chunk
from app.services.rag.store import dense_search, keyword_search

logger = get_logger(__name__)


@dataclass(slots=True)
class RetrievedChunk:
    '''检索结果。'''

    chunk_id: str
    doc_id: str
    doc_title: str
    doc_no: str
    section: str
    page: int
    content: str
    score: float = 0.0
    dense_rank: int | None = None
    keyword_rank: int | None = None
    rerank_score: float | None = None


def rrf_fuse(
    dense_list: list[tuple[Chunk, float]],
    keyword_list: list[tuple[Chunk, float]],
    k: int | None = None,
) -> list[tuple[Chunk, float, int | None, int | None]]:
    '''Reciprocal Rank Fusion 融合两路召回结果。

    分数公式为 score 等于 sum(1 / (k + rank))，rank 从 1 开始。

    :param dense_list: 稠密检索结果，元素为 (chunk, similarity)
    :param keyword_list: 关键词检索结果，元素为 (chunk, rank_score)
    :param k: RRF 平滑常数，默认取配置
    :return: 列表元素为 (chunk, 融合分, 稠密排名, 关键词排名)，按融合分降序
    '''
    k = k or settings.rrf_k
    scores: dict[str, float] = {}
    chunks: dict[str, Chunk] = {}
    dense_rank: dict[str, int] = {}
    keyword_rank: dict[str, int] = {}

    for rank, (chunk, _score) in enumerate(dense_list or [], start=1):
        key = chunk.id
        chunks[key] = chunk
        dense_rank[key] = rank
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)

    for rank, (chunk, _score) in enumerate(keyword_list or [], start=1):
        key = chunk.id
        chunks[key] = chunk
        keyword_rank[key] = rank
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)

    fused = [
        (chunks[key], score, dense_rank.get(key), keyword_rank.get(key))
        for key, score in scores.items()
    ]
    fused.sort(key=lambda item: item[1], reverse=True)
    return fused


_reranker = None
_reranker_failed = False


def _get_reranker():
    '''懒加载 cross-encoder 重排模型，失败时返回 None。'''
    global _reranker, _reranker_failed
    if _reranker is not None or _reranker_failed:
        return _reranker
    try:
        from sentence_transformers import CrossEncoder

        try:
            # 优先使用本地缓存，避免每次启动都访问 HuggingFace（国内镜像易被限流）
            _reranker = CrossEncoder(
                settings.rerank_model,
                local_files_only=True,
            )
        except TypeError:
            _reranker = CrossEncoder(settings.rerank_model)
    except Exception as exc:  # noqa: BLE001
        _reranker_failed = True
        logger.warning('加载 rerank 模型失败，跳过重排: %s', exc)
    return _reranker


def preload_reranker() -> bool:
    """预加载重排模型，供服务启动时后台预热调用。

    :return: 是否成功加载
    """
    return _get_reranker() is not None


def _rerank(chunks: list[RetrievedChunk], query: str) -> list[RetrievedChunk]:
    '''用 cross-encoder 对候选片段重新打分排序。'''
    reranker = _get_reranker()
    if reranker is None or not chunks:
        return chunks
    try:
        scores = reranker.predict([(query, chunk.content) for chunk in chunks])
    except Exception as exc:  # noqa: BLE001
        logger.warning('rerank 打分失败，保持原顺序: %s', exc)
        return chunks
    for chunk, score in zip(chunks, scores):
        chunk.rerank_score = float(score)
    chunks.sort(key=lambda item: item.rerank_score or 0.0, reverse=True)
    return chunks


def retrieve(
    db: Session,
    query: str,
    kb_ids: list[str] | None = None,
    top_k: int | None = None,
    use_rerank: bool | None = None,
) -> list[RetrievedChunk]:
    '''执行混合检索。

    流程：稠密召回与关键词召回各取 top_k 条，RRF 融合后按需重排，
    最终截断到 rerank_top_k（关闭重排时截断到 context_top_k）。

    :param db: 数据库会话
    :param query: 查询串
    :param kb_ids: 限定知识库范围，为空表示全部
    :param top_k: 每路召回数量
    :param use_rerank: 是否启用重排，默认取配置
    :return: 检索结果列表
    '''
    top_k = top_k or settings.retrieval_top_k
    dense_list: list[tuple[Chunk, float]] = []
    keyword_list: list[tuple[Chunk, float]] = []

    try:
        from app.services.rag.embedding import get_embedding_provider

        provider = get_embedding_provider()
        # BGE 系列官方建议在查询侧加检索指令前缀，召回质量明显优于不加
        prefix = settings.bge_query_prefix or ''
        vector = provider.embed([f'{prefix}{query or ""}'])[0]
        dense_list = dense_search(
            db, vector, kb_ids, top_k, min_similarity=settings.dense_min_similarity
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning('稠密检索不可用，退化为纯关键词检索: %s', exc)

    try:
        keyword_list = keyword_search(
            db, query or '', kb_ids, top_k, min_match=settings.keyword_min_match
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning('关键词检索失败: %s', exc)

    fused = rrf_fuse(dense_list, keyword_list, settings.rrf_k)

    results: list[RetrievedChunk] = []
    for chunk, score, dense_rank, keyword_rank in fused:
        document = getattr(chunk, 'document', None)
        results.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                doc_id=chunk.doc_id,
                doc_title=getattr(document, 'title', '') or '',
                doc_no=getattr(document, 'doc_no', '') or '',
                section=chunk.section or '',
                page=chunk.page or 0,
                content=chunk.content or '',
                score=score,
                dense_rank=dense_rank,
                keyword_rank=keyword_rank,
            )
        )

    want_rerank = settings.rerank_enabled if use_rerank is None else use_rerank
    if want_rerank:
        # 只对头部候选做交叉编码器精排：CPU 上重排耗时与候选数线性相关
        candidates = results[: settings.rerank_candidate_k]
        results = _rerank(candidates, query or '')
        return results[: settings.rerank_top_k]
    return results[: settings.context_top_k]
