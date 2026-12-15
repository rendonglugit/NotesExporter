"""Pure-Python Protobuf wire parser for Apple Notes ZDATA and ICTable payloads."""

from __future__ import annotations

import gzip
import re
import struct
from typing import Optional

from .ast import (
    AttachmentRef,
    Color,
    NoteDocument,
    Paragraph,
    ParagraphType,
    TableBlock,
    TextRun,
)
from .db import RawAttachment, RawNote

STYLE_TYPE_MAP = {
    0: ParagraphType.TITLE,
    1: ParagraphType.HEADING,
    2: ParagraphType.SUBHEADING,
    4: ParagraphType.MONOSPACE,
    100: ParagraphType.BULLET_LIST,
    101: ParagraphType.DASHED_LIST,
    102: ParagraphType.NUMBERED_LIST,
    103: ParagraphType.CHECKLIST,
}

HASHTAG_RE = re.compile(r"(?:^|\s)(#[\w\u4e00-\u9fff\-_/]+)")


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    raise ValueError("Truncated varint in protobuf payload")


def parse_wire(buf: bytes) -> dict[int, list[tuple[int, object]]]:
    """Parse a protobuf message into {field_number: [(wire_type, value), ...]}."""
    fields: dict[int, list[tuple[int, object]]] = {}
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:  # varint
            val, pos = _read_varint(buf, pos)
        elif wire_type == 1:  # 64-bit
            val = buf[pos : pos + 8]
            pos += 8
        elif wire_type == 2:  # length-delimited
            length, pos = _read_varint(buf, pos)
            val = buf[pos : pos + length]
            pos += length
        elif wire_type == 5:  # 32-bit
            val = buf[pos : pos + 4]
            pos += 4
        else:
            break
        fields.setdefault(field_num, []).append((wire_type, val))
    return fields


def _first_bytes(fields: dict[int, list[tuple[int, object]]], num: int) -> Optional[bytes]:
    for wt, val in fields.get(num, []):
        if wt == 2 and isinstance(val, bytes):
            return val
    return None


def _first_str(fields: dict[int, list[tuple[int, object]]], num: int) -> str:
    b = _first_bytes(fields, num)
    return b.decode("utf-8", errors="replace") if b is not None else ""


def _first_int(fields: dict[int, list[tuple[int, object]]], num: int, default: int = 0) -> int:
    for wt, val in fields.get(num, []):
        if wt == 0 and isinstance(val, int):
            return val
    return default


def _first_float(fields: dict[int, list[tuple[int, object]]], num: int, default: float = 0.0) -> float:
    for wt, val in fields.get(num, []):
        if wt == 5 and isinstance(val, bytes) and len(val) == 4:
            return struct.unpack("<f", val)[0]
    return default


def maybe_gunzip(data: bytes) -> bytes:
    if data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    return data


def _parse_color(raw: bytes) -> Color:
    f = parse_wire(raw)
    return Color(
        r=_first_float(f, 1, 0.0),
        g=_first_float(f, 2, 0.0),
        b=_first_float(f, 3, 0.0),
        a=_first_float(f, 4, 1.0),
    )


def _parse_paragraph_style(raw: bytes) -> tuple[ParagraphType, int, bool, bool]:
    f = parse_wire(raw)
    style_code = _first_int(f, 1, -1)
    style = STYLE_TYPE_MAP.get(style_code, ParagraphType.BODY)
    indent = _first_int(f, 4, 0)
    blockquote = _first_int(f, 8, 0) != 0
    checked = False
    checklist_raw = _first_bytes(f, 5)
    if checklist_raw:
        cf = parse_wire(checklist_raw)
        checked = _first_int(cf, 2, 0) != 0
    if blockquote and style == ParagraphType.BODY:
        style = ParagraphType.BLOCKQUOTE
    return style, indent, checked, blockquote


def parse_ic_table(mergeable_data: Optional[bytes]) -> Optional[TableBlock]:
    """Best-effort extraction of cell texts from an Apple Notes ICTable payload."""
    if not mergeable_data:
        return None
    try:
        raw = maybe_gunzip(mergeable_data)
        root = parse_wire(raw)
        # MergeableDataProto -> field 2: mergable_data_object -> field 3: mergeable_data_object_data
        mdo = _first_bytes(root, 2)
        if not mdo:
            return None
        mdo_fields = parse_wire(mdo)
        obj_data = _first_bytes(mdo_fields, 3)
        if not obj_data:
            return None
        obj_fields = parse_wire(obj_data)

        # Collect all Note objects inside MergeableDataObjectData (field 10: mergeable_data_object_entry)
        # Each entry may contain a custom_map / dictionary / note
        cell_texts: list[str] = []
        rows_count = 0
        cols_count = 0

        for wt, entry_bytes in obj_fields.get(5, []):
            if wt != 2 or not isinstance(entry_bytes, bytes):
                continue
            ef = parse_wire(entry_bytes)
            # Check for Note (field 10) inside entry
            note_bytes = _first_bytes(ef, 10)
            if note_bytes:
                nf = parse_wire(note_bytes)
                txt = _first_str(nf, 2).strip()
                cell_texts.append(txt)
            # Check for OrderedSet (field 12) which often stores row/column counts
            os_bytes = _first_bytes(ef, 12)
            if os_bytes:
                osf = parse_wire(os_bytes)
                arr_bytes = _first_bytes(osf, 1)
                if arr_bytes:
                    af = parse_wire(arr_bytes)
                    cnt = len(af.get(2, []))
                    if cnt > 0:
                        if rows_count == 0:
                            rows_count = cnt
                        elif cols_count == 0:
                            cols_count = cnt

        if not cell_texts:
            return None

        if rows_count > 0 and cols_count > 0 and rows_count * cols_count >= len(cell_texts):
            grid: list[list[str]] = []
            idx = 0
            for _ in range(rows_count):
                row = []
                for _ in range(cols_count):
                    row.append(cell_texts[idx] if idx < len(cell_texts) else "")
                    idx += 1
                grid.append(row)
            return TableBlock(rows=grid)

        return TableBlock(rows=[[t] for t in cell_texts])
    except Exception:
        return None


def decode_note_document(raw_note: RawNote) -> NoteDocument:
    """Decode RawNote ZDATA protobuf into a structured NoteDocument."""
    tags: set[str] = set()
    doc_attachments: list[AttachmentRef] = []

    if raw_note.is_locked or not raw_note.data:
        return NoteDocument(
            note_id=raw_note.identifier,
            title=raw_note.title,
            folder_path=raw_note.folder_path,
            tags=[],
            created_at=raw_note.created_at,
            updated_at=raw_note.updated_at,
            paragraphs=[],
            attachments=[],
            is_locked=raw_note.is_locked,
        )

    payload = maybe_gunzip(raw_note.data)
    root = parse_wire(payload)
    document_bytes = _first_bytes(root, 2)
    if not document_bytes:
        return NoteDocument(
            note_id=raw_note.identifier,
            title=raw_note.title,
            folder_path=raw_note.folder_path,
            tags=[],
            created_at=raw_note.created_at,
            updated_at=raw_note.updated_at,
        )

    doc_fields = parse_wire(document_bytes)
    note_bytes = _first_bytes(doc_fields, 3)
    if not note_bytes:
        return NoteDocument(
            note_id=raw_note.identifier,
            title=raw_note.title,
            folder_path=raw_note.folder_path,
            tags=[],
            created_at=raw_note.created_at,
            updated_at=raw_note.updated_at,
        )

    note_fields = parse_wire(note_bytes)
    note_text = _first_str(note_fields, 2)
    utf16_bytes = note_text.encode("utf-16-le")
    total_utf16_units = len(utf16_bytes) // 2

    paragraphs: list[Paragraph] = []
    cur_para = Paragraph()
    cursor = 0

    def push_paragraph() -> None:
        nonlocal cur_para
        paragraphs.append(cur_para)
        cur_para = Paragraph()

    def apply_style(para: Paragraph, style_bytes: Optional[bytes]) -> None:
        if not style_bytes:
            return
        stype, indent, checked, blockquote = _parse_paragraph_style(style_bytes)
        para.style = stype
        para.indent = indent
        para.checked = checked
        para.blockquote = blockquote

    for wt, run_bytes in note_fields.get(5, []):
        if wt != 2 or not isinstance(run_bytes, bytes):
            continue
        rf = parse_wire(run_bytes)
        length = _first_int(rf, 1, 0)
        if length <= 0:
            continue

        end_cursor = min(total_utf16_units, cursor + length)
        chunk = utf16_bytes[cursor * 2 : end_cursor * 2].decode("utf-16-le", errors="replace")
        cursor = end_cursor

        para_style_bytes = _first_bytes(rf, 2)
        font_weight = _first_int(rf, 5, 0)
        bold = bool(font_weight & 1)
        italic = bool(font_weight & 2)
        underline = _first_int(rf, 6, 0) != 0
        strikethrough = _first_int(rf, 7, 0) != 0
        superscript = _first_int(rf, 8, 0)
        link = _first_str(rf, 9) or None
        color_bytes = _first_bytes(rf, 10)
        color = _parse_color(color_bytes) if color_bytes else None

        att_ref: Optional[AttachmentRef] = None
        att_bytes = _first_bytes(rf, 12)
        if att_bytes:
            af = parse_wire(att_bytes)
            att_id = _first_str(af, 1)
            att_uti = _first_str(af, 2)
            raw_att = raw_note.attachments.get(att_id)
            if raw_att:
                is_hashtag = "hashtag" in (raw_att.type_uti or att_uti).lower()
                hashtag_text = raw_att.alt_text or raw_att.title
                if is_hashtag and hashtag_text:
                    tags.add(hashtag_text.lstrip("#"))
                table_block = (
                    parse_ic_table(raw_att.mergeable_data)
                    if (raw_att.type_uti or att_uti) == "com.apple.notes.table"
                    else None
                )
                att_ref = AttachmentRef(
                    identifier=att_id,
                    type_uti=raw_att.type_uti or att_uti,
                    title=raw_att.title,
                    filename=raw_att.filename,
                    url=raw_att.url_string,
                    table=table_block,
                    is_hashtag=is_hashtag,
                    hashtag_text=hashtag_text,
                )
            else:
                att_ref = AttachmentRef(identifier=att_id, type_uti=att_uti)
            if att_ref and not att_ref.is_hashtag:
                doc_attachments.append(att_ref)

        # Split chunk by newlines so each Paragraph has its exact paragraph_style
        parts = chunk.split("\n")
        for idx, part in enumerate(parts):
            if para_style_bytes and not cur_para.runs and cur_para.style == ParagraphType.BODY:
                apply_style(cur_para, para_style_bytes)

            if part or (att_ref is not None and idx == 0):
                # Strip object replacement char U+FFFC when attachment is resolved
                clean_text = part.replace("\ufffc", "") if att_ref is not None else part
                if att_ref is not None and att_ref.is_hashtag and att_ref.hashtag_text:
                    clean_text = att_ref.hashtag_text if att_ref.hashtag_text.startswith("#") else f"#{att_ref.hashtag_text}"
                    att_for_run = None
                else:
                    att_for_run = att_ref if idx == 0 else None

                if clean_text or att_for_run is not None:
                    cur_para.runs.append(
                        TextRun(
                            text=clean_text,
                            bold=bold,
                            italic=italic,
                            underline=underline,
                            strikethrough=strikethrough,
                            monospace=(cur_para.style == ParagraphType.MONOSPACE),
                            superscript=superscript,
                            link=link,
                            color=color,
                            attachment=att_for_run,
                        )
                    )
                    for match in HASHTAG_RE.findall(clean_text):
                        tags.add(match.lstrip("#"))

            if idx < len(parts) - 1:
                push_paragraph()

    if cur_para.runs or not paragraphs:
        push_paragraph()

    return NoteDocument(
        note_id=raw_note.identifier,
        title=raw_note.title,
        folder_path=raw_note.folder_path,
        tags=sorted(tags),
        created_at=raw_note.created_at,
        updated_at=raw_note.updated_at,
        paragraphs=paragraphs,
        attachments=doc_attachments,
        is_locked=False,
    )
