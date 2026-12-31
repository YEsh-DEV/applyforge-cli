"""Plain-code PDF text-extraction integrity validation for ATS compatibility."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Literal, Union

from core.contracts import ATSExtractionReport, VerificationIssue, VisualPageMetric, VisualQAReport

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
_LIGATURE_RE = re.compile(r"[\ufb00-\ufb06]")
_SYMBOL_EMOJI_RE = re.compile(r"[\u2600-\u27bf\u2500-\u25ff\U0001F000-\U0001FAFF]")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")

_DATE_STYLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("iso_ym", re.compile(r"\b(?:19|20)\d{2}-(?:0[1-9]|1[0-2])\b")),
    ("slash_my", re.compile(r"\b(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}\b")),
    (
        "full_month",
        re.compile(
            r"\b(?:January|February|March|April|August|September|October|November|December)\s+(?:19|20)\d{2}\b"
        ),
    ),
    (
        "abbr_month",
        re.compile(r"\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(?:19|20)\d{2}\b"),
    ),
)

_CLICHE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stock_ai_phrase", re.compile(r"\b(?:delve|tapestry|testament|pivotal|realm|plethora|myriad)\b", re.I)),
    ("cliche_verb", re.compile(r"\b(?:spearhead\w*|synerg\w*|revolutioniz\w*|pioneer\w*)\b", re.I)),
    ("buzzword_adj", re.compile(r"\b(?:results-driven|detail-oriented|self-starter|proven track record|thought leader\w*)\b", re.I)),
    ("cliche_opener", re.compile(r"\b(?:I am excited to apply|I am thrilled to apply|Please find my resume attached)\b", re.I)),
)
_PASSIVE_BULLET_OPENER_RE = re.compile(
    r"^(?:Assisted|Helped|Participated|Supported|Contributed to|Involved in|Worked on|Responsible for|Duties included)\b",
    re.I,
)
_BULLET_PRONOUN_RE = re.compile(r"(?<![\w/-])(I|[Mm]e|[Mm]y|[Ww]e|[Oo]ur|us)(?![\w/-])")
_TRAILING_ING_RIDER_RE = re.compile(
    r",\s+(?:ensuring|enabling|fostering|driving|resulting in|showcasing|highlighting|demonstrating|leveraging)\b",
    re.I,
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


def validate_typography_and_dates(text: str, *, doc_label: str = "Resume") -> list[VerificationIssue]:
    """Detect Unicode ligatures, emojis/icons, zero-width chars, and mixed date formats."""
    stripped = (text or "").strip()
    if not stripped:
        return []

    issues: list[VerificationIssue] = []
    if _LIGATURE_RE.search(stripped):
        issues.append(
            VerificationIssue(
                severity="warning",
                category="ats_pdf",
                message=f"{doc_label} contains Unicode ligature glyph(s) that can split words in ATS parsers",
            )
        )
    if _SYMBOL_EMOJI_RE.search(stripped):
        issues.append(
            VerificationIssue(
                severity="warning",
                category="ats_pdf",
                message=f"{doc_label} contains icon/emoji/box-drawing symbols that may break ATS extraction",
            )
        )
    if _ZERO_WIDTH_RE.search(stripped):
        issues.append(
            VerificationIssue(
                severity="warning",
                category="ats_pdf",
                message=f"{doc_label} contains hidden zero-width or soft-hyphen characters",
            )
        )

    matched_styles = [name for name, pat in _DATE_STYLE_PATTERNS if pat.search(stripped)]
    if len(matched_styles) >= 2:
        issues.append(
            VerificationIssue(
                severity="warning",
                category="consistency",
                message=f"{doc_label} mixes incompatible date formats ({', '.join(matched_styles)})",
                detail="Use one consistent format such as 'Mon YYYY - Mon YYYY' across all entries",
            )
        )
    return issues


def lint_human_voice(
    text: str,
    *,
    doc_type: Literal["resume", "cover_letter"] = "resume",
) -> list[VerificationIssue]:
    """Advisory human-voice lint (never forces numeric metrics or rejects valid technical terms)."""
    stripped = (text or "").strip()
    if not stripped:
        return []

    issues: list[VerificationIssue] = []
    doc_label = "Resume" if doc_type == "resume" else "Cover letter"

    for _, pat in _CLICHE_PATTERNS:
        m = pat.search(stripped)
        if m:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="style",
                    message=f"{doc_label} contains generic cliché phrasing: '{m.group(0)}'",
                )
            )

    if doc_type == "resume":
        openers: dict[str, int] = {}
        for idx, match in enumerate(_BULLET_LINE_RE.finditer(stripped), start=1):
            bullet = match.group(1).strip()
            if _PASSIVE_BULLET_OPENER_RE.match(bullet):
                issues.append(
                    VerificationIssue(
                        severity="warning",
                        category="style",
                        message=f"Resume bullet #{idx} opens with passive/bystander phrasing",
                        detail=bullet[:100],
                    )
                )
            if _BULLET_PRONOUN_RE.search(bullet):
                issues.append(
                    VerificationIssue(
                        severity="warning",
                        category="style",
                        message=f"Resume bullet #{idx} uses first-person pronouns",
                        detail=bullet[:100],
                    )
                )
            if _TRAILING_ING_RIDER_RE.search(bullet):
                issues.append(
                    VerificationIssue(
                        severity="warning",
                        category="style",
                        message=f"Resume bullet #{idx} appends a trailing ', -ing' filler clause",
                        detail=bullet[:100],
                    )
                )
            first_word = bullet.split(None, 1)[0].lower() if bullet.split() else ""
            if first_word:
                openers[first_word] = openers.get(first_word, 0) + 1

        repeated = [w for w, count in openers.items() if count >= 3]
        if repeated:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="style",
                    message=f"Resume repeats the same opening verb >= 3 times: {', '.join(sorted(repeated))}",
                )
            )
    else:
        for line_idx, line in enumerate(stripped.splitlines(), start=1):
            if _TRAILING_ING_RIDER_RE.search(line):
                issues.append(
                    VerificationIssue(
                        severity="warning",
                        category="style",
                        message=f"Cover letter line {line_idx} uses a trailing ', -ing' filler clause",
                    )
                )
                break

    return issues


def check_keyword_survival(source_markdown: str, pdf_text: str, keywords: list[str] | None = None) -> list[str]:
    """Return keywords present in *source_markdown* that vanished in extracted *pdf_text*."""
    src_norm = _WHITESPACE_RE.sub(" ", (source_markdown or "").lower())
    pdf_norm = _WHITESPACE_RE.sub(" ", (pdf_text or "").lower())
    candidates = keywords or re.findall(r"[A-Za-z][A-Za-z0-9.+#/-]{2,}", source_markdown or "")
    seen: set[str] = set()
    missing: list[str] = []
    for kw in candidates:
        low = kw.strip().lower()
        if not low or low in seen or len(low) < 3:
            continue
        seen.add(low)
        if low in src_norm and low not in pdf_norm:
            missing.append(kw)
    return missing[:20]


def render_pdf_pages_to_png(
    pdf_path: Path,
    output_dir: Path | None = None,
    *,
    dpi: int = 100,
) -> list[Path]:
    """Render all pages of *pdf_path* to PNG images using ``pdftoppm`` when installed."""
    if not shutil.which("pdftoppm") or not pdf_path.is_file():
        return []
    target_dir = output_dir or pdf_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    prefix = target_dir / f"{pdf_path.stem}_page"
    for old in target_dir.glob(f"{pdf_path.stem}_page-*.png"):
        old.unlink()
    proc = subprocess.run(
        ["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return sorted(target_dir.glob(f"{pdf_path.stem}_page-*.png"))


def _inspect_png_page(png_path: Path) -> tuple[float, bool, bool]:
    """Return (ink_ratio, is_blank, edge_clipping_detected) via Pillow if available."""
    try:
        from PIL import Image
    except ImportError:
        return 0.0, False, False

    with Image.open(png_path) as im:
        gray = im.convert("L")
        w, h = gray.size
        pixels: list[int] = list(gray.tobytes())
        total = max(len(pixels), 1)
        dark = sum(1 for v in pixels if v < 240)
        ink_ratio = dark / total
        is_blank = ink_ratio < 0.002

        # Check outer 5px frame for non-white ink indicating clipped/overflowing text.
        border_dark = False
        margin = 5
        for y in range(h):
            row_off = y * w
            if y < margin or y >= h - margin:
                if any(pixels[row_off + x] < 200 for x in range(w)):
                    border_dark = True
                    break
            else:
                if any(pixels[row_off + x] < 200 for x in range(margin)) or any(
                    pixels[row_off + x] < 200 for x in range(max(w - margin, 0), w)
                ):
                    border_dark = True
                    break
        return ink_ratio, is_blank, border_dark


def inspect_pdf_visual_layout(
    pdf_bytes_or_path: PDFInput,
    *,
    source_markdown: str = "",
    render_dir: Path | None = None,
    max_pages: int = 2,
    keywords: list[str] | None = None,
) -> VisualQAReport:
    """Run deterministic PDF text, font, widow, overflow, and rendered-PNG checks.

    Sets ``visually_inspected=False`` — code metrics do not substitute for viewing
    rendered page images with human or multimodal inspection.
    """
    ats = validate_pdf_ats_readability(pdf_bytes_or_path)
    warnings = list(ats.warnings)
    errors: list[str] = []
    if not ats.readable:
        errors.append("PDF failed plain-text ATS extraction")
    if ats.page_count > max_pages:
        warnings.append(f"PDF spans {ats.page_count} pages (expected <= {max_pages})")

    widows: list[str] = []
    font_warnings: list[str] = []
    page_texts: list[str] = []

    try:
        from PyPDF2 import PdfReader

        stream_or_path: io.BytesIO | str = (
            io.BytesIO(bytes(pdf_bytes_or_path))
            if isinstance(pdf_bytes_or_path, (bytes, bytearray))
            else str(pdf_bytes_or_path)
        )
        reader = PdfReader(stream_or_path)
        for p_idx, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            page_texts.append(text)
            for line in text.splitlines():
                stripped_line = line.strip()
                words = stripped_line.split()
                if (
                    len(words) == 1
                    and 2 <= len(stripped_line) <= 14
                    and not stripped_line.isupper()
                    and stripped_line.lower().rstrip(",") not in {"sincerely", "regards", "respectfully"}
                ):
                    widows.append(f"p{p_idx}: '{stripped_line}'")
            try:
                resources = page.get("/Resources") or {}
                fonts = resources.get("/Font") if hasattr(resources, "get") else None
                if fonts and hasattr(fonts, "items"):
                    for fname, fref in fonts.items():
                        fobj = fref.get_object() if hasattr(fref, "get_object") else fref
                        desc = fobj.get("/FontDescriptor") if hasattr(fobj, "get") else None
                        if desc and hasattr(desc, "get_object"):
                            desc_obj = desc.get_object()
                            has_embed = any(
                                k in desc_obj for k in ("/FontFile", "/FontFile2", "/FontFile3")
                            )
                            if not has_embed:
                                font_warnings.append(f"p{p_idx} font {fname} may rely on viewer substitution")
            except Exception as exc:
                warnings.append(f"Font check skipped on page {p_idx}: {exc}")
    except Exception as exc:
        warnings.append(f"Detailed PyPDF2 structure scan skipped: {exc}")

    full_extracted = "\n".join(page_texts)
    missing_keywords = check_keyword_survival(source_markdown, full_extracted, keywords=keywords) if source_markdown else []
    if missing_keywords:
        warnings.append(f"Words from markdown missing in PDF text: {', '.join(missing_keywords[:8])}")
    if widows:
        warnings.append(f"Potential single-word trailing widow lines: {', '.join(widows[:5])}")

    png_paths: list[Path] = []
    temp_ctx: tempfile.TemporaryDirectory[str] | None = None
    pdf_file: Path | None = None
    if isinstance(pdf_bytes_or_path, (str, Path)) and Path(pdf_bytes_or_path).is_file():
        pdf_file = Path(pdf_bytes_or_path)
    elif isinstance(pdf_bytes_or_path, (bytes, bytearray)) and pdf_bytes_or_path:
        temp_ctx = tempfile.TemporaryDirectory(prefix="af-vqa-")
        pdf_file = Path(temp_ctx.name) / "doc.pdf"
        pdf_file.write_bytes(bytes(pdf_bytes_or_path))

    try:
        if pdf_file is not None:
            target_png_dir = render_dir or pdf_file.parent
            png_paths = render_pdf_pages_to_png(pdf_file, output_dir=target_png_dir)

        page_metrics: list[VisualPageMetric] = []
        blank_pages: list[int] = []
        clipped_pages: list[int] = []
        underfilled_pages: list[int] = []

        for idx in range(1, ats.page_count + 1):
            p_text = page_texts[idx - 1] if idx - 1 < len(page_texts) else ""
            png = png_paths[idx - 1] if idx - 1 < len(png_paths) else None
            ink_ratio, is_blank, clipped = _inspect_png_page(png) if png else (0.0, False, False)
            if png is None and len(p_text.strip()) == 0:
                is_blank = True
            if is_blank:
                blank_pages.append(idx)
                errors.append(f"Unexpected blank page {idx}")
            if clipped:
                clipped_pages.append(idx)
                warnings.append(f"Edge clipping or overflow near outer margin on page {idx}")
            if ats.page_count > 1 and idx == ats.page_count:
                if (png and ink_ratio < 0.015) or len(p_text.strip()) < 180:
                    underfilled_pages.append(idx)
                    warnings.append(f"Trailing page {idx} appears sparsely filled (consider trimming to {ats.page_count - 1} page(s))")

            page_metrics.append(
                VisualPageMetric(
                    page_number=idx,
                    ink_ratio=round(ink_ratio, 5),
                    is_blank=is_blank,
                    edge_clipping_detected=clipped,
                    text_char_count=len(p_text.strip()),
                    widow_lines=[w for w in widows if w.startswith(f"p{idx}:")],
                )
            )
    finally:
        persisted_paths = [str(p) for p in png_paths] if render_dir else []
        if temp_ctx is not None:
            temp_ctx.cleanup()

    passed = ats.readable and not blank_pages and not errors
    return VisualQAReport(
        readable=ats.readable,
        page_count=ats.page_count,
        rendered_png_paths=persisted_paths,
        pages=page_metrics,
        blank_pages=blank_pages,
        clipped_pages=clipped_pages,
        underfilled_pages=underfilled_pages,
        font_warnings=font_warnings[:10],
        missing_keywords=missing_keywords,
        warnings=warnings,
        errors=errors,
        visually_inspected=False,
        passed=passed,
    )
