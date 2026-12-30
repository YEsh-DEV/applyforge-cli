"""Plain-code PDF text-extraction integrity validation for ATS compatibility."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Union

from core.contracts import ATSExtractionReport, VerificationIssue

PDFInput = Union[bytes, bytearray, str, Path]

_CID_RE = re.compile(r"\(cid:\d+\)")
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_PREVIEW_CHARS = 240
_MIN_RECOMMENDED_CHARS = 30
_MAX_REPLACEMENT_RATIO = 0.05
_MIN_ALNUM_RATIO = 0.20

_MAX_BULLET_CHARS = 280
_MAX_ATS_PAGES = 2
_MIN_SUBSTANTIAL_COVER_LETTER_CHARS = 200
_MAX_COVER_LETTER_WORDS = 500

_H1_HEADER_RE = re.compile(r"^\s*#\s+\S+", re.MULTILINE)
_SECTION_HEADING_RE = re.compile(
    r"^\s{0,3}(?:#{2,6}\s*|\*\*)([A-Za-z][A-Za-z0-9 &/_-]{1,60})(?:\*\*)?\s*:?\s*$",
    re.MULTILINE,
)
_BULLET_LINE_RE = re.compile(r"^\s*[-*•]\s+(.+)$", re.MULTILINE)
_PLACEHOLDER_TOKEN_RE = re.compile(
    r"\[(?:Company|Role|X|Y|Z|N)\]|\b(?:TBD|TODO|PLACEHOLDER)\b",
    re.IGNORECASE,
)
_CASUAL_GREETING_RE = re.compile(
    r"^\s*(?:hey(?:\s+(?:there|all|team|folks))?|hi\s+there|yo|sup|what(?:'|’)?s\s+up)\b",
    re.IGNORECASE,
)
_FORMAL_SALUTATION_RE = re.compile(r"^\s*dear\s+\S+", re.IGNORECASE | re.MULTILINE)
_FORMAL_CLOSING_RE = re.compile(
    r"^\s*(?:sincerely|best\s+regards|regards|thank\s+you|respectfully)\b",
    re.IGNORECASE,
)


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


def _find_unresolved_placeholders(text: str) -> list[str]:
    """Return unique unresolved placeholder tokens found in *text* in order."""
    seen: set[str] = set()
    found: list[str] = []
    for match in _PLACEHOLDER_TOKEN_RE.finditer(text):
        token = match.group(0)
        key = token.lower()
        if key not in seen:
            seen.add(key)
            found.append(token)
    return found


def _check_placeholders(text: str, doc_label: str) -> list[VerificationIssue]:
    """Emit an error issue if *text* contains unresolved template placeholders."""
    placeholders = _find_unresolved_placeholders(text)
    if not placeholders:
        return []
    return [
        VerificationIssue(
            severity="error",
            category="consistency",
            message=f"{doc_label} contains unresolved placeholder token(s)",
            detail=", ".join(placeholders),
        )
    ]


def validate_resume_format(
    resume_markdown: str,
    *,
    ats_report: ATSExtractionReport | None = None,
) -> list[VerificationIssue]:
    """Deterministically validate Markdown resume structure, placeholders, bullets, and page count."""
    issues: list[VerificationIssue] = []
    stripped = (resume_markdown or "").strip()
    if not stripped:
        return [
            VerificationIssue(
                severity="error",
                category="ats_pdf",
                message="Resume markdown is empty",
                detail="Provide structured Markdown with a candidate header and ATS sections",
            )
        ]

    has_h1 = bool(_H1_HEADER_RE.search(stripped))
    headings = [m.group(1).strip().lower() for m in _SECTION_HEADING_RE.finditer(stripped)]

    if not has_h1 and not headings:
        issues.append(
            VerificationIssue(
                severity="error",
                category="ats_pdf",
                message="Resume markdown lacks candidate header (# Name) and ATS section headings",
                detail="Include a '# Full Name' header and standard sections (Education, Skills, Experience/Projects)",
            )
        )
    else:
        if not has_h1:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="ats_pdf",
                    message="Resume is missing a candidate header (# Full Name)",
                )
            )

        required_groups: tuple[tuple[str, tuple[str, ...]], ...] = (
            ("Education", ("education", "academic")),
            ("Skills", ("skill", "technolog", "stack", "tool")),
            ("Projects or Experience", ("project", "experience", "employment", "work")),
        )
        missing_sections = [
            label
            for label, keywords in required_groups
            if not any(any(kw in heading for kw in keywords) for heading in headings)
        ]
        if missing_sections:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="ats_pdf",
                    message=f"Resume is missing standard ATS section heading(s): {', '.join(missing_sections)}",
                )
            )

    issues.extend(_check_placeholders(stripped, "Resume"))

    for idx, match in enumerate(_BULLET_LINE_RE.finditer(stripped), start=1):
        bullet_text = match.group(1).strip()
        if len(bullet_text) > _MAX_BULLET_CHARS:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="ats_pdf",
                    message=(
                        f"Resume bullet #{idx} exceeds {_MAX_BULLET_CHARS} characters "
                        f"({len(bullet_text)} chars; keep to <= 2 lines)"
                    ),
                    detail=bullet_text[:120],
                )
            )

    if ats_report is not None and ats_report.page_count > _MAX_ATS_PAGES:
        issues.append(
            VerificationIssue(
                severity="warning",
                category="ats_pdf",
                message=(
                    f"Resume spans {ats_report.page_count} pages "
                    f"(exceeds standard 1-{_MAX_ATS_PAGES} page ATS limit)"
                ),
                detail="Trim content to 1 page for early-career roles or <= 2 pages maximum",
            )
        )

    return issues


def validate_cover_letter_format(cover_letter_text: str) -> list[VerificationIssue]:
    """Deterministically validate cover letter placeholders, tone, and formal structure."""
    stripped = (cover_letter_text or "").strip()
    if not stripped:
        return []

    issues: list[VerificationIssue] = []
    issues.extend(_check_placeholders(stripped, "Cover letter"))

    non_empty_lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    for line in non_empty_lines[:5]:
        if _CASUAL_GREETING_RE.match(line):
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="consistency",
                    message="Cover letter uses casual greeting instead of a formal salutation",
                    detail=line[:120],
                )
            )
            break

    if len(stripped) >= _MIN_SUBSTANTIAL_COVER_LETTER_CHARS:
        if not _FORMAL_SALUTATION_RE.search(stripped):
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="consistency",
                    message="Cover letter is missing a formal salutation (e.g., 'Dear Hiring Manager,')",
                )
            )

        if not any(_FORMAL_CLOSING_RE.match(line) for line in non_empty_lines[-5:]):
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="consistency",
                    message="Cover letter is missing a formal closing (e.g., 'Sincerely,' or 'Best regards,')",
                )
            )

        paragraphs = [p for p in re.split(r"\r?\n\s*\r?\n", stripped) if p.strip()]
        if len(paragraphs) < 2:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="consistency",
                    message="Cover letter should use multi-paragraph structure (>= 2 paragraphs)",
                )
            )

        word_count = len(stripped.split())
        if word_count > _MAX_COVER_LETTER_WORDS:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="consistency",
                    message=(
                        f"Cover letter has {word_count} words "
                        f"(exceeds {_MAX_COVER_LETTER_WORDS}-word / 1-page limit)"
                    ),
                )
            )

    return issues
