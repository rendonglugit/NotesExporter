"""Local offline OCR (in-process macOS Vision via PyObjC) and PDF text extraction."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable, Optional

from pypdf import PdfReader

from .ast import NoteDocument

logger = logging.getLogger("notes_exporter")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".heic", ".heif", ".tiff", ".bmp", ".webp"}


def extract_image_ocr(image_path: Path) -> str:
    """Run macOS Vision OCR directly in-process via PyObjC (fast, zero subprocess)."""
    if not image_path.is_file():
        return ""
    t0 = time.monotonic()
    try:
        import Foundation
        import Vision

        url = Foundation.NSURL.fileURLWithPath_(str(image_path))
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        request.setRecognitionLanguages_(["zh-Hans", "zh-Hant", "en-US"])

        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
        success, err = handler.performRequests_error_([request], None)
        if not success:
            logger.warning("Vision OCR failed for %s: %s", image_path.name, err)
            return ""

        lines: list[str] = []
        for obs in request.results() or []:
            candidates = obs.topCandidates_(1)
            if candidates and len(candidates) > 0:
                lines.append(str(candidates[0].string()))
        text = "\n".join(lines).strip()
        logger.info(
            "OCR finished for %s in %.2fs (%d chars)",
            image_path.name,
            time.monotonic() - t0,
            len(text),
        )
        return text
    except Exception as exc:
        logger.warning("OCR skipped for %s: %s", image_path.name, exc)
        return ""


def extract_pdf_text(pdf_path: Path, max_pages: int = 30) -> str:
    """Extract embedded text from a PDF file using pypdf."""
    if not pdf_path.is_file():
        return ""
    try:
        reader = PdfReader(str(pdf_path))
        chunks: list[str] = []
        for page in reader.pages[:max_pages]:
            txt = (page.extract_text() or "").strip()
            if txt:
                chunks.append(txt)
        return "\n\n".join(chunks).strip()
    except Exception:
        return ""


def enrich_document_with_ocr(
    doc: NoteDocument,
    export_root: Path,
    status_cb: Optional[Callable[[str], None]] = None,
) -> None:
    """Populate `ocr_text` on supported attachments inside `doc`."""
    atts = [a for a in doc.attachments if a.local_rel_path]
    for idx, att in enumerate(atts, start=1):
        file_path = export_root / att.local_rel_path
        ext = file_path.suffix.lower()
        if ext in IMAGE_EXTS:
            if status_cb is not None:
                status_cb(f"OCR 识别图片 ({idx}/{len(atts)}): {file_path.name}")
            logger.info("Note '%s': running OCR on %s", doc.title, file_path.name)
            att.ocr_text = extract_image_ocr(file_path)
        elif ext == ".pdf":
            if status_cb is not None:
                status_cb(f"提取 PDF 文本 ({idx}/{len(atts)}): {file_path.name}")
            logger.info("Note '%s': extracting PDF text from %s", doc.title, file_path.name)
            att.ocr_text = extract_pdf_text(file_path)
