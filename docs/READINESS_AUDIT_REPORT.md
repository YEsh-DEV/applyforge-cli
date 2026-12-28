# ApplyForge Final Release Acceptance & Hardening Readiness Report

**Branch:** `feat/phase1-foundation-policy`  
**Audited Code Commit:** `2c16b79`  
**Parent Baseline Commit:** `6b97a97`  
**Audit Date:** 2026-12-28

---

## 1. Commit & Repository Verification

- `git branch --show-current`: `feat/phase1-foundation-policy`
- Descends cleanly from `origin/master` (`6b97a97`), with local `.env` ignored by `.gitignore` and zero leaked API keys in Git history (test fixture in `tests/test_phase1_foundation.py` scrubbed to synthetic `AQ.Dummy...` before push).

---

## 2. Security Boundary Hardening Completed

1. **Fail-Closed Submission Verification (`core/submission_controller.py`, `db/database.py`, `core/workflow.py`):**
   - Added `verification_reports.resume_sha256` migration + persistence in `verify_application`.
   - Removed silent bypass when `verification_report=None`: `execute_controlled_submission` independently queries `db.get_latest_verification_report(application_id)` and fails closed if missing, `passed=False`, `deterministic_passed=False`, mismatched `application_id`, mismatched `resume_sha256`, or stale (`DOCUMENTS_GENERATED` event recorded after `DOCUMENTS_VERIFIED`).
2. **Approval Snapshot Integrity for `--answers-json` (`cli.py`, `db/database.py`, `core/workflow.py`):**
   - Added `approval_snapshots.proposed_answers_json` migration + persistence (secret-checked via `assert_no_forbidden_secrets`).
   - Added `--answers-json` to both `cli.py::review` and `cli.py::apply` so submitted answers are verified verbatim against `snapshot.proposed_answers_sha256`; omitted or modified answers fail deterministically before submission.
3. **Low-Level `BaseApplier.apply()` Capability Guard (`bot/apply/base.py`, `core/submission_controller.py`):**
   - Added `ContextVar`-scoped `authorized_submission_context(job_url)` minted exclusively inside `execute_controlled_submission` around `submit_fn()`.
   - Direct Python calls to any `BaseApplier.apply()` outside an authorized matching `job_url` capability return `ApplyResult(success=False, manual_required=True, ...)`.
   - Updated legacy mock-driver test suites (`tests/test_appliers_ats.py`, `tests/test_appliers_coverage.py`, `tests/test_appliers_workday_ashby.py`, `tests/test_search_engines.py`) to wrap driver `.apply(...)` calls inside `authorized_submission_context(job.raw.apply_url)` while keeping legacy assertions intact.
4. **MCP Tracking Integrity (`mcp_server.py::job_track_application`):**
   - Rejects workflow lifecycle states (`CONFIRMED`, `SUBMISSION_ATTEMPTED`, `HUMAN_SUBMISSION_APPROVAL`, `DOCUMENTS_VERIFIED`, `NEW`, etc.) via `ValueError` so tracking updates cannot bypass `core.state_machine` or set `CONFIRMED` without confirmation evidence, while preserving manual history statuses (`applied`, `interview`, `rejected`, `closed`, etc.).
5. **NVIDIA Provider Availability (`core/ai_engine.py`, `config/settings.py`):**
   - Added `NVIDIA_MODEL` env support (`resolve_env_model`) with precedence `primary LLMConfig.model > NVIDIA_MODEL > provider_models > default`.
   - Updated `DEFAULT_MODELS["nvidia"]` from retired `meta/llama-3.3-70b-instruct` to active `"qwen/qwen4-35b-a3b"` plus `NVIDIA_FALLBACK_MODELS` (`qwen/qwen4-35b-a3b`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`).
   - Added HTTP `410` fast non-retry failover alongside `400/401/403/404`, preserved `429`/transient retry + provider fallback, and applied `redact_sensitive_data` across API errors and retry logs.

---

## 3. Full Verification Results (All 62 `tests/test_*.py` Files)

### Static Checks
- `.venv/bin/ruff check config/settings.py core/ bot/apply/base.py db/ providers/ cli.py mcp_server.py tests/test_security_reliability_audit.py tests/test_nvidia_and_mcp_hardening.py tests/test_e2e_browser_form_smoke.py tests/test_phase1_foundation.py tests/test_workflow_integration.py tests/test_appliers_ats.py tests/test_appliers_coverage.py` -> **exit `0` (`All checks passed!`)**
- `.venv/bin/mypy config/settings.py core/ bot/apply/base.py db/database.py db/models.py providers/ cli.py mcp_server.py` -> **exit `0` (`Success: no issues found in 50 source files`)**

### Pytest Suites (`62/62` Files Executed)
1. **Critical Security, Hardening, E2E & Bot Coverage (`11` files):**
   `tests/test_security_reliability_audit.py`, `test_nvidia_and_mcp_hardening.py`, `test_e2e_browser_form_smoke.py`, `test_phase1_foundation.py`, `test_workflow_integration.py`, `test_job_intelligence.py`, `test_fact_bank_provenance.py`, `test_verifier_quality.py`, `test_research_and_forms.py`, `test_bot_coverage.py`, `test_bot_loop.py`
   -> **exit `0`: `183 passed, 1 warning in 3.50s`** (`PyPDF2` deprecation)
2. **A-Group Passing Suites (`8` files):**
   `tests/test_ai_engine.py`, `test_analytics_enhanced.py`, `test_analytics_ui.py`, `test_api.py`, `test_app_detail.py`, `test_appliers_ats.py`, `test_appliers_coverage.py`, `test_ats_scorer.py`
   -> **exit `0`: `319 passed in 2.57s`**
3. **Browser/DB/Parser/Coverage (`4` files):** `89 passed, 1 warning in 0.42s`
4. **Experience/Filter/Frontend (`3` files):** `84 passed in 0.93s`
5. **Config API & Enhancements (`2` files):** `33 passed in 9.32s`
6. **Legacy Drifted A–B Files (`3` files):** `104 passed, 10 failed in 0.49s` (pre-existing on `6b97a97`)
7. **All G–Z Suites (`39` files via `tests/test_[g-z]*.py`):** `856 passed, 6 failed in 8.17s` (the `6` failures are pre-existing on `6b97a97`; `0` new regressions, `0` locale leaks)

---

## 4. Runtime & Live Integration Verification

- **Live NVIDIA NIM Completion:** Verified actual completion (`invoke_llm_with_meta` with sourced `.env` returning `'APPLYFORGE_NVIDIA_OK'` from `nvidia` / `qwen/qwen4-35b-a3b`) without printing or committing keys.
- **Headless Chromium E2E & Flask UI (`tests/test_e2e_browser_form_smoke.py` + `tests/test_frontend_rendering.py`):** **34 passed in 2.35s** — real headless `/usr/bin/chromium` extracted DOM inputs from a local `127.0.0.1` career HTML page into `build_form_plan` + `ManualHandoffProvider` (`0` console/page errors, `0` form submissions), and Flask UI/API routes returned HTTP 200.
- **Hermes Delegation Note:** `hermes` CLI (`H3-hermes-e2e-qa`) failed at startup with HTTP 403 due to Hermes's separate external `~/.hermes/` provider key; task cleanly reassigned and completed via `test_e2e_browser_form_smoke.py` after cleaning the empty worktree.
- **CLI & MCP STDIO:** `.venv/bin/autoapply --help`, `.venv/bin/autoapply doctor`, `.venv/bin/autoapply-mcp` `initialize` + `tools/list` (`17` tools), and shared SQLite `ANALYZED` tracking verified cleanly.

---

## 5. Remaining Limitations

1. **`pdflatex` binary missing on host:** System lacks TeX Live / TinyTeX (`find_pdflatex()` -> `None`); PDFs compile cleanly via ReportLab fallback alongside valid `.tex` output.
2. **Playwright default binary cache missing:** `~/.cache/ms-playwright/...` is absent; local headless tests use host `/usr/bin/chromium` unless `playwright install` is run.
3. **`16` pre-existing legacy unit test failures:** Remain untouched relative to parent `6b97a97` (`bot/apply/` method drift, `test_bot_base.py` abstract `_do_apply`, `test_bot_helpers.py` counts, `es.json` missing 20 keys, legacy `kb` tests).
4. **Live portal submissions:** Intentionally unexecuted; autonomous unsupervised portal submission remains disabled by design.

**Verdict:** READY WITH RESTRICTIONS
