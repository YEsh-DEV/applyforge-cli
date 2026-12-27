# ApplyForge Final Release Acceptance & Readiness Audit Report

**Branch:** `feat/phase1-foundation-policy`  
**Audited Implementation Commit:** `57fed6511831187c0da69028659aca9e2dc5df19` (`57fed65`)  
**Parent Baseline Commit:** `6b97a97`  
**Audit Date:** 2026-12-28

---

## 1. Commit & Repository Verification

- `git branch --show-current`: `feat/phase1-foundation-policy`
- `git rev-parse HEAD` (pre-report): `57fed6511831187c0da69028659aca9e2dc5df19`
- `git status -s` at `57fed65`: clean (`.env` is gitignored via `.gitignore` and excluded from Git).
- `git merge-base --is-ancestor 6b97a97 HEAD`: succeeded (`ANCESTRY_OK`), with 11 commits cleanly descended from `6b97a97` (`dbabe60` through `57fed65`).

---

## 2. Independent Test Reproduction (All 60 Files Accounted For)

### Static Checks
- `.venv/bin/ruff check core/ db/ providers/ cli.py mcp_server.py tests/test_i18n.py tests/test_security_reliability_audit.py tests/test_phase1_foundation.py tests/test_workflow_integration.py tests/test_job_intelligence.py tests/test_fact_bank_provenance.py tests/test_verifier_quality.py tests/test_research_and_forms.py tests/test_bot_coverage.py tests/test_bot_loop.py` -> **exit `0` (`All checks passed!`)**
- `.venv/bin/mypy core/ providers/ cli.py mcp_server.py db/database.py db/models.py` -> **exit `0` (`Success: no issues found in 48 source files`)**

### Pytest Groups (`60/60` `tests/test_*.py` files executed, none cancelled or skipped)
1. **Critical Phase 1–5 + Security Audit + Bot Coverage (`9` files):**
   `.venv/bin/pytest -q tests/test_security_reliability_audit.py tests/test_phase1_foundation.py tests/test_workflow_integration.py tests/test_job_intelligence.py tests/test_fact_bank_provenance.py tests/test_verifier_quality.py tests/test_research_and_forms.py tests/test_bot_coverage.py tests/test_bot_loop.py`
   -> **exit `0`: `158 passed, 1 warning in 2.38s`** (`PyPDF2` deprecation)
2. **A-Group Passing Suites (`8` files):**
   `tests/test_ai_engine.py`, `test_analytics_enhanced.py`, `test_analytics_ui.py`, `test_api.py`, `test_app_detail.py`, `test_appliers_ats.py`, `test_appliers_coverage.py`, `test_ats_scorer.py`
   -> **exit `0`: `319 passed in 2.99s`**
3. **Legacy Drifted A–B Files (`3` files):**
   `tests/test_appliers_workday_ashby.py`, `test_bot_base.py`, `test_bot_helpers.py`
   -> **exit `1`: `104 passed, 10 failed in 0.41s`**
4. **Browser/DB/Parser/Coverage (`4` files):**
   `tests/test_browser_manager.py`, `test_coverage_boost.py`, `test_database.py`, `test_document_parser.py`
   -> **exit `0`: `89 passed, 1 warning in 0.39s`**
5. **Experience/Filter/Frontend (`3` files):**
   `tests/test_experience_calculator.py`, `test_filter.py`, `test_frontend_rendering.py`
   -> **exit `0`: `84 passed in 1.11s`**
6. **Config API & Enhancements (`2` files):**
   `tests/test_config_api.py`, `test_enhancements.py`
   -> **exit `0`: `33 passed in 7.58s`**
7. **All G–Z Suites (`37` files via `tests/test_[g-z]*.py`, covering the remaining `31` G–Z files plus `6` G–Z critical files):**
   -> **exit `1`: `833 passed, 6 failed in 8.01s`**

*(Unique file check: `23` `test_[a-f]*.py` files across groups 1–6 (`2` bot + `1` fact_bank + `8` + `3` + `4` + `3` + `2` = `23`) plus `37` `test_[g-z]*.py` files = **`60` / `60` files**.)*

---

## 3. Parent Regression Comparison (`6b97a97` vs `57fed65`)

Reproduced in detached worktree at `6b97a97` (`16 failed, 248 passed in 1.43s`):
- Exact 1-to-1 match for all **16** remaining failures:
  - `tests/test_appliers_workday_ashby.py` (`4`): `TestWorkdayCoverageGaps::test_fill_my_experience_upload_exception`, `TestAshbyResumeUpload::{test_upload_resume,test_upload_resume_no_input,test_upload_resume_exception_handled}`
  - `tests/test_bot_base.py` (`4`): `TestBaseApplier` abstract `_do_apply` instantiation errors
  - `tests/test_bot_helpers.py` (`2`): `TestPipelineRegistration::{test_all_searchers_registered,test_all_appliers_registered}`
  - `tests/test_search_engines.py` (`1`): `TestLinkedInApplier::test_upload_resume`
  - `tests/test_i18n.py` (`1`): `TestSpanishTranslation::test_es_json_key_parity`
  - `tests/test_intelligence.py` (`1`), `test_kb_config.py` (`1`), `test_kb_database.py` (`1`), `test_kb_integration.py` (`1`)
- **Zero new regressions** introduced on `feat/phase1-foundation-policy`.
- `_restore_locale_after_test` in `tests/test_i18n.py` eliminates all **8** downstream locale-pollution failures (`test_login_api.py`, `test_quick_wins.py`, `test_rate_limiter.py`), reducing combined G–Z failures from `14` to `6`.

---

## 4. Independent Security & Architectural Code Review

### Verified Properties
- **Portal Policy & Execution Boundary (`core/policy.py`, `core/submission_controller.py`, `cli.py`, `bot/bot.py`):**
  - LinkedIn (`PREPARE_ONLY`), Naukri (`PREPARE_ONLY`), Indeed (`NO_AUTOMATED_APPLY`), unknown portals (`MANUAL_HANDOFF`), unverified company portals (`MANUAL_HANDOFF`), CAPTCHA/MFA/Google OAuth (`HUMAN_HANDOFF`), and WAF/403 (`STOP`) deterministically prevent autonomous submission.
  - `cli.py::apply_cmd` enforces `HUMAN_SUBMISSION_APPROVAL`, latest `ApprovalSnapshot`, latest `verification_report`, and explicit `click.confirm(..., default=False)` before invoking `execute_controlled_submission`.
  - `bot/bot.py::_apply_to_job` short-circuits via `evaluate_portal_policy(..., site_terms_verified=False)` and returns `manual_required=True` before instantiating legacy appliers (`routes/bot.py` invokes `run_bot`, which routes through `_apply_to_job`).
- **State Machine & Confirmation Evidence (`core/state_machine.py`):**
  - Strict `LEGAL_TRANSITIONS` graph rejects skipped/backwards transitions (`IllegalStateTransitionError`), blocks `CONFIRMED` without non-empty `confirmation_evidence`, and logs every transition in `application_events`.
- **Approval Integrity, Replay & Uncertainty (`core/approval.py`, `core/submission_controller.py`, `db/database.py`):**
  - SHA-256 binds `application_id`, `employer`, `job_title`, `job_url`, `resume_sha256`, `cover_letter_sha256`, `proposed_answers_sha256`, and `policy_version`.
  - Single-use replay guard marks `approval_snapshots` `'consumed'`, logs snapshot digest in `SUBMISSION_ATTEMPTED`, and blocks reuse even if `workflow_state` were manually mutated.
  - Exceptions or missing evidence inside `submit_fn()` transition cleanly to `UNKNOWN` (`submitted=False`).
- **SQLite Migration Safety (`db/database.py`):**
  - `init_schema()` wraps `_migrate(conn)` in explicit `BEGIN` / `COMMIT` / `ROLLBACK`, reverting partial DDL changes on failure and supporting idempotent re-initialization.
- **Prompt Injection & Form Safety (`core/security_guard.py`, `core/researcher.py`, `core/form_schema.py`):**
  - `wrap_untrusted_content` neutralizes `</untrusted_data>` delimiters and flags injection signals; `RedactingFilter` + `redact_sensitive_data` mask secrets and PII; `assert_no_forbidden_secrets` rejects tokens/credentials/government IDs.
  - `build_form_plan` strips `<script>` HTML from labels, sets injected/forbidden fields to `PROHIBITED`, keeps `work_authorization` / `visa_sponsorship` / `salary_expectation` as `SENSITIVE` (`requires_user_confirmation=True`), and leaves unknown questions `UNKNOWN`.

### Boundaries & Nuances Observed
1. `execute_controlled_submission` defaults `verification_report=None` — callers (`cli.py::apply_cmd`, `core/workflow.py::review_and_approve_application`) must pass or check the DB verification report; `cli.py::apply_cmd` also binds `{}` for `proposed_answers` unless answers were supplied earlier.
2. Direct Python callers of `bot/apply/*.py` `BaseApplier.apply()` or `mcp_server.py::job_track_application` are not individually gated: `BaseApplier.apply()` relies on callers (`cli.py`, `bot/bot.py`) for policy enforcement, and `job_track_application` can update the SQLite tracking `status` independently of `workflow_state`.

---

## 5. Runtime Smoke Tests & Environment Limitations

| Area | Result | Verified Details |
|---|---|---|
| **CLI & Diagnostics** | **Verified** | `.venv/bin/autoapply --help` and `.venv/bin/autoapply doctor` succeeded (`Playwright: INSTALLED`, SQLite `OK`, LaTeX `FALLBACK`). When `.env` is sourced (`set -a && source .env && set +a`), `doctor` detects `Env: nvidia SET`; note `cli.py` / `config/settings.py` do not auto-load `.env` without shell sourcing. |
| **MCP STDIO & Shared Workflow** | **Verified** | `.venv/bin/autoapply-mcp` completed JSON-RPC `initialize` + `tools/list` (`17` tools). Under isolated `HOME`, `mcp_server.job_analyze` persisted an `ANALYZED` application readable via `.venv/bin/autoapply history`. |
| **Browser Inspection (Non-Submitting)** | **Verified (host `/usr/bin/chromium`)** | Playwright default browser cache (`~/.cache/ms-playwright/...`) is not installed, **but** `/usr/bin/chromium` launched headless, extracted DOM inputs from a local HTML form, and classified fields via `build_form_plan` (`needs_context`, `sensitive`) without any live submission. |
| **PDF Compilation** | **Fallback Verified / `pdflatex` Unverified** | ReportLab fallback PDF + `.tex` emission succeeded (`tests/test_workflow_integration.py` / `doctor`). Actual `pdflatex` compilation remains **unverified** (`pdflatex` / `tectonic` / TinyTeX not installed). |
| **Live LLM Integration (NVIDIA)** | **Failed on Default Model** | `validate_api_key("nvidia", resolve_env_api_key("nvidia"))` with sourced `.env` reached NVIDIA NIM (`integrate.api.nvidia.com`), which rejected `DEFAULT_MODELS["nvidia"] = "meta/llama-3.3-70b-instruct"` with **HTTP 410 Gone** (`end of life on 2026-08-26T09:00:00Z`). Live LLM tailoring/verification requires overriding the model in config; live generation remains **unverified** end-to-end. |

---

## 6. Final Audit Summary

- **Verified:** All P0/P1 core modules, `158` critical security/workflow/bot tests, `ruff`/`mypy`, `0` new regressions vs `6b97a97` across all `60` test files, locale-isolation fix, CLI/MCP STDIO shared SQLite workflow, ReportLab fallback PDF generation, and headless `/usr/bin/chromium` local DOM form inspection.
- **Partially Verified:** Live NVIDIA API connectivity (`Env: nvidia` recognized when `.env` is sourced, endpoint reachable, default `meta/llama-3.3-70b-instruct` rejected with 410 EOL); Playwright requires explicit `/usr/bin/chromium` path unless `playwright install` is run.
- **Unverified / Remaining Failures:** Real `pdflatex` compilation, live end-to-end LLM tailoring response, live portal sessions (intentionally out of scope), and `16` pre-existing legacy UI/applier unit tests.

**Verdict:** READY WITH RESTRICTIONS
