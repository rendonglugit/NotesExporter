"""Attachment discovery, copying, and HEIC -> JPEG conversion for Apple Notes."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

from .ast import AttachmentRef, NoteDocument
from .db import DEFAULT_NOTES_GROUP_DIR, RawNote

logger = logging.getLogger("notes_exporter")


def find_media_file(
    notes_dir: Path,
    account_identifier: str,
    media_identifier: str,
    filename: str,
    att_identifier: str = "",
) -> Optional[Path]:
    """Locate an Apple Notes media/preview/fallback file inside the Group Container."""
    ids = [i for i in (media_identifier, att_identifier) if i]
    if not ids:
        return None

    subdirs = ("Media", "FallbackImages", "Previews")
    search_roots: list[Path] = []
    accounts_dir = notes_dir / "Accounts"

    for ident in ids:
        if account_identifier:
            for sub in subdirs:
                search_roots.append(notes_dir / "Accounts" / account_identifier / sub / ident)
        for sub in subdirs:
            search_roots.append(notes_dir / sub / ident)
        if accounts_dir.exists():
            for acct in accounts_dir.iterdir():
                for sub in subdirs:
                    cand = acct / sub / ident
                    if cand not in search_roots:
                        search_roots.append(cand)

    for root in search_roots:
        if not root.exists():
            continue
        if filename:
            direct = root / filename
            if direct.is_file():
                return direct
        for item in root.rglob("*"):
            if item.is_file() and not item.name.startswith(".") and (not filename or item.name == filename):
                return item
    return None


def _convert_heic_to_jpeg(src: Path, dst: Path, timeout_sec: int = 15) -> bool:
    """Use macOS native `sips` to convert HEIC/HEIF images to browser-friendly JPEG."""
    try:
        res = subprocess.run(
            ["sips", "-s", "format", "jpeg", str(src), "--out", str(dst)],
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
        return res.returncode == 0 and dst.exists()
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("HEIC convert failed or timed out for %s: %s", src.name, exc)
        return False


def export_attachments_for_note(
    doc: NoteDocument,
    raw_note: RawNote,
    assets_dir: Path,
    notes_dir: Path = DEFAULT_NOTES_GROUP_DIR,
    convert_heic: bool = True,
    status_cb: Optional[Callable[[str], None]] = None,
) -> None:
    """Copy note attachments into assets_dir and populate `local_rel_path` on AttachmentRef."""
    if not doc.attachments:
        return

    assets_dir.mkdir(parents=True, exist_ok=True)
    media_atts = [a for a in doc.attachments if a.table is None and not a.is_hashtag]
    total_atts = len(media_atts)

    for idx, att in enumerate(media_atts, start=1):
        raw_att = raw_note.attachments.get(att.identifier)
        if not raw_att:
            continue

        src_file = find_media_file(
            notes_dir=notes_dir,
            account_identifier=raw_att.account_identifier,
            media_identifier=raw_att.media_identifier,
            filename=raw_att.filename,
            att_identifier=att.identifier,
        )
        if not src_file:
            logger.warning("Media file not found for note '%s', att=%s", doc.title, att.identifier)
            continue

        base_name = raw_att.filename or src_file.name or f"{att.identifier}"
        if not Path(base_name).suffix:
            uti = (raw_att.type_uti or "").lower()
            if "png" in uti or "drawing" in uti:
                base_name += ".png"
            elif "jpeg" in uti or "jpg" in uti or "gallery" in uti:
                base_name += ".jpg"
            elif "heic" in uti:
                base_name += ".heic"
            elif "pdf" in uti:
                base_name += ".pdf"
        safe_prefix = att.identifier[:8]
        target_name = f"{safe_prefix}_{base_name}"
        dst_file = assets_dir / target_name

        if status_cb is not None:
            status_cb(f"正在处理附件 ({idx}/{total_atts}): {base_name}")
        logger.info("Note '%s': copying attachment %s (%s)", doc.title, base_name, src_file.stat().st_size)

        if convert_heic and src_file.suffix.lower() in (".heic", ".heif"):
            jpg_dst = dst_file.with_suffix(".jpg")
            if jpg_dst.exists() and jpg_dst.stat().st_size > 0:
                att.local_rel_path = f"assets/{jpg_dst.name}"
                att.filename = jpg_dst.name
                continue
            if _convert_heic_to_jpeg(src_file, jpg_dst):
                att.local_rel_path = f"assets/{jpg_dst.name}"
                att.filename = jpg_dst.name
                continue

        if not (dst_file.exists() and dst_file.stat().st_size == src_file.stat().st_size):
            shutil.copy2(src_file, dst_file)
        att.local_rel_path = f"assets/{dst_file.name}"
        att.filename = dst_file.name
