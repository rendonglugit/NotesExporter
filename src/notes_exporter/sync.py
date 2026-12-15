"""Incremental sync engine, archival, and export orchestration."""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .attachments import export_attachments_for_note
from .db import DEFAULT_NOTES_GROUP_DIR, NoteStoreReader, RawNote
from .ocr import enrich_document_with_ocr
from .proto import decode_note_document
from .render_html import render_html_portal, render_note_html
from .render_md import render_ai_index, render_note_markdown

INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def sanitize_filename(name: str, max_len: int = 80) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub("_", name).strip().strip(".")
    if not cleaned:
        cleaned = "untitled"
    return cleaned[:max_len]


def sanitize_folder_parts(folder_path: str) -> Path:
    parts = [sanitize_filename(p, max_len=60) for p in folder_path.split("/") if p.strip()]
    return Path(*parts) if parts else Path("Notes")


@dataclass
class SyncReport:
    total_scanned: int = 0
    exported_new: int = 0
    exported_updated: int = 0
    skipped_unchanged: int = 0
    archived_deleted: int = 0
    locked_notes: list[dict[str, str]] = field(default_factory=list)


def _load_state(state_path: Path) -> dict[str, dict]:
    if not state_path.exists():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state_path: Path, state: dict[str, dict]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _move_to_archive(src: Path, archive_base: Path, rel_path: str) -> None:
    if not src.exists():
        return
    dst = archive_base / rel_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))


def _allocate_paths(
    raw_note: RawNote,
    used_rel_stems: set[str],
) -> tuple[str, str]:
    folder_rel = sanitize_folder_parts(raw_note.folder_path)
    base_stem = sanitize_filename(raw_note.title)
    candidate = (folder_rel / base_stem).as_posix()
    if candidate.lower() in used_rel_stems:
        short_id = re.sub(r"[^a-zA-Z0-9]", "", raw_note.identifier)[:6] or str(raw_note.pk)
        candidate = (folder_rel / f"{base_stem}_{short_id}").as_posix()
    used_rel_stems.add(candidate.lower())
    return f"{candidate}.html", f"{candidate}.md"


def _configure_file_logger(log_path: Path) -> logging.Logger:
    logger = logging.getLogger("notes_exporter")
    logger.setLevel(logging.INFO)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    target = str(log_path.resolve())
    if not any(isinstance(h, logging.FileHandler) and h.baseFilename == target for h in logger.handlers):
        for h in list(logger.handlers):
            if isinstance(h, logging.FileHandler):
                logger.removeHandler(h)
                h.close()
        fh = logging.FileHandler(target, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(fh)
    return logger


def run_sync(
    output_dir: Path,
    notes_dir: Path = DEFAULT_NOTES_GROUP_DIR,
    folders: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    enable_ocr: bool = False,
    force: bool = False,
    include_deleted: bool = False,
    convert_heic: bool = True,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> SyncReport:
    """Run incremental export of Apple Notes into html/ and ai/ directories."""
    output_dir = output_dir.expanduser().resolve()
    html_root = output_dir / "html"
    ai_root = output_dir / "ai"
    assets_root = output_dir / "assets"
    archive_root = output_dir / "_archived"
    state_path = output_dir / ".sync_state.json"

    html_root.mkdir(parents=True, exist_ok=True)
    ai_root.mkdir(parents=True, exist_ok=True)
    assets_root.mkdir(parents=True, exist_ok=True)
    logger = _configure_file_logger(output_dir / ".logs" / "export.log")
    logger.info("Starting sync -> %s (ocr=%s, force=%s)", output_dir, enable_ocr, force)

    state = _load_state(state_path)
    report = SyncReport()

    with NoteStoreReader(notes_dir=notes_dir) as reader:
        raw_notes = reader.read_notes(include_deleted=include_deleted)

    report.total_scanned = len(raw_notes)
    folder_filters = [f.strip().lower() for f in (folders or []) if f.strip()]
    tag_filters = {t.strip().lstrip("#").lower() for t in (tags or []) if t.strip()}
    is_filtered = bool(folder_filters or tag_filters)

    used_stems: set[str] = set()
    active_ids: set[str] = set()
    portal_entries: list[dict] = []
    ai_entries: list[dict] = []

    total_notes = len(raw_notes)
    for idx, raw in enumerate(raw_notes, start=1):
        if progress_cb is not None:
            progress_cb(idx, total_notes, raw.title)
        if folder_filters and not any(
            raw.folder_path.lower() == f or raw.folder_path.lower().startswith(f + "/")
            for f in folder_filters
        ):
            continue

        if raw.is_locked:
            report.locked_notes.append(
                {"id": raw.identifier, "title": raw.title, "folder": raw.folder_path}
            )
            continue

        updated_iso = raw.updated_at.isoformat() if raw.updated_at else ""
        prev = state.get(raw.identifier)

        # If tag filter is active we must decode or inspect cached tags
        can_reuse = (
            not force
            and prev is not None
            and prev.get("updated_at") == updated_iso
            and prev.get("ocr_enabled", False) == enable_ocr
            and (html_root / prev.get("html_rel", "")).is_file()
            and (ai_root / prev.get("md_rel", "")).is_file()
        )

        if can_reuse and prev is not None:
            cached_tags = [t.lower() for t in prev.get("tags", [])]
            if tag_filters and not (tag_filters & set(cached_tags)):
                continue

            active_ids.add(raw.identifier)
            # Reserve stem to avoid collision with newly added notes
            stem = prev["html_rel"][:-5]
            used_stems.add(stem.lower())
            report.skipped_unchanged += 1

            portal_entries.append(
                {
                    "title": prev["title"],
                    "folder": prev["folder"],
                    "tags": prev.get("tags", []),
                    "updated": prev.get("updated_display", ""),
                    "href": prev["html_rel"],
                    "snippet": prev.get("snippet", ""),
                }
            )
            ai_entries.append(
                {
                    "title": prev["title"],
                    "folder": prev["folder"],
                    "tags": prev.get("tags", []),
                    "updated": prev.get("updated_display", ""),
                    "md_rel": prev["md_rel"],
                }
            )
            continue

        doc = decode_note_document(raw)
        if tag_filters and not (tag_filters & {t.lower() for t in doc.tags}):
            continue

        active_ids.add(raw.identifier)
        html_rel, md_rel = _allocate_paths(raw, used_stems)

        # Clean up old path if note was renamed or moved
        if prev is not None:
            old_html = prev.get("html_rel")
            old_md = prev.get("md_rel")
            if old_html and old_html != html_rel and (html_root / old_html).exists():
                (html_root / old_html).unlink()
            if old_md and old_md != md_rel and (ai_root / old_md).exists():
                (ai_root / old_md).unlink()

        def sub_status(msg: str) -> None:
            if progress_cb is not None:
                progress_cb(idx, total_notes, f"{raw.title} · {msg}")

        logger.info("Exporting note (%d/%d): [%s] %s", idx, total_notes, raw.folder_path, raw.title)
        export_attachments_for_note(
            doc=doc,
            raw_note=raw,
            assets_dir=assets_root,
            notes_dir=notes_dir,
            convert_heic=convert_heic,
            status_cb=sub_status,
        )
        if enable_ocr:
            enrich_document_with_ocr(doc, export_root=output_dir, status_cb=sub_status)

        html_file = html_root / html_rel
        md_file = ai_root / md_rel
        html_file.parent.mkdir(parents=True, exist_ok=True)
        md_file.parent.mkdir(parents=True, exist_ok=True)

        html_file.write_text(
            render_note_html(doc, note_file=html_file, export_root=output_dir),
            encoding="utf-8",
        )
        md_file.write_text(
            render_note_markdown(doc, note_file=md_file, export_root=output_dir),
            encoding="utf-8",
        )

        if prev is None:
            report.exported_new += 1
        else:
            report.exported_updated += 1

        updated_display = doc.updated_at.strftime("%Y-%m-%d %H:%M") if doc.updated_at else ""
        snippet = " ".join(doc.plain_text().split())[:240]

        state[raw.identifier] = {
            "title": doc.title,
            "folder": doc.folder_path,
            "tags": doc.tags,
            "updated_at": updated_iso,
            "updated_display": updated_display,
            "html_rel": html_rel,
            "md_rel": md_rel,
            "ocr_enabled": enable_ocr,
            "snippet": snippet,
        }
        portal_entries.append(
            {
                "title": doc.title,
                "folder": doc.folder_path,
                "tags": doc.tags,
                "updated": updated_display,
                "href": html_rel,
                "snippet": snippet,
            }
        )
        ai_entries.append(
            {
                "title": doc.title,
                "folder": doc.folder_path,
                "tags": doc.tags,
                "updated": updated_display,
                "md_rel": md_rel,
            }
        )

    # Archive notes that disappeared from Apple Notes (only on unfiltered full sync)
    if not is_filtered:
        for old_id in list(state.keys()):
            if old_id not in active_ids:
                old_info = state.pop(old_id)
                if old_info.get("html_rel"):
                    _move_to_archive(
                        html_root / old_info["html_rel"],
                        archive_root / "html",
                        old_info["html_rel"],
                    )
                if old_info.get("md_rel"):
                    _move_to_archive(
                        ai_root / old_info["md_rel"],
                        archive_root / "ai",
                        old_info["md_rel"],
                    )
                report.archived_deleted += 1

    _save_state(state_path, state)
    render_html_portal(portal_entries, html_root / "index.html")
    render_ai_index(ai_entries, ai_root / "INDEX.md")
    return report
