'''检索与向量相关单元测试（不连数据库、不下载模型）。'''
from __future__ import annotations

import math
from types import SimpleNamespace

from app.services.rag.embedding import HashingEmbeddingProvider, fit_dim
from app.services.rag.retriever import rrf_fuse


def test_fit_dim_truncates_and_normalizes():
    vector = fit_dim([1.0, 2.0, 3.0, 4.0], 3)
    assert len(vector) == 3
    norm = math.sqrt(sum(value * value for value in vector))
    assert math.isclose(norm, 1.0, rel_tol=1e-6)


def test_fit_dim_pads_short_vector():
    vector = fit_dim([1.0], 4)
    assert len(vector) == 4
    assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0, rel_tol=1e-6)


def test_fit_dim_handles_zero_vector():
    vector = fit_dim([0.0, 0.0], 3)
    assert len(vector) == 3
    assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0, rel_tol=1e-6)


def test_hashing_provider_is_deterministic():
    provider = HashingEmbeddingProvider()
    first = provider.embed(['外径尺寸超差判定'])[0]
    second = provider.embed(['外径尺寸超差判定'])[0]
    assert first == second
    assert len(first) == provider.dim


def test_hashing_provider_distinguishes_texts():
    provider = HashingEmbeddingProvider()
    first = provider.embed(['外径尺寸超差判定'])[0]
    second = provider.embed(['表面粗糙度检验'])[0]
    assert first != second


def test_rrf_fuse_prefers_items_found_by_both_channels():
    both = SimpleNamespace(id='both')
    dense_only = SimpleNamespace(id='dense')
    keyword_only = SimpleNamespace(id='keyword')
    fused = rrf_fuse(
        [(dense_only, 0.9), (both, 0.8)],
        [(keyword_only, 0.01), (both, 0.01)],
        k=60,
    )
    order = [item[0].id for item in fused]
    assert order[0] == 'both'
    assert set(order) == {'both', 'dense', 'keyword'}


def test_rrf_fuse_records_ranks():
    item = SimpleNamespace(id='x')
    fused = rrf_fuse([(item, 0.5)], [], k=60)
    chunk, score, dense_rank, keyword_rank = fused[0]
    assert dense_rank == 1
    assert keyword_rank is None
    assert math.isclose(score, 1.0 / 61.0, rel_tol=1e-9)


def test_rrf_fuse_handles_empty_input():
    assert rrf_fuse([], [], k=60) == []
