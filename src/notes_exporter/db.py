"""Read-only snapshot reader for macOS Apple Notes NoteStore.sqlite."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

COREDATA_EPOCH_OFFSET = 978307200  # 2001-01-01T00:00:00Z
DEFAULT_NOTES_GROUP_DIR = (
    Path.home() / "Library" / "Group Containers" / "group.com.apple.notes"
)


class NotesAccessError(RuntimeError):
    """Raised when NoteStore.sqlite cannot be accessed (e.g., missing Full Disk Access)."""


@dataclass
class RawAttachment:
    identifier: str
    type_uti: str
    title: str
    filename: str
    media_identifier: str
    account_identifier: str
    url_string: str
    alt_text: str
    mergeable_data: Optional[bytes]


@dataclass
class RawNote:
    pk: int
    identifier: str
    title: str
    folder_pk: Optional[int]
    folder_path: str
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    is_locked: bool
    is_deleted: bool
    data: Optional[bytes]
    attachments: dict[str, RawAttachment] = field(default_factory=dict)


def coredata_ts_to_datetime(ts: Optional[float]) -> Optional[datetime]:
    if ts is None or ts == 0:
        return None
    try:
        return datetime.fromtimestamp(float(ts) + COREDATA_EPOCH_OFFSET, tz=timezone.utc).astimezone()
    except (OSError, OverflowError, ValueError):
        return None


def _get_table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row[1] for row in rows}


def _pick_col(cols: set[str], candidates: list[str], alias: str, prefix: str = "") -> str:
    for c in candidates:
        if c in cols:
            return f"{prefix}{c} AS {alias}"
    return f"NULL AS {alias}"


class NoteStoreReader:
    """Safely copies NoteStore.sqlite into a temporary snapshot and reads notes metadata."""

    def __init__(self, notes_dir: Path = DEFAULT_NOTES_GROUP_DIR) -> None:
        self.notes_dir = notes_dir
        self.db_path = notes_dir / "NoteStore.sqlite"
        self._tmpdir: Optional[tempfile.TemporaryDirectory[str]] = None
        self._conn: Optional[sqlite3.Connection] = None

    def __enter__(self) -> "NoteStoreReader":
        if not self.db_path.exists():
            raise NotesAccessError(
                f"未找到备忘录数据库: {self.db_path}\n"
                "请确认当前用户已启用 Apple Notes，或已授予终端「完全磁盘访问权限 (Full Disk Access)」。"
            )
        self._tmpdir = tempfile.TemporaryDirectory(prefix="notes_export_")
        tmp_path = Path(self._tmpdir.name)
        try:
            for suffix in ("", "-wal", "-shm"):
                src = Path(f"{self.db_path}{suffix}")
                if src.exists():
                    shutil.copy2(src, tmp_path / src.name)
        except PermissionError as exc:
            self.close()
            raise NotesAccessError(
                "没有权限读取 Apple Notes 数据库。\n"
                "请前往「系统设置 -> 隐私与安全性 -> 完全磁盘访问权限」，允许当前终端应用访问磁盘。"
            ) from exc

        snap_db = tmp_path / "NoteStore.sqlite"
        self._conn = sqlite3.connect(f"file:{snap_db}?mode=ro", uri=True)
        self._conn.row_factory = sqlite3.Row
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None

    def _build_folder_map(self, conn: sqlite3.Connection, cols: set[str]) -> tuple[dict[int, str], set[int]]:
        """Return (folder_pk -> full_path, deleted_or_trash_folder_pks)."""
        title_expr = _pick_col(cols, ["ZTITLE2", "ZTITLE1", "ZTITLE"], "title")
        parent_expr = _pick_col(cols, ["ZPARENT"], "parent_pk")
        ftype_expr = _pick_col(cols, ["ZFOLDERTYPE"], "folder_type")
        del_expr = _pick_col(cols, ["ZMARKEDFORDELETION"], "marked_deleted")

        rows = conn.execute(
            f"SELECT Z_PK AS pk, {title_expr}, {parent_expr}, {ftype_expr}, {del_expr} "
            "FROM ZICCLOUDSYNCINGOBJECT "
            "WHERE ZTITLE2 IS NOT NULL OR ZFOLDERTYPE IS NOT NULL"
        ).fetchall()

        info: dict[int, tuple[str, Optional[int], int, int]] = {}
        trash_pks: set[int] = set()
        for r in rows:
            pk = r["pk"]
            title = (r["title"] or "").strip() or "未命名文件夹"
            parent_pk = r["parent_pk"]
            ftype = r["folder_type"] or 0
            marked = r["marked_deleted"] or 0
            info[pk] = (title, parent_pk, ftype, marked)
            if ftype == 1 or marked == 1 or title in ("Recently Deleted", "最近删除"):
                trash_pks.add(pk)

        path_cache: dict[int, str] = {}

        def resolve(pk: int, seen: set[int]) -> str:
            if pk in path_cache:
                return path_cache[pk]
            if pk not in info or pk in seen:
                return ""
            seen.add(pk)
            title, parent_pk, ftype, _ = info[pk]
            if ftype == 3:  # Smart folder root / system container
                return title
            if parent_pk and parent_pk in info:
                parent_path = resolve(parent_pk, seen)
                full = f"{parent_path}/{title}" if parent_path else title
            else:
                full = title
            path_cache[pk] = full
            return full

        for pk in list(info.keys()):
            resolve(pk, set())

        # Propagate trash flag to child folders
        changed = True
        while changed:
            changed = False
            for pk, (_, parent_pk, _, _) in info.items():
                if pk not in trash_pks and parent_pk in trash_pks:
                    trash_pks.add(pk)
                    changed = True

        return path_cache, trash_pks

    def read_notes(self, include_deleted: bool = False) -> list[RawNote]:
        if self._conn is None:
            raise RuntimeError("NoteStoreReader must be used as a context manager.")

        conn = self._conn
        cols = _get_table_columns(conn, "ZICCLOUDSYNCINGOBJECT")
        folder_map, trash_pks = self._build_folder_map(conn, cols)

        created_expr = _pick_col(
            cols, ["ZCREATIONDATE3", "ZCREATIONDATE2", "ZCREATIONDATE1", "ZCREATIONDATE"], "created_ts"
        )
        modified_expr = _pick_col(
            cols, ["ZMODIFICATIONDATE1", "ZMODIFICATIONDATE"], "modified_ts"
        )
        locked_expr = _pick_col(cols, ["ZISPASSWORDPROTECTED"], "is_locked")
        deleted_expr = _pick_col(cols, ["ZMARKEDFORDELETION"], "marked_deleted")
        folder_expr = _pick_col(cols, ["ZFOLDER"], "folder_pk")
        notedata_expr = _pick_col(cols, ["ZNOTEDATA"], "notedata_pk")

        note_rows = conn.execute(
            f"""
            SELECT
                o.Z_PK AS pk,
                o.ZIDENTIFIER AS identifier,
                o.ZTITLE1 AS title,
                {folder_expr},
                {created_expr},
                {modified_expr},
                {locked_expr},
                {deleted_expr},
                {notedata_expr},
                nd.ZDATA AS zdata
            FROM ZICCLOUDSYNCINGOBJECT o
            LEFT JOIN ZICNOTEDATA nd ON o.ZNOTEDATA = nd.Z_PK
            WHERE o.ZTITLE1 IS NOT NULL OR o.ZNOTEDATA IS NOT NULL
            """
        ).fetchall()

        # Preload attachments + media + account identifiers
        att_rows = self._load_attachments(conn, cols)

        notes: list[RawNote] = []
        for r in note_rows:
            pk = r["pk"]
            identifier = r["identifier"] or f"note-{pk}"
            folder_pk = r["folder_pk"]
            is_deleted = bool(r["marked_deleted"]) or (folder_pk in trash_pks if folder_pk else False)
            if is_deleted and not include_deleted:
                continue

            folder_path = folder_map.get(folder_pk, "Notes") if folder_pk else "Notes"
            notes.append(
                RawNote(
                    pk=pk,
                    identifier=identifier,
                    title=(r["title"] or "").strip() or "无标题备忘录",
                    folder_pk=folder_pk,
                    folder_path=folder_path,
                    created_at=coredata_ts_to_datetime(r["created_ts"]),
                    updated_at=coredata_ts_to_datetime(r["modified_ts"]),
                    is_locked=bool(r["is_locked"]),
                    is_deleted=is_deleted,
                    data=r["zdata"],
                    attachments=att_rows.get(pk, {}),
                )
            )
        return notes

    def _load_attachments(
        self, conn: sqlite3.Connection, cols: set[str]
    ) -> dict[int, dict[str, RawAttachment]]:
        note_col = "ZNOTE" if "ZNOTE" in cols else None
        if not note_col:
            return {}

        title_expr = _pick_col(cols, ["ZTITLE", "ZTITLE1"], "title", prefix="att.")
        uti_expr = _pick_col(cols, ["ZTYPEUTI"], "type_uti", prefix="att.")
        url_expr = _pick_col(cols, ["ZURLSTRING"], "url_string", prefix="att.")
        alt_expr = _pick_col(cols, ["ZALTTEXT"], "alt_text", prefix="att.")
        merge_expr = _pick_col(cols, ["ZMERGEABLEDATA1", "ZMERGEABLEDATA"], "mergeable_data", prefix="att.")
        acct_col = next((c for c in ["ZACCOUNT", "ZACCOUNT1", "ZACCOUNT2", "ZACCOUNT3"] if c in cols), None)
        fname_expr = "m.ZFILENAME" if "ZFILENAME" in cols else "NULL"
        acct_join = f"m.{acct_col} = acct.Z_PK" if acct_col else "1=0"

        rows = conn.execute(
            f"""
            SELECT
                att.Z_PK AS pk,
                att.ZIDENTIFIER AS identifier,
                att.ZNOTE AS note_pk,
                {uti_expr},
                {title_expr},
                {url_expr},
                {alt_expr},
                {merge_expr},
                m.ZIDENTIFIER AS media_identifier,
                {fname_expr} AS media_filename,
                acct.ZIDENTIFIER AS account_identifier
            FROM ZICCLOUDSYNCINGOBJECT att
            LEFT JOIN ZICCLOUDSYNCINGOBJECT m ON att.ZMEDIA = m.Z_PK
            LEFT JOIN ZICCLOUDSYNCINGOBJECT acct ON {acct_join}
            WHERE att.ZNOTE IS NOT NULL AND att.ZTYPEUTI IS NOT NULL
            """
        ).fetchall() if "ZMEDIA" in cols else []

        result: dict[int, dict[str, RawAttachment]] = {}
        for r in rows:
            note_pk = r["note_pk"]
            ident = r["identifier"]
            if not ident:
                continue
            result.setdefault(note_pk, {})[ident] = RawAttachment(
                identifier=ident,
                type_uti=r["type_uti"] or "",
                title=(r["title"] or "").strip(),
                filename=(r["media_filename"] or "").strip(),
                media_identifier=(r["media_identifier"] or "").strip(),
                account_identifier=(r["account_identifier"] or "").strip(),
                url_string=(r["url_string"] or "").strip(),
                alt_text=(r["alt_text"] or "").strip(),
                mergeable_data=r["mergeable_data"],
            )
        return result


def inspect_notes_access(notes_dir: Path = DEFAULT_NOTES_GROUP_DIR) -> dict:
    """Check whether NoteStore.sqlite is readable and summarize folders for GUI."""
    try:
        with NoteStoreReader(notes_dir=notes_dir) as reader:
            notes = reader.read_notes(include_deleted=False)
    except NotesAccessError as exc:
        return {"ok": False, "error": str(exc), "folders": [], "total_notes": 0}

    counts: dict[str, int] = {}
    for n in notes:
        counts[n.folder_path] = counts.get(n.folder_path, 0) + 1

    folders = [{"name": k, "count": counts[k]} for k in sorted(counts.keys())]
    return {
        "ok": True,
        "error": "",
        "folders": folders,
        "total_notes": len(notes),
    }
