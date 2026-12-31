# ApplyForge Personal Dogfooding & Live Validation Report

**Branch:** `feat/public-distribution-skills-browser`  
**Phase:** ApplyForge Personal Edition (Dogfooding & Real-ATS Validation — prior to any public release or Rust migration)  
**Boundaries Observed:** Zero live portal submissions, zero stealth plugins or proxy rotation, zero CAPTCHA/WAF bypass, zero exposure of private `profile/` data or `.env` keys, and isolated scratch `APPLYFORGE_DATA_DIR` / `browser_profile/`.

---

## 1. Strategic Pivot & Guided Personal CLI

Per the strategic direction change, public distribution (PyPI publishing, remote hosting, frontend) and experimental Rust rewrites are frozen. Priority shifted to proving the daily single-URL personal CLI experience end-to-end:

- **Guided Command:** `applyforge apply "<JOB_URL>"` (`cli.py::_run_guided_apply_cli` -> `core/workflow.py::run_guided_application_session`) orchestrating retrieval, analysis, scoring, live company research, deterministic FactBank-grounded resume & formal cover-letter generation, deterministic verification + PDF layout inspection, ATS form preparation, sensitive-question gating, and pilot logging.
- **Support Commands Implemented:**
  - `applyforge status` — Local profile/FactBank/AnswerMemory counts, workflow state breakdown, latest pilot runs.
  - `applyforge profile show` — Non-secret candidate summary (`personal`, `education`, verified vs total claims, technologies, answer memory counts).
  - `applyforge application review <ID>` — Complete dossier view (metadata, events, verification report, research claims, approval snapshot SHA-256, failure/recovery trace).
  - `applyforge dogfood-report [--format table|md|json]` — Redacted pilot ledger stored in SQLite `dogfooding_logs`.
- **Legacy Preservation:** Running `applyforge apply --job-id <ID>` or batch mode continues through the existing approval-gated `execute_controlled_submission` boundary unchanged.

---

## 2. Live Stage A & Stage B Verification Runs

All live tests executed strictly in `--mode dry-run` (`Not yet submitted`, zero Submit clicks) inside an isolated temporary data directory against public Software/Data Engineering Intern postings fetched from live ATS endpoints.

### Initial Stage A Batch (`dogfood_live`, before fixes)

| ID | Company / Role | URL | Portal | Fit | Initial Verify Result | Root Cause Uncovered |
|---|---|---|---|---|---|---|
| 1 | Cloudflare — Software Engineer Intern (2027) | `boards.greenhouse.io/cloudflare/jobs/8245197?gh_jid=8245197` | `greenhouse` | 95/100 | **FAIL** (1 error, 3 warnings) | Exchange semester end-year `2026` flagged against profile `2028` graduation year |
| 2 | Notion — Software Engineer Intern (Summer 2027) | `jobs.ashbyhq.com/notion/3fba1c39-c5cb-47d7-9ad2-1cec4d7e9d0c` | `ashby` | 95/100 | **FAIL** (1 error, 3 warnings) | Same `2026` vs `2028` exchange-year check; Ashby public JSON exposed `0` form fields |
| 3 | Palantir — Forward Deployed Software Engineer, Internship | `jobs.lever.co/palantir/1b6f1d82-d459-4dea-8bc2-8d2ffe6f881a` | `lever` | 95/100 | **FAIL** (1 error, 3 warnings) | Same `2026` vs `2028` check |
| 4 | Databricks — Data Science Intern (2027 Start) | `databricks.com/company/careers/open-positions/job?gh_jid=6866538002` | `web_ats` (missed embed) | 95/100 | **FAIL** (2 errors, 3 warnings) | Custom domain `?gh_jid=` missed Greenhouse API (`fields=0`) + `'REST APIs'` verified token mismatch (`'rest'`) |

### Re-Test After Root-Cause Fixes (`dogfood_live_v2` & Stage B Chromium)

| Run | Portal | Live Fetch & Form Fields Extracted | Fit | Verify + Visual Layout | Resulting State | Submission |
|---|---|---|---|---|---|---|
| Cloudflare SWE Intern (2027) | `greenhouse` | JD + **15** live research claims + **23** API questions (**26** DOM fields in Stage B Chromium) | 95/100 | **PASSED** (`1` page, `0` warnings) | `APPLICATION_READY` | `0` (dry-run) |
| Notion SWE Intern (Summer 2027) | `ashby` | JD + **15** live research claims + **68** React DOM fields extracted cleanly via auto `/application` route (Stage B) | 95/100 | **PASSED** (`1` page, `0` visual resume errors; rendered PNGs visually inspected) | `APPLICATION_READY` | `0` (dry-run) |
| Palantir FDSE Internship | `lever` | JD + `lists[]` + **6** API questions (**58** DOM fields in Stage B via auto `/apply` route) | 95/100 | **PASSED** (`1` page, `0` warnings) | `APPLICATION_READY` | `0` (dry-run) |
| Databricks DS Intern (2027 Start) | `greenhouse` | Auto-resolved `databricks.com?gh_jid=6866538002` -> Greenhouse API JD + **21** real screening questions (`confirmation_needed=15`) | 95/100 | **PASSED** (`1` page, `0` warnings) | `APPLICATION_READY` | `0` (dry-run) |

---

## 3. Genuine Bugs Discovered & Fixed Through Dogfooding

1. **Cover Letter Letterhead Date Flagged as Unverified Metric (`'31,'`):** Generating a cover letter on Dec 31 triggered `"Unverified metric '31,'"` in `core/verifier.py::_extract_metrics`, and manually embedding letterhead lines conflicted with `build_cover_letter_context`. **Fix:** Strip `Month DD, YYYY` dates in `_clean_text_for_metrics` (`core/verifier.py`) and emit clean greeting/body/sign-off from `build_grounded_resume_and_cover_letter` (`core/workflow.py`).
2. **Compound Tech Token Normalization (`'REST APIs'` vs `'rest'`):** `FactBank` listed `'REST APIs'`, normalizing only `'rest apis'`, causing `verifier._check_technologies` to reject `'rest'` when `'REST'` appeared in Markdown skills/bullets. **Fix:** Expand `fact.technologies` via `_extract_technologies(tech, strict_prose=False)` in `core/verifier.py`.
3. **Primary Degree Dropped & Exchange Dates Treated as Graduation Year:** `build_grounded_resume_and_cover_letter` skipped `profile.education` whenever `edu_facts` contained a semester exchange item, and `_check_education_consistency` flagged exchange end-dates (`2026`) against `profile.education.graduation_year` (`2028`). **Fix:** Always render `profile.education` first in `## Education`, dedupe repeated `Company — Company` headings, and ignore secondary exchange/visiting lines in graduation-year checks (`core/verifier.py`).
4. **Custom-Domain Greenhouse `?gh_jid=` & Lever `lists[]` Omissions:** `bot/search/web_ats.py` ignored `?gh_jid=` on first-party career domains (`databricks.com`) and omitted Lever `lists[]` requirements blocks. **Fix:** Added host/query resolution for custom `?gh_jid=` URLs and Lever multi-section extraction in `fetch_job_from_url` & `fetch_public_ats_questions`.
5. **Ashby SPA Empty DOM & Lever Job-View URLs During Browser Form Inspection:** Initial Stage B extracted `0` fields on Ashby because React had not mounted controls at `domcontentloaded`, and Lever/Ashby posting URLs lacked `/apply` and `/application` paths. **Fix:** Added `_form_target_url` routing, 5s control wait, and `aria-labelledby`/group label fallbacks in `bot/browser.py::inspect_url_form_fields`.

---

## 4. Eleven-Metric Pilot Quality Scorecard

| Metric | Observed Performance | Current Limitation / Next Action |
|---|---|---|
| **1. Job retrieval** | High on Greenhouse, Lever, Ashby, and custom `?gh_jid=` domains (`4/4` real URLs parsed cleanly). | Workday/custom portals behind auth or heavy JS without `?gh_jid=` require user browser open + `--jd-file`. |
| **2. Fit assessment** | Deterministic `95/100` match scoring ran accurately across software/data internships using FactBank tech coverage. | Needs tighter specialization penalties (e.g., differentiating PhD-only or Paris/Munich regional restrictions in location weighting). |
| **3. Research quality** | Extracted `15` live source-attributed claims each from `cloudflare.com` and `notion.so` (`--domain` + `--fetch-live`). | ATS-hosted URLs (`boards.greenhouse.io`) require explicit `--domain` or employer URL lookup when company domain isn't obvious. |
| **4. Resume quality** | `100%` verified `CLAIM_*` traceability (`0` invented metrics/skills/roles); crisp single-page ReportLab PDF. | `FactBank` contains 2 bullets `>280` chars (`ats_pdf` warning when selected) and section bullets sort by JD relevance rather than strict reverse-chronology. |
| **5. Document format** | Inspected rendered Notion resume & cover-letter PNGs (`ink_ratio=0.1268` resume, `0.0410` CL, zero overlaps/clipping). | ReportLab fallback renders square bullet dots and basic spacing; installing `pdflatex` (`texlive`) will unlock full LaTeX typography. |
| **6. Cover letter** | Formal business structure verified cleanly without verbatim resume-bullet dumps or placeholder names. | Company-specific `official_note` hook in paragraph 1 can select a higher-signal product sentence rather than first boilerplate nav claim. |
| **7. Form answers** | Non-sensitive URLs/identity mapped accurately (`email`, `LinkedIn`, `GitHub`); sensitive prompts never guessed. | Form preview/prefill is currently inspected cleanly cleanly without saving user interactive answers directly back into `answer-memory.yaml` from `apply`. |
| **8. Sensitive answers** | `17/23` (Cloudflare), `15/21` (Databricks), and `64/68` (Ashby Notion checkboxes/EEO/sponsorship) cleanly gated (`requires_user_confirmation=True`). | Expected UX improvement: allow an interactive Q&A prompt loop to resolve unknown/sensitive items into `approval_snapshots` & `answer-memory.yaml`. |
| **9. Browser reliability** | Stage B Chromium headless extracted `26` (Greenhouse), `68` (Ashby), `58` (Lever) controls cleanly using isolated profile. | Interactive browser form fill (pre-submit Stage B fill-without-click) for Ashby/Greenhouse React widgets still needs targeted end-to-end field-fill handlers. |
| **10. Submission integrity** | Zero unintended submits across all live Stage A & Stage B tests; `approval_snapshot` withheld in `dry-run`; failures logged cleanly in `dogfooding_logs`. | Stage C (one-by-one interactive supervised live submit) intentionally withheld pending user selection of an actual target application. |
| **11. Time saved** | Single CLI command produced verified PDFs, source research, fit evaluation, and mapped question list in ~3–5 seconds per job. | Interactive confirmation of uncovered screening questions remains manual by design. |

---

## 5. Remaining Limitations & Recommended Next Daily-Use Steps

1. **Install TeX locally (`texlive-latex-recommended` or TinyTeX)** so personal resumes compile via native `pdflatex` rather than ReportLab fallback.
2. **Tighten 2 long bullets (>280 chars) in local `profile/facts/*.yaml`** and tune reverse-chronological date ordering in `build_grounded_resume_and_cover_letter`.
3. **Begin daily Stage A -> Stage B pilot tracking (target 10–20 real internship postings)** using `applyforge apply "<JOB_URL>" --domain <company.com> --fetch-live --mode dry-run` and reviewing runs with `applyforge application review <ID>` and `applyforge dogfood-report`.
