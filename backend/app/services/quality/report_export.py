"""质量报告导出：Markdown / Word(docx) / HTML。

报告内容结构（由 :func:`app.services.quality.capa.generate_report` 产出）::

    {
        "title": "报告标题",
        "report_type": "8d",
        "sections": [
            {"key": "D1", "title": "D1 团队", "body": "正文",
             "bullets": ["要点"], "table": {"columns": [...], "rows": [[...]]}}
        ]
    }

导出函数同时兼容「完整报告 dict」与「仅 content 结构 dict」两种输入。
"""

from __future__ import annotations

import html as _html
import io
from typing import Any

from app.services.quality import get_logger

logger = get_logger(__name__)

def _split_report(report: dict | None) -> tuple[dict, list[dict]]:
    """拆出报告内容与引用列表。

    :param report: 报告 dict（可含 content / markdown / citations 键）
    :return: ``(content, citations)``
    """
    data = dict(report or {})
    content = data.get("content")
    if not isinstance(content, dict):
        content = {
            key: value
            for key, value in data.items()
            if key not in {"markdown", "citations"}
        }
    citations = data.get("citations")
    if not isinstance(citations, list):
        citations = []
    return content, citations


def _sections(content: dict) -> list[dict]:
    """提取章节列表，兼容 sections 列表与键值字典两种写法。

    :param content: 报告内容结构
    :return: 章节列表
    """
    sections = content.get("sections")
    if isinstance(sections, list):
        return [item for item in sections if isinstance(item, dict)]
    result: list[dict] = []
    for key, value in content.items():
        if key in {"title", "report_type", "summary", "data", "citations"}:
            continue
        if isinstance(value, dict):
            entry = dict(value)
            entry.setdefault("key", key)
            entry.setdefault("title", key)
            result.append(entry)
        elif isinstance(value, str):
            result.append({"key": key, "title": key, "body": value})
    return result


def _table_of(section: dict) -> dict | None:
    """提取章节中的表格结构。

    :param section: 章节 dict
    :return: ``{'columns','rows'}`` 或 None
    """
    table = section.get("table")
    if not isinstance(table, dict):
        return None
    columns = [str(column) for column in (table.get("columns") or [])]
    rows = table.get("rows") or []
    if not columns and not rows:
        return None
    return {"columns": columns, "rows": [list(row) for row in rows if isinstance(row, (list, tuple))]}


def _bullets_of(section: dict) -> list[str]:
    """提取章节中的要点列表。

    :param section: 章节 dict
    :return: 要点字符串列表
    """
    bullets = section.get("bullets")
    if isinstance(bullets, str):
        bullets = [bullets]
    if not isinstance(bullets, list):
        return []
    return [str(item).strip() for item in bullets if str(item).strip()]


def _body_of(section: dict) -> str:
    """提取章节正文文本。

    :param section: 章节 dict
    :return: 正文（可能为空字符串）
    """
    body = section.get("body")
    if body is None:
        body = section.get("content")
    if body is None:
        return ""
    if isinstance(body, (list, tuple)):
        return "\n".join(f"- {item}" for item in body)
    return str(body).strip()


def _citation_line(citation: dict) -> str:
    """把一条引用渲染为 Markdown 文本。

    :param citation: 引用 dict
    :return: 形如 ``[S1] 《标题》(编号 章节, 第N页) —— 摘要`` 的文本
    """
    index = citation.get("index") or 0
    title = citation.get("doc_title") or citation.get("title") or "未命名文档"
    doc_no = citation.get("doc_no") or ""
    section = citation.get("section") or ""
    page = citation.get("page") or 0
    snippet = (citation.get("snippet") or citation.get("content") or "").strip()
    snippet = snippet.replace("\n", " ")[:200]
    location = " ".join(part for part in [doc_no, section] if part)
    line = f"[S{index}] 《{title}》"
    if location:
        line += f"({location}"
        if page:
            line += f", 第{page}页"
        line += ")"
    if snippet:
        line += f" —— {snippet}"
    return line


def report_to_markdown(report: dict) -> str:
    """把报告内容渲染为 Markdown 文本。

    :param report: 报告 dict（含 content / citations）
    :return: Markdown 全文
    """
    content, citations = _split_report(report)
    lines: list[str] = []
    title = str(content.get("title") or "质量报告")
    report_type = str(content.get("report_type") or "").strip()
    lines.append(f"# {title}")
    if report_type:
        lines.append("")
        lines.append(f"> 报告类型：`{report_type}`")
    for section in _sections(content):
        section_title = str(section.get("title") or section.get("key") or "章节")
        lines.append("")
        lines.append(f"## {section_title}")
        body = _body_of(section)
        if body:
            lines.append("")
            lines.append(body)
        bullets = _bullets_of(section)
        if bullets:
            lines.append("")
            for bullet in bullets:
                lines.append(f"- {bullet}")
        table = _table_of(section)
        if table:
            columns = table["columns"]
            lines.append("")
            if columns:
                lines.append("| " + " | ".join(columns) + " |")
                lines.append("| " + " | ".join(["---"] * len(columns)) + " |")
            for row in table["rows"]:
                cells = [str(cell).replace("|", "\\|").replace("\n", " ") for cell in row]
                lines.append("| " + " | ".join(cells) + " |")
    if citations:
        lines.append("")
        lines.append("## 引用来源")
        lines.append("")
        for citation in citations:
            if isinstance(citation, dict):
                lines.append(f"- {_citation_line(citation)}")
    return "\n".join(lines).strip() + "\n"


def _add_docx_table(document: Any, table: dict) -> None:
    """向 Word 文档追加一个表格。

    :param document: python-docx Document 对象
    :param table: ``{'columns','rows'}``
    """
    columns = table.get("columns") or []
    rows = table.get("rows") or []
    width = max(len(columns), max((len(row) for row in rows), default=0))
    if width == 0:
        return
    doc_table = document.add_table(rows=1, cols=width)
    try:
        doc_table.style = "Table Grid"
    except Exception:  # pragma: no cover - 样式缺失时退化为默认样式
        pass
    header = doc_table.rows[0].cells
    for index in range(width):
        header[index].text = str(columns[index]) if index < len(columns) else ""
    for row in rows:
        cells = doc_table.add_row().cells
        for index in range(width):
            cells[index].text = str(row[index]) if index < len(row) else ""


def report_to_docx(report: dict) -> bytes:
    """把报告内容渲染为 Word（docx）二进制内容。

    需要安装 ``python-docx``；未安装时抛出 RuntimeError 以便上层降级。

    :param report: 报告 dict（含 content / citations）
    :return: docx 文件的 bytes
    """
    try:
        from docx import Document
        from docx.shared import Pt
    except Exception as exc:  # pragma: no cover - 依赖缺失路径
        raise RuntimeError("导出 Word 报告需要安装 python-docx：pip install python-docx") from exc

    content, citations = _split_report(report)
    document = Document()
    try:
        normal = document.styles["Normal"]
        normal.font.name = "Microsoft YaHei"
        normal.font.size = Pt(10.5)
    except Exception:  # pragma: no cover - 样式缺失时忽略
        pass

    title = str(content.get("title") or "质量报告")
    document.add_heading(title, level=0)
    report_type = str(content.get("report_type") or "").strip()
    if report_type:
        document.add_paragraph(f"报告类型：{report_type}")

    for section in _sections(content):
        section_title = str(section.get("title") or section.get("key") or "章节")
        document.add_heading(section_title, level=1)
        body = _body_of(section)
        if body:
            for line in body.splitlines():
                if line.strip():
                    document.add_paragraph(line.strip())
        for bullet in _bullets_of(section):
            document.add_paragraph(bullet, style="List Bullet")
        table = _table_of(section)
        if table:
            _add_docx_table(document, table)

    if citations:
        document.add_heading("引用来源", level=1)
        for citation in citations:
            if isinstance(citation, dict):
                document.add_paragraph(_citation_line(citation))

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def report_to_html(report: dict) -> str:
    """把报告内容渲染为内联样式的 HTML，供前端预览。

    :param report: 报告 dict（含 content / citations）
    :return: HTML 字符串
    """
    content, citations = _split_report(report)
    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN"><head><meta charset="utf-8"/>',
        f"<title>{_html.escape(str(content.get('title') or '质量报告'))}</title>",
        "<style>"
        "body{font-family:'Microsoft YaHei',Arial,sans-serif;margin:24px;color:#222;}"
        "h1{font-size:22px;border-bottom:2px solid #2f6feb;padding-bottom:6px;}"
        "h2{font-size:17px;margin-top:20px;color:#1b4f9c;}"
        "table{border-collapse:collapse;margin:8px 0;width:100%;font-size:13px;}"
        "th,td{border:1px solid #ccd3e0;padding:6px 8px;text-align:left;}"
        "th{background:#eef3fb;}"
        "ul{margin:6px 0 6px 20px;padding:0;}"
        ".meta{color:#666;font-size:13px;}"
        ".citations{font-size:13px;color:#444;}"
        "</style></head><body>",
    ]
    parts.append(f"<h1>{_html.escape(str(content.get('title') or '质量报告'))}</h1>")
    report_type = str(content.get("report_type") or "").strip()
    if report_type:
        parts.append(f'<p class="meta">报告类型：{_html.escape(report_type)}</p>')
    for section in _sections(content):
        section_title = str(section.get("title") or section.get("key") or "章节")
        parts.append(f"<h2>{_html.escape(section_title)}</h2>")
        body = _body_of(section)
        if body:
            for line in body.splitlines():
                if line.strip():
                    parts.append(f"<p>{_html.escape(line.strip())}</p>")
        bullets = _bullets_of(section)
        if bullets:
            parts.append("<ul>")
            for bullet in bullets:
                parts.append(f"<li>{_html.escape(bullet)}</li>")
            parts.append("</ul>")
        table = _table_of(section)
        if table:
            parts.append("<table>")
            if table["columns"]:
                parts.append("<tr>" + "".join(f"<th>{_html.escape(c)}</th>" for c in table["columns"]) + "</tr>")
            for row in table["rows"]:
                cells = "".join(f"<td>{_html.escape(str(cell))}</td>" for cell in row)
                parts.append(f"<tr>{cells}</tr>")
            parts.append("</table>")
    if citations:
        parts.append("<h2>引用来源</h2>")
        parts.append('<ul class="citations">')
        for citation in citations:
            if isinstance(citation, dict):
                parts.append(f"<li>{_html.escape(_citation_line(citation))}</li>")
        parts.append("</ul>")
    parts.append("</body></html>")
    return "\n".join(parts)
