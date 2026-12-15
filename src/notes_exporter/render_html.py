"""Human-readable HTML archive renderer and searchable index portal."""

from __future__ import annotations

import base64
import html
import io
import json
import mimetypes
import os
from pathlib import Path
from typing import Iterable

from jinja2 import Template
from PIL import Image, ImageOps

from .ast import AttachmentRef, NoteDocument, Paragraph, ParagraphType, TextRun

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}
AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".aac", ".ogg"}
VIDEO_EXTS = {".mp4", ".mov", ".webm"}

NOTE_HTML_TEMPLATE = Template(
    """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{{ title }}</title>
  <style>
    :root {
      --bg: #fbfaf7;
      --card: #ffffff;
      --text: #1d1d1f;
      --muted: #6e6e73;
      --border: #e5e5ea;
      --accent: #e0a800;
      --code-bg: #f3f2ee;
      --quote-border: #d1d1d6;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #1c1c1e;
        --card: #242426;
        --text: #f5f5f7;
        --muted: #98989d;
        --border: #38383a;
        --accent: #ffd60a;
        --code-bg: #2c2c2e;
        --quote-border: #48484a;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 32px 20px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "SF Pro Text", "Helvetica Neue", sans-serif;
      line-height: 1.65;
    }
    .note-container {
      max-width: 820px;
      margin: 0 auto;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 32px 40px;
      box-shadow: 0 2px 12px rgba(0, 0, 0, 0.04);
    }
    .note-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 10px 18px;
      font-size: 13px;
      color: var(--muted);
      padding-bottom: 16px;
      margin-bottom: 24px;
      border-bottom: 1px solid var(--border);
    }
    .tag {
      background: rgba(224, 168, 0, 0.14);
      color: var(--accent);
      padding: 1px 8px;
      border-radius: 999px;
      font-weight: 500;
    }
    h1.note-title { font-size: 28px; margin: 0 0 8px; line-height: 1.3; }
    h2 { font-size: 21px; margin: 22px 0 8px; }
    h3 { font-size: 17px; margin: 18px 0 6px; }
    p { margin: 6px 0; min-height: 1em; }
    pre.mono {
      background: var(--code-bg);
      padding: 12px 16px;
      border-radius: 8px;
      font-family: "SF Mono", Menlo, Monaco, Consolas, monospace;
      font-size: 13.5px;
      overflow-x: auto;
      margin: 10px 0;
    }
    blockquote {
      margin: 10px 0;
      padding: 4px 14px;
      border-left: 3px solid var(--quote-border);
      color: var(--muted);
    }
    ul, ol { margin: 6px 0; padding-left: 24px; }
    .checklist-item {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 5px 0;
    }
    .checklist-item input[type="checkbox"] {
      margin-top: 5px;
      accent-color: var(--accent);
      pointer-events: none;
    }
    .checklist-item.done .check-text {
      text-decoration: line-through;
      color: var(--muted);
    }
    table.notes-table {
      border-collapse: collapse;
      width: 100%;
      margin: 14px 0;
      font-size: 14px;
    }
    table.notes-table td, table.notes-table th {
      border: 1px solid var(--border);
      padding: 8px 12px;
      text-align: left;
      vertical-align: top;
    }
    table.notes-table tr:first-child td {
      background: var(--code-bg);
      font-weight: 600;
    }
    .att-img {
      max-width: 100%;
      height: auto;
      border-radius: 8px;
      margin: 10px 0;
      display: block;
      border: 1px solid var(--border);
    }
    .att-card {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 8px 14px;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--code-bg);
      color: var(--text);
      text-decoration: none;
      margin: 6px 0;
      font-size: 14px;
    }
    .att-card:hover { border-color: var(--accent); }
    a { color: #0a84ff; }
  </style>
</head>
<body>
  <article class="note-container">
    <div class="note-meta">
      <span>📁 {{ folder_path }}</span>
      {% if created_str %}<span>🕒 创建: {{ created_str }}</span>{% endif %}
      {% if updated_str %}<span>✏️ 更新: {{ updated_str }}</span>{% endif %}
      {% for t in tags %}<span class="tag">#{{ t }}</span>{% endfor %}
    </div>
    <div class="note-body">
      {{ body_html | safe }}
    </div>
  </article>
</body>
</html>
"""
)

INDEX_HTML_TEMPLATE = Template(
    """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Apple Notes 归档浏览器</title>
  <style>
    :root {
      --bg: #f5f5f7;
      --sidebar: #ffffff;
      --text: #1d1d1f;
      --muted: #6e6e73;
      --border: #e5e5ea;
      --active: rgba(224, 168, 0, 0.16);
      --accent: #d49b00;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #161618;
        --sidebar: #1f1f21;
        --text: #f5f5f7;
        --muted: #98989d;
        --border: #38383a;
        --active: rgba(255, 214, 10, 0.18);
        --accent: #ffd60a;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      height: 100vh;
      display: flex;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
      background: var(--bg);
      color: var(--text);
      overflow: hidden;
    }
    aside {
      width: 340px;
      min-width: 260px;
      background: var(--sidebar);
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
    }
    .header {
      padding: 16px;
      border-bottom: 1px solid var(--border);
    }
    .header h1 {
      margin: 0 0 10px;
      font-size: 17px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .count { font-size: 12px; color: var(--muted); font-weight: normal; }
    #search {
      width: 100%;
      padding: 8px 12px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--text);
      font-size: 14px;
      outline: none;
    }
    #search:focus { border-color: var(--accent); }
    #list {
      flex: 1;
      overflow-y: auto;
      padding: 8px;
    }
    .item {
      padding: 10px 12px;
      border-radius: 8px;
      cursor: pointer;
      margin-bottom: 4px;
    }
    .item:hover { background: var(--bg); }
    .item.active { background: var(--active); }
    .item-title { font-size: 14px; font-weight: 600; margin-bottom: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .item-sub { font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; gap: 8px; }
    main { flex: 1; display: flex; flex-direction: column; }
    iframe { flex: 1; border: none; width: 100%; height: 100%; background: var(--bg); }
    .empty {
      flex: 1; display: flex; align-items: center; justify-content: center;
      color: var(--muted); font-size: 15px;
    }
  </style>
</head>
<body>
  <aside>
    <div class="header">
      <h1>📝 备忘录归档 <span class="count" id="count"></span></h1>
      <input id="search" type="search" placeholder="搜索标题、文件夹、标签或正文..." />
    </div>
    <div id="list"></div>
  </aside>
  <main>
    <iframe id="viewer" style="display:none;"></iframe>
    <div id="empty" class="empty">从左侧选择一条备忘录开始阅读</div>
  </main>
  <script>
    const NOTES = {{ notes_json | safe }};
    const listEl = document.getElementById("list");
    const searchEl = document.getElementById("search");
    const countEl = document.getElementById("count");
    const viewerEl = document.getElementById("viewer");
    const emptyEl = document.getElementById("empty");
    let activeHref = null;

    function renderList(items) {
      countEl.textContent = items.length + " 篇";
      listEl.innerHTML = "";
      for (const n of items) {
        const div = document.createElement("div");
        div.className = "item" + (n.href === activeHref ? " active" : "");
        div.innerHTML = `
          <div class="item-title">${escapeHtml(n.title)}</div>
          <div class="item-sub">
            <span>📁 ${escapeHtml(n.folder)}</span>
            <span>${escapeHtml(n.updated || "")}</span>
          </div>
        `;
        div.onclick = () => {
          activeHref = n.href;
          viewerEl.src = n.href;
          viewerEl.style.display = "block";
          emptyEl.style.display = "none";
          renderList(items);
        };
        listEl.appendChild(div);
      }
    }

    function escapeHtml(str) {
      return String(str).replace(/[&<>"']/g, s => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[s]));
    }

    searchEl.addEventListener("input", () => {
      const q = searchEl.value.trim().toLowerCase();
      if (!q) { renderList(NOTES); return; }
      const filtered = NOTES.filter(n =>
        n.title.toLowerCase().includes(q) ||
        n.folder.toLowerCase().includes(q) ||
        n.tags.some(t => t.toLowerCase().includes(q)) ||
        n.snippet.toLowerCase().includes(q)
      );
      renderList(filtered);
    });

    renderList(NOTES);
  </script>
</body>
</html>
"""
)


def _rel_asset_path(att: AttachmentRef, note_file: Path, export_root: Path) -> str:
    if not att.local_rel_path:
        return ""
    target = export_root / att.local_rel_path
    return Path(os.path.relpath(target, start=note_file.parent)).as_posix()


def _encode_image_data_uri(abs_img: Path, webp_quality: int = 75) -> str:
    """Encode an image as a 75%-quality lossy WebP data URI (preserving orientation & alpha)."""
    ext = abs_img.suffix.lower()
    if ext == ".svg":
        raw = abs_img.read_bytes()
        return f"data:image/svg+xml;base64,{base64.b64encode(raw).decode('ascii')}"

    try:
        with Image.open(abs_img) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
            buf = io.BytesIO()
            is_animated = getattr(im, "is_animated", False)
            im.save(
                buf,
                format="WEBP",
                quality=webp_quality,
                method=4,
                save_all=is_animated,
            )
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/webp;base64,{b64}"
    except Exception:
        mime, _ = mimetypes.guess_type(abs_img.name)
        mime = mime or "image/jpeg"
        b64 = base64.b64encode(abs_img.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"


def _render_attachment_html(att: AttachmentRef, note_file: Path, export_root: Path) -> str:
    if att.table is not None:
        rows_html = []
        for row in att.table.rows:
            cells = "".join(f"<td>{html.escape(c).replace(chr(10), '<br>')}</td>" for c in row)
            rows_html.append(f"<tr>{cells}</tr>")
        return f'<table class="notes-table">{"".join(rows_html)}</table>'

    if att.url and not att.local_rel_path:
        label = html.escape(att.title or att.url)
        href = html.escape(att.url)
        return f'<a class="att-card" href="{href}" target="_blank" rel="noopener">🔗 {label}</a>'

    rel = _rel_asset_path(att, note_file, export_root)
    if not rel:
        label = html.escape(att.filename or att.title or att.type_uti or "附件")
        return f'<span class="att-card">📎 {label}</span>'

    ext = Path(rel).suffix.lower()
    escaped_rel = html.escape(rel)
    label = html.escape(att.filename or Path(rel).name)

    if ext in IMAGE_EXTS:
        src_attr = escaped_rel
        abs_img = export_root / att.local_rel_path
        if abs_img.is_file():
            try:
                src_attr = _encode_image_data_uri(abs_img, webp_quality=75)
            except OSError:
                pass
        return f'<img class="att-img" src="{src_attr}" alt="{label}" loading="lazy" />'
    if ext in AUDIO_EXTS:
        return f'<audio controls src="{escaped_rel}" style="width:100%;margin:8px 0;"></audio>'
    if ext in VIDEO_EXTS:
        return f'<video controls src="{escaped_rel}" style="max-width:100%;margin:8px 0;"></video>'
    return f'<a class="att-card" href="{escaped_rel}" target="_blank">📎 {label}</a>'


def _render_run_html(run: TextRun, note_file: Path, export_root: Path) -> str:
    if run.attachment is not None:
        return _render_attachment_html(run.attachment, note_file, export_root)

    content = html.escape(run.text)
    if not content:
        return ""

    styles: list[str] = []
    if run.color is not None:
        styles.append(f"color:{run.color.to_css()}")
    if run.underline:
        styles.append("text-decoration:underline")
    if run.strikethrough:
        styles.append("text-decoration:line-through")

    if run.bold:
        content = f"<strong>{content}</strong>"
    if run.italic:
        content = f"<em>{content}</em>"
    if run.superscript > 0:
        content = f"<sup>{content}</sup>"
    elif run.superscript < 0:
        content = f"<sub>{content}</sub>"
    if styles:
        content = f'<span style="{";".join(styles)}">{content}</span>'
    if run.link:
        content = f'<a href="{html.escape(run.link)}" target="_blank" rel="noopener">{content}</a>'
    return content


def render_note_html(doc: NoteDocument, note_file: Path, export_root: Path) -> str:
    """Render a NoteDocument into a standalone HTML page."""
    chunks: list[str] = []
    list_stack: list[str] = []  # "ul" or "ol"
    in_mono = False

    def close_lists() -> None:
        while list_stack:
            tag = list_stack.pop()
            chunks.append(f"</{tag}>")

    def close_mono() -> None:
        nonlocal in_mono
        if in_mono:
            chunks.append("</pre>")
            in_mono = False

    for idx, para in enumerate(doc.paragraphs):
        inner = "".join(_render_run_html(r, note_file, export_root) for r in para.runs)
        plain = para.plain_text()

        if para.style == ParagraphType.MONOSPACE:
            close_lists()
            if not in_mono:
                chunks.append('<pre class="mono">')
                in_mono = True
            chunks.append(html.escape(plain) + "\n")
            continue
        else:
            close_mono()

        if para.style in (ParagraphType.BULLET_LIST, ParagraphType.DASHED_LIST):
            if not list_stack or list_stack[-1] != "ul":
                close_lists()
                chunks.append("<ul>")
                list_stack.append("ul")
            chunks.append(f"<li>{inner}</li>")
        elif para.style == ParagraphType.NUMBERED_LIST:
            if not list_stack or list_stack[-1] != "ol":
                close_lists()
                chunks.append("<ol>")
                list_stack.append("ol")
            chunks.append(f"<li>{inner}</li>")
        elif para.style == ParagraphType.CHECKLIST:
            close_lists()
            checked_attr = "checked" if para.checked else ""
            done_cls = " done" if para.checked else ""
            chunks.append(
                f'<div class="checklist-item{done_cls}" style="padding-left:{para.indent * 20}px">'
                f'<input type="checkbox" {checked_attr} disabled />'
                f'<span class="check-text">{inner}</span></div>'
            )
        else:
            close_lists()
            if para.style == ParagraphType.TITLE or (idx == 0 and para.style == ParagraphType.BODY and plain.strip() == doc.title):
                chunks.append(f'<h1 class="note-title">{inner or html.escape(doc.title)}</h1>')
            elif para.style == ParagraphType.HEADING:
                chunks.append(f"<h2>{inner}</h2>")
            elif para.style == ParagraphType.SUBHEADING:
                chunks.append(f"<h3>{inner}</h3>")
            elif para.style == ParagraphType.BLOCKQUOTE or para.blockquote:
                chunks.append(f"<blockquote>{inner}</blockquote>")
            else:
                indent_style = f' style="padding-left:{para.indent * 20}px"' if para.indent > 0 else ""
                chunks.append(f"<p{indent_style}>{inner or '<br>'}</p>")

    close_lists()
    close_mono()

    return NOTE_HTML_TEMPLATE.render(
        title=doc.title,
        folder_path=doc.folder_path,
        created_str=doc.created_at.strftime("%Y-%m-%d %H:%M") if doc.created_at else "",
        updated_str=doc.updated_at.strftime("%Y-%m-%d %H:%M") if doc.updated_at else "",
        tags=doc.tags,
        body_html="\n".join(chunks),
    )


def render_html_portal(entries: Iterable[dict], index_path: Path) -> None:
    """Write html/index.html searchable portal from exported note metadata."""
    sorted_entries = sorted(
        entries,
        key=lambda e: e.get("updated", ""),
        reverse=True,
    )
    rendered = INDEX_HTML_TEMPLATE.render(
        notes_json=json.dumps(sorted_entries, ensure_ascii=False),
    )
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(rendered, encoding="utf-8")
