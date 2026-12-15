"""Tests for Protobuf wire decoding including UTF-16 emoji offsets and styling."""

from __future__ import annotations

import gzip
import struct
from datetime import datetime, timezone

from notes_exporter.ast import ParagraphType
from notes_exporter.db import RawAttachment, RawNote
from notes_exporter.proto import decode_note_document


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


def _f32(field_num: int, val: float) -> bytes:
    return _varint((field_num << 3) | 5) + struct.pack("<f", val)


def _build_note_zdata(text: str, runs: list[bytes]) -> bytes:
    note_msg = _ld(2, text.encode("utf-8")) + b"".join(_ld(5, r) for r in runs)
    doc_msg = _ld(3, note_msg)
    root_msg = _ld(2, doc_msg)
    return gzip.compress(root_msg)


def test_decode_utf16_emoji_and_styles() -> None:
    # "标题\n😀加粗内容\n[ ] 待办"
    # UTF-16 lengths: "标题\n" = 3, "😀" = 2, "加粗" = 2, "内容\n" = 3, "待办" = 2
    text = "标题\n😀加粗内容\n待办"

    run1 = _vi(1, 3) + _ld(2, _vi(1, 0))  # Title
    run2 = _vi(1, 2)  # Emoji (2 UTF-16 code units!)
    color_red = _f32(1, 1.0) + _f32(2, 0.0) + _f32(3, 0.0) + _f32(4, 1.0)
    run3 = _vi(1, 2) + _vi(5, 1) + _ld(10, color_red)  # Bold + Red
    run4 = _vi(1, 3)  # Normal + \n
    checklist = _ld(5, _vi(2, 1))  # done = 1
    run5 = _vi(1, 2) + _ld(2, _vi(1, 103) + checklist)  # Checklist done

    zdata = _build_note_zdata(text, [run1, run2, run3, run4, run5])
    raw = RawNote(
        pk=1,
        identifier="NOTE-UUID-1",
        title="标题",
        folder_pk=1,
        folder_path="工作/项目",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        is_locked=False,
        is_deleted=False,
        data=zdata,
    )

    doc = decode_note_document(raw)
    assert len(doc.paragraphs) == 3
    assert doc.paragraphs[0].style == ParagraphType.TITLE
    assert doc.paragraphs[0].plain_text() == "标题"

    p1 = doc.paragraphs[1]
    assert p1.plain_text() == "😀加粗内容"
    assert p1.runs[0].text == "😀"
    assert p1.runs[1].text == "加粗"
    assert p1.runs[1].bold is True
    assert p1.runs[1].color is not None and p1.runs[1].color.to_css() == "rgb(255, 0, 0)"

    p2 = doc.paragraphs[2]
    assert p2.style == ParagraphType.CHECKLIST
    assert p2.checked is True
    assert p2.plain_text() == "待办"


def test_decode_hashtag_attachment() -> None:
    text = "记录 \ufffc"
    run1 = _vi(1, 3)
    run2 = _vi(1, 1) + _ld(
        12,
        _ld(1, b"ATT-HASH-1") + _ld(2, b"com.apple.notes.inlinetextattachment.hashtag"),
    )
    zdata = _build_note_zdata(text, [run1, run2])
    raw = RawNote(
        pk=2,
        identifier="NOTE-UUID-2",
        title="记录",
        folder_pk=1,
        folder_path="Notes",
        created_at=None,
        updated_at=None,
        is_locked=False,
        is_deleted=False,
        data=zdata,
        attachments={
            "ATT-HASH-1": RawAttachment(
                identifier="ATT-HASH-1",
                type_uti="com.apple.notes.inlinetextattachment.hashtag",
                title="#AI",
                filename="",
                media_identifier="",
                account_identifier="",
                url_string="",
                alt_text="#AI",
                mergeable_data=None,
            )
        },
    )
    doc = decode_note_document(raw)
    assert doc.tags == ["AI"]
    assert "#AI" in doc.plain_text()
