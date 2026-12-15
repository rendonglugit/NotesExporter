"""Unified intermediate document AST for Apple Notes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class ParagraphType(str, Enum):
    BODY = "body"
    TITLE = "title"
    HEADING = "heading"
    SUBHEADING = "subheading"
    MONOSPACE = "monospace"
    BULLET_LIST = "bullet_list"
    DASHED_LIST = "dashed_list"
    NUMBERED_LIST = "numbered_list"
    CHECKLIST = "checklist"
    BLOCKQUOTE = "blockquote"


@dataclass
class Color:
    r: float
    g: float
    b: float
    a: float = 1.0

    def to_css(self) -> str:
        ri = max(0, min(255, int(round(self.r * 255))))
        gi = max(0, min(255, int(round(self.g * 255))))
        bi = max(0, min(255, int(round(self.b * 255))))
        if self.a < 0.99:
            return f"rgba({ri}, {gi}, {bi}, {self.a:.2f})"
        return f"rgb({ri}, {gi}, {bi})"


@dataclass
class TableBlock:
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class AttachmentRef:
    identifier: str
    type_uti: str
    title: str = ""
    filename: str = ""
    url: str = ""
    local_rel_path: str = ""
    ocr_text: str = ""
    table: Optional[TableBlock] = None
    is_hashtag: bool = False
    hashtag_text: str = ""


@dataclass
class TextRun:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False
    monospace: bool = False
    superscript: int = 0
    link: Optional[str] = None
    color: Optional[Color] = None
    attachment: Optional[AttachmentRef] = None


@dataclass
class Paragraph:
    style: ParagraphType = ParagraphType.BODY
    indent: int = 0
    checked: bool = False
    blockquote: bool = False
    runs: list[TextRun] = field(default_factory=list)

    def plain_text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass
class NoteDocument:
    note_id: str
    title: str
    folder_path: str
    tags: list[str]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    paragraphs: list[Paragraph] = field(default_factory=list)
    attachments: list[AttachmentRef] = field(default_factory=list)
    is_locked: bool = False

    def plain_text(self) -> str:
        return "\n".join(p.plain_text() for p in self.paragraphs)
