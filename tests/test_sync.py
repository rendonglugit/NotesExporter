"""Tests for HTML/Markdown rendering and incremental sync + archival."""

from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path

from notes_exporter.db import inspect_notes_access
from notes_exporter.gui import NotesExporterApi
from notes_exporter.sync import run_sync


def _varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _ld(field_num: int, data: bytes) -> bytes:
    return _varint((field_num << 3) | 2) + _varint(len(data)) + data


def _vi(field_num: int, val: int) -> bytes:
    return _varint((field_num << 3) | 0) + _varint(val)


def _make_zdata(text: str) -> bytes:
    run = _vi(1, len(text.encode("utf-16-le")) // 2)
    note_msg = _ld(2, text.encode("utf-8")) + _ld(5, run)
    return gzip.compress(_ld(2, _ld(3, note_msg)))


def _create_mock_notestore(notes_dir: Path, notes: list[dict]) -> None:
    db_path = notes_dir / "NoteStore.sqlite"
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE ZICCLOUDSYNCINGOBJECT (
            Z_PK INTEGER PRIMARY KEY,
            ZIDENTIFIER TEXT,
            ZTITLE1 TEXT,
            ZTITLE2 TEXT,
            ZPARENT INTEGER,
            ZFOLDERTYPE INTEGER,
            ZFOLDER INTEGER,
            ZCREATIONDATE3 REAL,
            ZMODIFICATIONDATE1 REAL,
            ZISPASSWORDPROTECTED INTEGER,
            ZMARKEDFORDELETION INTEGER,
            ZNOTEDATA INTEGER,
            ZNOTE INTEGER,
            ZTYPEUTI TEXT,
            ZTITLE TEXT,
            ZMEDIA INTEGER,
            ZURLSTRING TEXT,
            ZALTTEXT TEXT,
            ZMERGEABLEDATA1 BLOB,
            ZFILENAME TEXT,
            ZACCOUNT INTEGER
        )
        """
    )
    conn.execute("CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZNOTE INTEGER, ZDATA BLOB)")
    # Folder pk=1: 工作
    conn.execute(
        "INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZIDENTIFIER, ZTITLE2, ZFOLDERTYPE, ZMARKEDFORDELETION) "
        "VALUES (1, 'F-1', '工作', 0, 0)"
    )
    # Trash folder pk=2
    conn.execute(
        "INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZIDENTIFIER, ZTITLE2, ZFOLDERTYPE, ZMARKEDFORDELETION) "
        "VALUES (2, 'F-TRASH', 'Recently Deleted', 1, 0)"
    )

    for idx, n in enumerate(notes, start=10):
        nd_pk = idx + 100
        if n.get("text"):
            conn.execute(
                "INSERT INTO ZICNOTEDATA (Z_PK, ZNOTE, ZDATA) VALUES (?, ?, ?)",
                (nd_pk, idx, _make_zdata(n["text"])),
            )
        conn.execute(
            """
            INSERT INTO ZICCLOUDSYNCINGOBJECT (
                Z_PK, ZIDENTIFIER, ZTITLE1, ZFOLDER, ZCREATIONDATE3, ZMODIFICATIONDATE1,
                ZISPASSWORDPROTECTED, ZMARKEDFORDELETION, ZNOTEDATA
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                idx,
                n["id"],
                n["title"],
                n.get("folder_pk", 1),
                700000000.0,
                n.get("mod_ts", 700000100.0),
                1 if n.get("locked") else 0,
                1 if n.get("deleted") else 0,
                nd_pk if n.get("text") else None,
            ),
        )
    conn.commit()
    conn.close()


def test_incremental_sync_and_archive(tmp_path: Path) -> None:
    notes_dir = tmp_path / "apple_notes"
    notes_dir.mkdir()
    out_dir = tmp_path / "export"

    _create_mock_notestore(
        notes_dir,
        [
            {"id": "N1", "title": "会议纪要", "text": "会议纪要\n讨论了导出工具 #效率"},
            {"id": "N2", "title": "密码本", "text": "", "locked": True},
            {"id": "N3", "title": "已删草稿", "text": "废稿", "folder_pk": 2},
        ],
    )

    # First sync
    rep1 = run_sync(output_dir=out_dir, notes_dir=notes_dir)
    assert rep1.total_scanned == 2  # N3 in Recently Deleted excluded
    assert rep1.exported_new == 1
    assert len(rep1.locked_notes) == 1
    assert (out_dir / "html" / "index.html").is_file()
    assert (out_dir / "html" / "工作" / "会议纪要.html").is_file()
    md_file = out_dir / "ai" / "工作" / "会议纪要.md"
    assert md_file.is_file()
    md_content = md_file.read_text(encoding="utf-8")
    assert 'title: "会议纪要"' in md_content
    assert '"效率"' in md_content
    assert (out_dir / "ai" / "INDEX.md").is_file()

    # Second sync with no changes -> skipped
    rep2 = run_sync(output_dir=out_dir, notes_dir=notes_dir)
    assert rep2.skipped_unchanged == 1
    assert rep2.exported_new == 0

    # Delete N1 in source DB -> should move to _archived/
    _create_mock_notestore(notes_dir, [{"id": "N2", "title": "密码本", "text": "", "locked": True}])
    rep3 = run_sync(output_dir=out_dir, notes_dir=notes_dir)
    assert rep3.archived_deleted == 1
    assert not md_file.exists()
    assert (out_dir / "_archived" / "ai" / "工作" / "会议纪要.md").is_file()
    assert (out_dir / "_archived" / "html" / "工作" / "会议纪要.html").is_file()


def test_gui_api_bridge_and_inspect(tmp_path: Path) -> None:
    notes_dir = tmp_path / "apple_notes"
    notes_dir.mkdir()
    out_dir = tmp_path / "export"

    # Missing DB -> ok=False with helpful error
    missing_info = inspect_notes_access(notes_dir=notes_dir)
    assert missing_info["ok"] is False
    assert "NoteStore.sqlite" in missing_info["error"]

    _create_mock_notestore(
        notes_dir,
        [{"id": "N1", "title": "测试笔记", "text": "测试笔记\n正文内容"}],
    )

    api = NotesExporterApi(notes_dir=notes_dir)
    access = api.inspect_access()
    assert access["ok"] is True
    assert access["total_notes"] == 1
    assert access["folders"] == [{"name": "工作", "count": 1}]

    res = api.start_export(str(out_dir), ["工作"], enable_ocr=False, force=False)
    assert res["ok"] is True
    assert res["report"]["exported_new"] == 1
    assert (out_dir / "html" / "index.html").is_file()
    assert (out_dir / "ai" / "INDEX.md").is_file()


def test_html_embeds_webp_75_data_uri(tmp_path: Path) -> None:
    from PIL import Image
    from notes_exporter.ast import AttachmentRef, NoteDocument, Paragraph, TextRun
    from notes_exporter.render_html import render_note_html

    export_root = tmp_path / "export"
    assets_dir = export_root / "assets"
    assets_dir.mkdir(parents=True)
    img_path = assets_dir / "sample.png"
    Image.new("RGB", (64, 64), color=(120, 180, 240)).save(img_path, format="PNG")

    att = AttachmentRef(
        identifier="ATT1",
        type_uti="public.png",
        filename="sample.png",
        local_rel_path="assets/sample.png",
    )
    doc = NoteDocument(
        note_id="N-IMG",
        title="图片测试",
        folder_path="Notes",
        tags=[],
        created_at=None,
        updated_at=None,
        paragraphs=[Paragraph(runs=[TextRun(text="", attachment=att)])],
        attachments=[att],
    )
    html_out = render_note_html(doc, note_file=export_root / "html" / "Notes" / "图片测试.html", export_root=export_root)
    assert "data:image/webp;base64," in html_out
