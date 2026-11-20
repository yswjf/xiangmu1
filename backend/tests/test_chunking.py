'''切块策略单元测试（不依赖数据库与模型）。'''
from __future__ import annotations

from app.services.rag.chunking import chunk_text, split_sections, tokenize_text


def test_split_sections_keeps_heading_path():
    text = '# 总则\n\n内容一\n\n## 3.2 极限偏差\n\n内容二\n'
    sections = split_sections(text)
    titles = [title for title, _ in sections]
    assert any('3.2 极限偏差' in title for title in titles)
    assert any('总则' in title for title in titles)


def test_split_sections_ignores_code_fence():
    text = '# 标题\n\n```python\n# 这是注释不是标题\nprint(1)\n```\n\n正文\n'
    sections = split_sections(text)
    assert all('这是注释不是标题' not in title for title, _ in sections)


def test_chunk_text_respects_size_and_overlap():
    body = '甲' * 1200
    chunks = chunk_text(body, chunk_size=500, overlap=100)
    assert len(chunks) > 1
    assert all(len(chunk.content) <= 500 for chunk in chunks)
    assert chunks[0].ordinal == 1
    assert [chunk.ordinal for chunk in chunks] == list(range(1, len(chunks) + 1))


def test_chunk_text_overlaps_adjacent_chunks():
    body = ''.join(chr(65 + (index % 26)) for index in range(600))
    chunks = chunk_text(body, chunk_size=200, overlap=50)
    assert len(chunks) >= 3
    tail = chunks[0].content[-50:]
    assert chunks[1].content.startswith(tail)


def test_tokenize_text_splits_chinese():
    tokens = tokenize_text('外径尺寸超差判定规则')
    assert len(tokens) >= 2
    assert '外径' in tokens or '尺寸' in tokens


def test_chunk_text_skips_empty_content():
    assert chunk_text('   \n\n  ', chunk_size=100, overlap=10) == []
