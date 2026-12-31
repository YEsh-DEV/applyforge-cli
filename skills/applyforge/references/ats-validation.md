# ATS Validation, Document QA & Visual Inspection

## 1. Entry Points

- **Verification gate (MCP / CLI):** `job_verify(...)` / `applyforge verify --job-id <id> --resume-md <path>` (runs `core/verifier.py:verify_application_package`).
- **Visual & Layout QA script:**
  `python skills/applyforge/scripts/inspect_pdf.py --pdf <path.pdf> [--source-md <resume.md>] [--render-dir <out_dir>] [--max-pages 2]`
  *(calls `core/ats_validation.py:inspect_pdf_visual_layout` and renders page PNGs via `pdftoppm`).*

---

## 2. Code-Enforced Text, Structure & PDF Checks

1. **Provenance & Factual Integrity (`core/verifier.py`):**
   - `claim`: Every bullet cites approved `CLAIM_*` IDs.
   - `metric`: Every numeric figure/unit matches supporting FactBank claims or `ProfileDocument.education.gpa`.
   - `technology`: Normalized tech terms match FactBank evidence.
   - `education` & `consistency`: Degree level, graduation year, email, dates, and answers align cleanly.
2. **Resume & Cover Letter Validators (`core/ats_validation.py`):**
   - `validate_resume_format`: Rejects unresolved placeholders (`[Company]`, `[Role]`, `[X]`, `[N]`, `TBD`, `TODO`, `PLACEHOLDER`); verifies header `# Name` and standard sections; warns on bullets `> 280` chars or `page_count > 2`.
   - `validate_cover_letter_format`: Rejects placeholders and casual greetings (`Hey`, `Hi there`, `Yo`); warns if substantial letter lacks formal salutation/closing, multi-paragraph layout, or exceeds 500 words.
   - `validate_typography_and_dates`: Flags Unicode ligatures (`ﬀ–ﬆ`), emojis/icons/box-drawing symbols, zero-width characters, and mixed date formats across sections (`YYYY-MM` vs `MM/YYYY` vs `Mon YYYY`).
   - `lint_human_voice`: Advisory (`warning`) check for stock AI clichés (`spearhead`, `tapestry`, `delve`, `proven track record`, `Please find my resume attached`), passive openers (`Assisted`, `Responsible for`), resume bullet pronouns, repeating opening verbs (`>= 3`), and trailing `, -ing` riders. Never forces synthetic metrics.
3. **PDF Structure & Visual Rendering (`inspect_pdf_visual_layout`):**
   - Plain-text extraction (`PyPDF2`), encryption/0-page/image-only detection, garbled/CID glyph detection.
   - Embedded font descriptor check (`/FontFile`, `/FontFile2`, `/FontFile3` substitution warning).
   - Coordinate/line checks for trailing single-word widow lines, underfilled trailing page (`page_count > 1` with sparse text/ink), and markdown-to-PDF keyword survival (`check_keyword_survival`).
   - Page PNG rendering (`pdftoppm -png -r 100`) with `Pillow` pixel checks for **unexpected blank pages** (`ink_ratio < 0.002`) and **outer-margin clipping / overflow**.

---

## 3. Mandatory Visual Inspection Gate

Automated checks (`inspect_pdf_visual_layout`) set `visually_inspected=False` intentionally.

**Rule:** Never claim a generated resume or cover letter PDF is **visually verified** unless you have:
1. Rendered every page to PNG (`skills/applyforge/scripts/inspect_pdf.py --pdf ... --render-dir ...`), AND
2. Opened and inspected the rendered PNG images page-by-page checking for:
   - Orphaned headings at page bottoms
   - Cut-off text or tight margins
   - Excessive blank space or trailing almost-empty pages
   - Broken bullets or misaligned date columns
   - Mismatched styling between resume and cover letter

See [docs/DOCUMENT_QUALITY_STANDARD.md](../../../docs/DOCUMENT_QUALITY_STANDARD.md) for the complete specification.
