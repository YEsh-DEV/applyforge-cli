"""Plain-code PDF text-extraction integrity validation for ATS compatibility."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Union

from core.contracts import ATSExtractionReport

PDFInput = Union[bytes, bytearray, str, Path]

_CID_RE = re.compile(r"\(cid:\d+\)")
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_PREVIEW_CHARS = 240
_MIN_RECOMMENDED_CHARS = 30
_MAX_REPLACEMENT_RATIO = 0.05
_MIN_ALNUM_RATIO = 0.20


def _is_garbled_char(ch: str) -> bool:
    """Return True if *ch* is a Unicode replacement, PUA glyph, or unexpected control char."""
    code = ord(ch)
    if ch == "\ufffd" or ch == "\x00":
        return True
    if 0xE000 <= code <= 0xF8FF:  # Private Use Area
        return True
    if code < 32 and ch not in ("\n", "\r", "\t"):
        return True
    return False


def _build_preview(text: str, max_chars: int = _MAX_PREVIEW_CHARS) -> str:
    """Build a single-line normalized preview without control characters."""
    cleaned = "".join(" " if _is_garbled_char(ch) else ch for ch in text)
    normalized = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 3].rstrip() + "..."


def validate_pdf_ats_readability(pdf_bytes_or_path: PDFInput) -> ATSExtractionReport:
    """Validate that a PDF yields clean, readable plain text via PyPDF2.

    Checks page count, extracted character count, readability (non-empty text and
    absence of excessive replacement/garbled/CID characters), and returns a concise
    text preview.
    """
    try:
        from PyPDF2 import PdfReader
    except ImportError as exc:  # pragma: no cover - PyPDF2 is a core dependency
        return ATSExtractionReport(
            readable=False,
            warnings=[f"PyPDF2 is not installed: {exc}"],
        )

    stream_or_path: io.BytesIO | str
    if isinstance(pdf_bytes_or_path, (bytes, bytearray)):
        if not pdf_bytes_or_path:
            return ATSExtractionReport(
                readable=False,
                warnings=["PDF byte payload is empty"],
            )
        stream_or_path = io.BytesIO(bytes(pdf_bytes_or_path))
    elif isinstance(pdf_bytes_or_path, (str, Path)):
        path = Path(pdf_bytes_or_path)
        if not path.exists():
            return ATSExtractionReport(
                readable=False,
                warnings=[f"PDF file not found: {path}"],
            )
        if not path.is_file():
            return ATSExtractionReport(
                readable=False,
                warnings=[f"PDF path is not a file: {path}"],
            )
        stream_or_path = str(path)
    else:
        return ATSExtractionReport(
            readable=False,
            warnings=[f"Unsupported PDF input type: {type(pdf_bytes_or_path).__name__}"],
        )

    try:
        reader = PdfReader(stream_or_path)
        if getattr(reader, "is_encrypted", False):
            try:
                decrypt_ok = bool(reader.decrypt(""))
            except Exception:
                decrypt_ok = False
            if not decrypt_ok:
                return ATSExtractionReport(
                    readable=False,
                    warnings=["PDF is encrypted and cannot be read by ATS parsers"],
                )
        pages = list(reader.pages)
    except Exception as exc:
        return ATSExtractionReport(
            readable=False,
            warnings=[f"Failed to read PDF: {exc}"],
        )

    page_count = len(pages)
    if page_count == 0:
        return ATSExtractionReport(
            readable=False,
            page_count=0,
            warnings=["PDF has 0 pages"],
        )

    warnings: list[str] = []
    page_texts: list[str] = []
    for idx, page in enumerate(pages, start=1):
        try:
            raw_page_text = page.extract_text() or ""
        except Exception as exc:
            warnings.append(f"Failed to extract text from page {idx}: {exc}")
            raw_page_text = ""
        stripped = raw_page_text.strip()
        if not stripped and page_count > 1:
            warnings.append(f"Page {idx} yielded no extractable text")
        if stripped:
            page_texts.append(stripped)

    if page_count > 2:
        warnings.append(f"Document spans {page_count} pages (may exceed standard 1-2 page ATS limit)")

    full_text = "\n\n".join(page_texts)
    normalized_text = _WHITESPACE_RE.sub(" ", full_text).strip()
    char_count = len(normalized_text)
    preview = _build_preview(full_text)

    if char_count == 0:
        warnings.append(
            "No extractable text found in PDF (possible scanned image or outlined fonts)"
        )
        return ATSExtractionReport(
            readable=False,
            char_count=0,
            page_count=page_count,
            extracted_preview="",
            warnings=warnings,
        )

    readable = True
    non_ws_chars = [ch for ch in full_text if not ch.isspace()]
    total_non_ws = len(non_ws_chars)

    garbled_count = sum(1 for ch in non_ws_chars if _is_garbled_char(ch))
    cid_matches = _CID_RE.findall(full_text)
    cid_char_count = sum(len(m) for m in cid_matches)

    bad_ratio = (garbled_count + cid_char_count) / max(total_non_ws, 1)
    if garbled_count >= 3 and bad_ratio > _MAX_REPLACEMENT_RATIO:
        readable = False
        warnings.append(
            f"Excessive replacement or garbled characters detected ({garbled_count} of {total_non_ws} chars)"
        )
    elif garbled_count > 0 and bad_ratio > _MAX_REPLACEMENT_RATIO:
        readable = False
        warnings.append(
            f"Excessive replacement or garbled characters detected ({garbled_count} of {total_non_ws} chars)"
        )

    if len(cid_matches) >= 3 or (cid_matches and cid_char_count / max(total_non_ws, 1) > 0.10):
        readable = False
        warnings.append(
            f"Unmapped font glyphs detected ({len(cid_matches)} CID placeholders)"
        )

    alnum_count = sum(1 for ch in non_ws_chars if ch.isalnum())
    if total_non_ws >= 10 and (alnum_count / total_non_ws) < _MIN_ALNUM_RATIO:
        readable = False
        warnings.append("Extracted PDF text appears garbled (low alphanumeric content)")

    if readable and char_count < _MIN_RECOMMENDED_CHARS:
        warnings.append(f"Extracted text is very short ({char_count} characters)")

    return ATSExtractionReport(
        readable=readable,
        char_count=char_count,
        page_count=page_count,
        extracted_preview=preview,
        warnings=warnings,
    )
