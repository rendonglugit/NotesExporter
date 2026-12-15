"""AI-ready structured Markdown knowledge base renderer."""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .ast import AttachmentRef, NoteDocument, ParagraphType, TextRun

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}


def _yaml_escape(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def _rel_asset_path(att: AttachmentRef, note_file: Path, export_root: Path) -> str:
    if not att.local_rel_path:
        return ""
    target = export_root / att.local_rel_path
    return Path(os.path.relpath(target, start=note_file.parent)).as_posix()


def _render_attachment_md(att: AttachmentRef, note_file: Path, export_root: Path) -> str:
    if att.table is not None:
        rows = att.table.rows
        if not rows:
            return ""
        col_count = max(len(r) for r in rows)
        norm_rows = [r + [""] * (col_count - len(r)) for r in rows]
        lines = []
        header = [c.replace("\n", " ").replace("|", "\\|") for c in norm_rows[0]]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join(["---"] * col_count) + " |")
        for row in norm_rows[1:]:
            cells = [c.replace("\n", " ").replace("|", "\\|") for c in row]
            lines.append("| " + " | ".join(cells) + " |")
        return "\n" + "\n".join(lines) + "\n"

    if att.url and not att.local_rel_path:
        label = att.title or att.url
        return f"[{label}]({att.url})"

    rel = _rel_asset_path(att, note_file, export_root)
    label = att.filename or att.title or att.type_uti or "attachment"
    if not rel:
        return f"[附件: {label}]"

    ext = Path(rel).suffix.lower()
    md = f"![{label}]({rel})" if ext in IMAGE_EXTS else f"[📎 {label}]({rel})"
    if att.ocr_text:
        quoted = "\n".join(f"> {line}" for line in att.ocr_text.splitlines())
        md += f"\n\n> **[附件文本提取 / OCR: {label}]**\n{quoted}\n"
    return md


def _render_run_md(run: TextRun, note_file: Path, export_root: Path) -> str:
    if run.attachment is not None:
        return _render_attachment_md(run.attachment, note_file, export_root)

    text = run.text
    if not text:
        return ""
    if run.bold and run.italic:
        text = f"***{text}***"
    elif run.bold:
        text = f"**{text}**"
    elif run.italic:
        text = f"*{text}*"
    if run.strikethrough:
        text = f"~~{text}~~"
    if run.link:
        text = f"[{text}]({run.link})"
    return text


def render_note_markdown(doc: NoteDocument, note_file: Path, export_root: Path) -> str:
    """Render a NoteDocument into AI-friendly Markdown with YAML frontmatter."""
    att_paths = [
        _rel_asset_path(a, note_file, export_root)
        for a in doc.attachments
        if a.local_rel_path
    ]
    frontmatter_lines = [
        "---",
        f"id: {_yaml_escape(doc.note_id)}",
        f"title: {_yaml_escape(doc.title)}",
        f"folder: {_yaml_escape(doc.folder_path)}",
        f"tags: [{', '.join(_yaml_escape(t) for t in doc.tags)}]",
        f"created_at: {_yaml_escape(doc.created_at.isoformat() if doc.created_at else '')}",
        f"updated_at: {_yaml_escape(doc.updated_at.isoformat() if doc.updated_at else '')}",
        f"attachments: [{', '.join(_yaml_escape(p) for p in att_paths)}]",
        "---",
        "",
    ]

    body_lines: list[str] = []
    in_code_block = False
    num_counter = 0

    for idx, para in enumerate(doc.paragraphs):
        if para.style == ParagraphType.MONOSPACE:
            if not in_code_block:
                body_lines.append("```")
                in_code_block = True
            body_lines.append(para.plain_text())
            continue
        elif in_code_block:
            body_lines.append("```")
            in_code_block = False

        if para.style != ParagraphType.NUMBERED_LIST:
            num_counter = 0

        inner = "".join(_render_run_md(r, note_file, export_root) for r in para.runs)
        indent_prefix = "  " * para.indent

        if para.style == ParagraphType.TITLE or (
            idx == 0 and para.style == ParagraphType.BODY and para.plain_text().strip() == doc.title
        ):
            body_lines.append(f"# {inner or doc.title}")
        elif para.style == ParagraphType.HEADING:
            body_lines.append(f"## {inner}")
        elif para.style == ParagraphType.SUBHEADING:
            body_lines.append(f"### {inner}")
        elif para.style == ParagraphType.BULLET_LIST:
            body_lines.append(f"{indent_prefix}- {inner}")
        elif para.style == ParagraphType.DASHED_LIST:
            body_lines.append(f"{indent_prefix}- {inner}")
        elif para.style == ParagraphType.NUMBERED_LIST:
            num_counter += 1
            body_lines.append(f"{indent_prefix}{num_counter}. {inner}")
        elif para.style == ParagraphType.CHECKLIST:
            mark = "x" if para.checked else " "
            body_lines.append(f"{indent_prefix}- [{mark}] {inner}")
        elif para.style == ParagraphType.BLOCKQUOTE or para.blockquote:
            body_lines.append(f"> {inner}")
        else:
            body_lines.append(inner)

    if in_code_block:
        body_lines.append("```")

    return "\n".join(frontmatter_lines + body_lines).rstrip() + "\n"


def render_ai_index(entries: Iterable[dict], index_path: Path) -> None:
    """Generate ai/INDEX.md directory for AI agents and RAG pipelines."""
    by_folder: dict[str, list[dict]] = defaultdict(list)
    all_entries = list(entries)
    for e in all_entries:
        by_folder[e["folder"]].append(e)

    lines = [
        "# Apple Notes AI 知识库索引",
        "",
        f"> 共收录 **{len(all_entries)}** 篇备忘录。每篇均包含 YAML 元数据头与标准化 Markdown 正文。",
        "",
    ]

    for folder in sorted(by_folder.keys()):
        lines.append(f"## 📁 {folder}")
        lines.append("")
        items = sorted(by_folder[folder], key=lambda x: x.get("updated", ""), reverse=True)
        for item in items:
            tags_str = " ".join(f"`#{t}`" for t in item.get("tags", []))
            updated = item.get("updated", "")
            meta_parts = [p for p in (updated, tags_str) if p]
            meta = f" — {' | '.join(meta_parts)}" if meta_parts else ""
            lines.append(f"- [{item['title']}]({item['md_rel']}){meta}")
        lines.append("")

    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text("\n".join(lines), encoding="utf-8")
