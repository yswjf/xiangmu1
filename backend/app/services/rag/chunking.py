"""文档切分：Markdown 标题层级切分 + 字符窗口滑动分块。

对外暴露：
- :class:`TextChunk`  分块数据结构
- :func:`split_sections`  按 Markdown 标题（# ~ ######）切分，返回 [(标题路径, 正文)]
- :func:`chunk_text`     在标题内部按字符窗口滑动切分，生成全局连续的 TextChunk 列表
- :func:`tokenize_text`  jieba 分词工具，供 embedding / store 复用
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.config import settings

# 标题行：`#`~`######` 后跟空格与标题文本
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
# 代码围栏（``` 或 ~~~）
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


@dataclass(slots=True)
class TextChunk:
    """一个可检索、可嵌入的文本块。"""

    content: str
    ordinal: int
    section: str  # 标题路径，如 "3.2 表面粗糙度"
    page: int
    token_count: int


def tokenize_text(text: str) -> list[str]:
    """使用 jieba 对文本分词，返回去空白后的词列表。

    jieba 采用惰性导入（首次调用时载入词典），避免在模块 import 阶段产生额外开销。
    """
    if not text:
        return []
    import jieba  # 惰性导入：仅在真正需要分词时加载词典

    return [word.strip() for word in jieba.lcut(text) if word and word.strip()]


def split_sections(text: str) -> list[tuple[str, str]]:
    """按 Markdown 标题层级切分文档。

    返回 ``[(标题路径, 正文)]``；标题路径由各级标题用 ``" > "`` 连接，
    例如 ``"3 检验要求 > 3.2 表面粗糙度"``。当整篇文档没有任何标题时，
    返回 ``[("", text)]``。代码围栏（``` / ~~~）内的 ``#`` 不会被识别为标题。
    """
    if not text:
        return [("", "")]

    lines = text.splitlines()
    sections: list[tuple[str, str]] = []
    # 标题栈：(级别, 标题文本)
    stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    in_fence = False
    fence_marker = ""

    def _flush() -> None:
        """把缓冲区中的正文落盘为一个 section。"""
        body = "\n".join(buffer).strip()
        if body:
            path = " > ".join(title for _, title in stack)
            sections.append((path, body))
        buffer.clear()

    for line in lines:
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            buffer.append(line)
            continue

        heading_match = None if in_fence else _HEADING_RE.match(line)
        if heading_match is not None:
            _flush()
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            # 弹出所有层级 >= 当前级别的旧标题
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            continue

        buffer.append(line)

    _flush()

    if not sections:
        return [("", text)]
    return sections


def chunk_text(
    text: str,
    chunk_size: int | None = None,
    overlap: int | None = None,
) -> list[TextChunk]:
    """按 Markdown 标题层级切块；同一标题下内容超长时按字符窗口滑动切分。

    相邻块保留 ``overlap`` 个字符的重叠；``ordinal`` 在整篇文档内全局连续递增；
    ``token_count`` 用 ``len(content) // 2 + 1`` 近似；空内容块会被跳过。

    :param text: 原始 Markdown 文本
    :param chunk_size: 字符窗口大小，默认取 ``settings.chunk_size``
    :param overlap: 相邻块重叠字符数，默认取 ``settings.chunk_overlap``
    """
    size = int(chunk_size if chunk_size is not None else settings.chunk_size)
    if size <= 0:
        raise ValueError("chunk_size 必须为正整数")

    raw_overlap = int(overlap if overlap is not None else settings.chunk_overlap)
    if raw_overlap < 0:
        raw_overlap = 0
    # 重叠不能覆盖整个窗口，否则会死循环
    if raw_overlap >= size:
        raw_overlap = size - 1

    step = size - raw_overlap
    chunks: list[TextChunk] = []
    ordinal = 0

    for section, body in split_sections(text):
        body = body.strip()
        if not body:
            continue
        start = 0
        length = len(body)
        while start < length:
            piece = body[start : start + size].strip()
            if piece:
                ordinal += 1
                chunks.append(
                    TextChunk(
                        content=piece,
                        ordinal=ordinal,
                        section=section,
                        page=0,
                        token_count=len(piece) // 2 + 1,
                    )
                )
            if start + size >= length:
                break
            start += step

    return chunks
