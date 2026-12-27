# ApplyForge P0–P2 Readiness & Engineering Verification Report

**Branch:** `feat/phase1-foundation-policy`  
**Parent Pre-Phase-1 Baseline:** `6b97a97`  
**Date:** 2026-12-27

---

## Overall Verdict: **READY FOR SUPERVISED CLI / MCP USE (WITH KNOWN P2 ENVIRONMENT GAPS)**

All **P0** and **P1** requirements are implemented, hardened, and passing (`158 passed, 0 failed` across Phases 1–5, `test_security_reliability_audit.py`, `test_bot_coverage.py`, and `test_bot_loop.py`, plus `ruff` & `mypy` clean on `48` source files).  
Two **P2** external environment dependencies remain unavailable on this host (`pdflatex` binary and configured LLM API keys), and `16` pre-existing upstream unit-test assertions (`bot/apply/`, `kb`, `es.json`) remain drifted relative to `6b97a97`.

---

## 1. P0–P2 Checklist Status

| Priority | Area | Verdict | Evidence / Verification |
|---|---|---|---|
| **P0** | **24 regression failures vs parent `6b97a97`** | **Verified (0 new regressions)** | Ran those legacy failing suites directly against detached parent `6b97a97`: **16 failed, 248 passed** — the exact 16 legacy assertions were already failing upstream before Phase 1; the remaining 8 failures were cross-test locale pollution from `test_i18n.py`. |
| **P0** | **Locale pollution (`test_i18n.py`)** | **Fixed & Verified** | Added autouse `_restore_locale_after_test` (`try/finally: set_locale(previous)`) in `tests/test_i18n.py`. `tests/test_[g-z]*.py` dropped from `14` failures to **6** pre-existing failures (`833 passed, 6 failed`), eliminating all 8 `test_login_api`, `test_quick_wins`, and `test_rate_limiter` leaks. |
| **P0** | **Submission boundary (every entry point)** | **Fixed & Verified** | Routed `cli.py::apply_cmd` through `execute_controlled_submission(...)` with mandatory `ApprovalSnapshot`, verification-report check, `HUMAN_SUBMISSION_APPROVAL` check, and explicit `click.confirm(..., default=False)`. Verified `execute_controlled_submission`, `bot/bot.py::_apply_to_job`, `cli.py::apply_cmd`, and `mcp_server.py::job_review` all enforce policy & verification gates. |
| **P1** | **SQLite migration safety** | **Hardened & Verified** | Wrapped `Database._migrate(conn)` in explicit `BEGIN` / `COMMIT` / `ROLLBACK` inside `db/database.py`. Tested v0-to-current upgrade preserving existing rows, 3x repeat `Database()` idempotency, and mid-migration rollback reverting partial `ALTER TABLE` changes. |
| **P1** | **Approval snapshots & replay protection** | **Hardened & Verified** | Added `policy` parameter passthrough and single-use replay guards (`is_snapshot_consumed_or_revoked`, `mark_approval_snapshot_consumed`, plus `SUBMISSION_ATTEMPTED` digest tracking) in `db/database.py` & `core/submission_controller.py`. Tested tampered PDF bytes, changed answers, changed `policy_version`, cross-application ID mismatch, post-confirm replay, and replay after manual DB state reset. |
| **P1** | **Submission uncertainty (`UNKNOWN`)** | **Verified** | Tested `TimeoutError`, `RuntimeError`, and missing confirmation evidence inside `execute_controlled_submission`; transitions cleanly through `SUBMISSION_ATTEMPTED -> UNKNOWN` (`submitted=False`, never `CONFIRMED`). |
| **P1** | **Form safety** | **Verified** | Tested XSS/prompt-injection labels (`manual_handoff_required=True`, `<script>` stripped, `PROHIBITED`), forbidden IDs (`aadhaar_number` `PROHIBITED`), sensitive fields (`work_authorization`, `salary_expectation` always `SENSITIVE` + `requires_user_confirmation=True`), and unknown fields (`UNKNOWN`, never invented). |
| **P2** | **Actual `pdflatex` compilation** | **Blocked (env missing)** | `which pdflatex`, `xelatex`, `lualatex`, `tectonic`, `~/.TinyTeX`, and `/usr/local/texlive` are all absent on this Linux host (`find_pdflatex()` returns `None`). Verified `.tex` emission + ReportLab PDF fallback only. |
| **P2** | **Live integrations (non-submitting)** | **Partial (Browser OK, LLM No Keys)** | Live Playwright headless Chromium (`/usr/bin/chromium`) launched cleanly, rendered a local HTML form, extracted DOM inputs, and classified them via `build_form_plan` (`needs_context`, `sensitive`) without external submission. Live LLM fallback was not exercised because `NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY`, and OS keyring entries are all unset (`check_ai_available(LLMConfig()) == False`). *(Default Playwright cache `~/.cache/ms-playwright/...` was absent, requiring explicit `/usr/bin/chromium`.)* |

---

## 2. Classification of the 24 Legacy Test Failures vs Parent `6b97a97`

| Source | Count | Present on `6b97a97`? | Category & Explanation |
|---|---:|---|---|
| `tests/test_appliers_workday_ashby.py` | 4 | **Yes** | Legacy `WorkdayApplier` tries 3 file selectors vs mock `assert_called_once()`; `AshbyApplier` lacks legacy `_upload_resume`. |
| `tests/test_bot_base.py` | 4 | **Yes** | Local `TestApplier(BaseApplier)` omits abstract `_do_apply`. |
| `tests/test_bot_helpers.py` | 2 | **Yes** | Hardcodes old counts (`len(SEARCHERS) == 2`, `6` appliers) before `internshala`/`naukri`/`web_ats`. |
| `tests/test_search_engines.py` | 1 | **Yes** | `TestLinkedInApplier.test_upload_resume` calls removed `_upload_resume`. |
| `tests/test_i18n.py` | 1 | **Yes** | `es.json` missing `20` keys present in `en.json`. |
| `tests/test_intelligence.py`, `test_kb_config.py`, `test_kb_database.py`, `test_kb_integration.py` | 4 | **Yes** | Pre-existing upstream KB/assembler default & dedup drift. |
| `test_login_api.py` (4), `test_quick_wins.py` (3), `test_rate_limiter.py` (1) | 8 | **Fixed (`0` remaining)** | Cross-test `'es'` locale leak from `tests/test_i18n.py` eliminated by `_restore_locale_after_test`. |

**New regressions introduced by Phases 1–5:** **0**.

---

## 3. Verification Executed After Final Edits

- **Static checks:**
  - `.venv/bin/ruff check core/ db/ providers/ cli.py mcp_server.py tests/test_i18n.py tests/test_security_reliability_audit.py tests/test_phase1_foundation.py tests/test_workflow_integration.py tests/test_job_intelligence.py tests/test_fact_bank_provenance.py tests/test_verifier_quality.py tests/test_research_and_forms.py tests/test_bot_coverage.py tests/test_bot_loop.py` -> **All checks passed**
  - `.venv/bin/mypy core/ providers/ cli.py mcp_server.py db/database.py db/models.py` -> **Success: no issues found in 48 source files**
- **Grouped pytest runs across all 60 `tests/test_*.py` files:**
  - `test_security_reliability_audit.py` + `test_phase1_foundation.py` + `test_workflow_integration.py` + `test_job_intelligence.py` + `test_fact_bank_provenance.py` + `test_verifier_quality.py` + `test_research_and_forms.py` + `test_bot_coverage.py` + `test_bot_loop.py`: **158 passed, 1 warning in 1.75s** (`PyPDF2` deprecation)
  - `test_ai_engine.py`, `test_analytics_enhanced.py`, `test_analytics_ui.py`, `test_api.py`, `test_app_detail.py`, `test_appliers_ats.py`, `test_appliers_coverage.py`, `test_ats_scorer.py`: **319 passed in 2.33s**
  - `test_browser_manager.py`, `test_coverage_boost.py`, `test_database.py`, `test_document_parser.py`: **89 passed, 1 warning in 0.36s**
  - `test_experience_calculator.py`, `test_filter.py`, `test_frontend_rendering.py`: **84 passed in 0.86s**
  - `test_config_api.py`, `test_enhancements.py`: **33 passed in 8.27s** (run cleanly after all non-test edits)
  - `test_appliers_workday_ashby.py`, `test_bot_base.py`, `test_bot_helpers.py`: **104 passed, 10 failed in 0.38s** (all 10 pre-existing on `6b97a97`)
  - `tests/test_[g-z]*.py` (`37` files including `test_i18n.py` and `test_security_reliability_audit.py`): **833 passed, 6 failed in 7.64s** (all 6 pre-existing on `6b97a97`)

---

## 4. Production Readiness Decision

- **Ready today for:** CLI & MCP human-in-the-loop job preparation (`analyze`, `score`, `research`, `prepare`, `verify`, `form`, `review`, `history`), FactBank provenance enforcement, offline verification, approval-gated submission safety, and `.tex` + ReportLab PDF generation.
- **Not yet verified in live runtime on this machine:** Real `pdflatex` compilation (install TinyTeX / TeX Live if strict LaTeX-compiled PDFs are required over ReportLab) and live Gemini/NVIDIA fallback calls (provide keys via env/keyring). Note also that Playwright's bundled Chromium (`playwright install`) is missing unless configured to point at `/usr/bin/chromium`.
