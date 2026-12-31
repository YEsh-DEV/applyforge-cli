# ApplyForge Document Quality Standard & Visual QA

**Applies to:** Compiled resume and cover-letter PDFs generated via `core/latex_compiler.py` (`pdflatex` or ReportLab fallback) and checked by `core/verifier.py`, `core/ats_validation.py`, and `skills/applyforge/scripts/inspect_pdf.py`.

---

## 1. Separation of Content vs. Layout

1. **Content layer:** Agent produces strictly typed Markdown / cover-letter text traced to `profile/profile.yaml` and `profile/facts/*.yaml` (`CLAIM_*`).
2. **Layout layer:** ApplyForge renders content through versioned Jinja2/LaTeX templates (`templates/latex/{classic,modern,academic,minimal}.tex.j2` and `cover_letter_*.tex.j2`) enforcing:
   - Single-column structure (zero multi-column sidebars or layout tables)
   - Shared typography and contact headers between companion resume and cover letter
   - `\clubpenalty=10000`, `\widowpenalty=10000`, and `\displaywidowpenalty=10000` to prevent orphaned lines and headings.

---

## 2. Automated Deterministic Checks (`inspect_pdf_visual_layout` & `verify_application_package`)

Every candidate PDF undergoes offline inspection (`inspect_pdf_visual_layout` in `core/ats_validation.py` / `skills/applyforge/scripts/inspect_pdf.py`):

| Check | Detection Signal | Severity |
|---|---|---|
| Plain-text ATS extraction | `PyPDF2` extraction fails, encrypted PDF, `0` pages, image-only scan, `>5%` garbled/PUA/CID glyphs | Error (`readable=False`) |
| Unresolved placeholders & casual tone | `[Company]`, `[Role]`, `[X]`, `TBD`, `TODO`, casual cover-letter greetings | Error |
| Unexpected blank pages | Page PNG ink ratio `< 0.002` (via `pdftoppm` + `Pillow`) or empty page text | Error (`blank_pages`) |
| Edge clipping / overflow | Dark ink pixels inside outer `5px` page border on rendered PNG | Warning (`clipped_pages`) |
| Underfilled trailing page | `page_count > 1` with final page text `< 180` chars or ink ratio `< 0.015` | Warning (`underfilled_pages`) |
| Trailing single-word widow lines | Extracted lines with 1 lowercase/short trailing word (`2–14` chars) | Warning (`widow_lines`) |
| Missing/lost markdown tokens | Source Markdown tokens absent from extracted PDF text (`check_keyword_survival`) | Warning (`missing_keywords`) |
| Viewer font substitution risk | PDF page `/Resources/Font` entries missing embedded `/FontFile*` streams | Warning (`font_warnings`) |
| Page budget | Resume `> 2` pages or cover letter `> 1` page | Warning |

---

## 3. Mandatory Page-by-Page Visual Inspection Gate

Code metrics alone **never** certify layout aesthetics: `inspect_pdf_visual_layout` sets `visually_inspected=False` intentionally.

Before marking a tailored PDF visually verified:
1. Render all pages to PNG (`python skills/applyforge/scripts/inspect_pdf.py --pdf <file.pdf> --source-md <file.md> --render-dir <dir>`).
2. Inspect each rendered PNG image visually for:
   - Orphaned headings or job headers at page bottom
   - Cut-off text or cramped margins
   - Excessive blank whitespace or a sparse trailing page
   - Broken bullet indentation, smashed inline text (`DockerGitHub`), or uneven spacing
   - Inconsistent date alignment or mismatched resume/cover-letter styling
3. Only after viewing every rendered page and resolving any defects may the package proceed to human review (`job_review`).
