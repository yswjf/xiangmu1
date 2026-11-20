"""文档解析：Markdown / 纯文本 / PDF / DOCX -> 纯文本。"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger(__name__)

FRONT_MATTER_RE = re.compile(r"^---\s*\n.*?\n---\s*\n", re.S)


def strip_front_matter(text: str) -> str:
    """去掉 YAML front-matter，保留正文。"""
    return FRONT_MATTER_RE.sub("", text, count=1)


def extract_text(path: str | Path) -> str:
    """按扩展名解析文件为纯文本。"""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in {".md", ".markdown"}:
        return strip_front_matter(p.read_text(encoding="utf-8", errors="ignore"))
    if suffix in {".txt", ".csv"}:
        return p.read_text(encoding="utf-8", errors="ignore")
    if suffix == ".pdf":
        return _extract_pdf(p)
    if suffix in {".docx", ".doc"}:
        return _extract_docx(p)
    # 兜底：按 utf-8 尝试读取
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        raise ValueError(f"不支持的文件格式: {suffix}") from exc


def _extract_pdf(p: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("解析 PDF 需要安装 pypdf") from exc
    reader = PdfReader(str(p))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"[第{idx}页]\n{text}")
    return "\n\n".join(pages)


def _extract_docx(p: Path) -> str:
    try:
        import docx  # python-docx
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("解析 DOCX 需要安装 python-docx") from exc
    document = docx.Document(str(p))
    lines: list[str] = []
    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = (para.style.name or "").lower()
        if style.startswith("heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            lines.append(f"{'#' * min(int(level), 6)} {text}")
        else:
            lines.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            lines.append("| " + " | ".join(cells) + " |")
    return "\n\n".join(lines)


def detect_source_type(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    return {
        ".md": "markdown",
        ".markdown": "markdown",
        ".txt": "text",
        ".csv": "csv",
        ".pdf": "pdf",
        ".docx": "docx",
        ".doc": "docx",
    }.get(suffix, "text")
