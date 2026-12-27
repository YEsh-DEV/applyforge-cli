# ApplyForge Accelerated Integration Report (Phases 2–5)

**Branch:** `feat/phase1-foundation-policy`  
**Base Commit (Phase 1 end):** `f98c7e2`  
**Sprint Range:** `89ac547` -> working integration commit  
**Mode:** AGY Lead Architect + 4 Parallel Workers (OpenCode via `tmux` + isolated Subagent worktrees)

---

## 1. Phase-by-Phase Implementation Status

| Phase | Scope | Status | Core Modules |
|---|---|---|---|
| **Phase 1 + Gap Closure** | Policy, immutable SHA-256 approvals, strict state machine, security guard, centralized `execute_controlled_submission`, `bot/bot.py` boundary | **Implemented & Verified** | `core/policy.py`, `core/approval.py`, `core/state_machine.py`, `core/security_guard.py`, `core/schemas.py`, `core/submission_controller.py`, `bot/bot.py` |
| **Phase 2: Job Intelligence** | Two-stage Fit Gate (hard eligibility + `0.30K+0.25P+0.20E+0.15R+0.10L` score), unknown vs confirmed failure, exact/fuzzy dedup, non-fatal scam classifier | **Implemented & Verified** | `core/fit_gate.py`, `core/dedup.py`, `core/scam_detector.py` |
| **Phase 3: Fact Bank & Resume Engine** | Evidence-backed `FACT_ID` indexing, approved-only claim filter, bullet provenance mapping, tech/metric guards, reproducible metadata & `.bundle.json` sidecar | **Implemented & Verified** | `core/fact_bank.py`, `core/claim_provenance.py`, `core/package_builder.py` |
| **Phase 4: Independent Verifier & Document Quality** | Offline deterministic verifier (claims, metrics, techs, graduation/education, cover letter, answer memory), PDF ATS extraction/validation, optional LLM verifier hook | **Implemented & Verified** | `core/verifier.py`, `core/ats_validation.py` |
| **Phase 5: Company Research & Application Forms** | Source-tiered company research (`official`, `independent`, `employee_opinion`, `unverified`), draft-only referrals, canonical form schema, semantic classifier, answer memory, manual handoff provider | **Implemented & Verified** | `core/researcher.py`, `core/form_schema.py`, `core/answer_memory.py`, `providers/__init__.py`, `providers/manual_handoff.py` |
| **CLI, MCP & DB Integration** | Shared `core/workflow.py`, SQLite migrations (`verification_reports`, `company_research`, metadata columns on `applications`), CLI & 17 MCP tools | **Implemented & Verified** | `core/workflow.py`, `db/database.py`, `db/models.py`, `cli.py`, `mcp_server.py` |

*(Phases 6–7 expansion was intentionally deferred per sprint authorization.)*

---

## 2. Workers Used & Assignments

1. **Worker 1 — Job Intelligence (`opencode` via `tmux` `W1-job-intel`, `.worktrees/opencode-W1-job-intel`)**
   - Assigned: `core/fit_gate.py`, `core/dedup.py`, `core/scam_detector.py`, `tests/test_job_intelligence.py`.
   - Note: OpenCode completed the three core modules (`fit_gate.py`, `dedup.py`, `scam_detector.py`) and exited cleanly before test creation; AGY integrated the modules, aligned distinct-JD handling in `core/contracts.py` (`JobIdentity.description`) and `core/dedup.py`, authored `tests/test_job_intelligence.py`, verified with `ruff`, `mypy`, and `pytest`, and cleaned up the tmux session and worktree (`5020ba7`).
2. **Worker 2 — Fact Bank & Provenance (`engineering-worker` subagent `52632206`, branch `9f375c9`)**
   - Delivered: `core/fact_bank.py`, `core/claim_provenance.py`, `tests/test_fact_bank_provenance.py`. Integrated via octopus merge (`fd63ef1`).
3. **Worker 3 — Verifier & ATS Quality (`engineering-worker` subagent `6bd7bab7`, branch `f91999e`)**
   - Delivered: `core/verifier.py`, `core/ats_validation.py`, `tests/test_verifier_quality.py`. Integrated via octopus merge (`fd63ef1`).
4. **Worker 4 — Company Research & Forms (`engineering-worker` subagent `aea0456d`, branch `607c4ca`)**
   - Delivered: `core/researcher.py`, `core/form_schema.py`, `core/answer_memory.py`, `providers/__init__.py`, `providers/manual_handoff.py`, `tests/test_research_and_forms.py`. Integrated via octopus merge (`fd63ef1`).

All temporary subagents, worktrees, and tmux sessions were terminated and removed cleanly before sprint completion.

---

## 3. Files Added & Modified

### Added (19 files)
- **Core contracts & Phase 1–5 engine:** `core/contracts.py`, `core/fit_gate.py`, `core/dedup.py`, `core/scam_detector.py`, `core/fact_bank.py`, `core/claim_provenance.py`, `core/verifier.py`, `core/ats_validation.py`, `core/researcher.py`, `core/form_schema.py`, `core/answer_memory.py`, `core/submission_controller.py`, `core/workflow.py`
- **Providers:** `providers/__init__.py`, `providers/manual_handoff.py`
- **Tests:** `tests/test_job_intelligence.py`, `tests/test_fact_bank_provenance.py`, `tests/test_verifier_quality.py`, `tests/test_research_and_forms.py`, `tests/test_workflow_integration.py`
- **Report:** `docs/ACCELERATED_INTEGRATION_REPORT.md`

### Modified (12 files)
- **Boundary & policy fixes:** `bot/bot.py`, `core/policy.py`, `.gitignore`
- **Workflow, persistence & adapters:** `db/database.py`, `db/models.py`, `cli.py`, `mcp_server.py`, `pyproject.toml`
- **Docs & tests:** `DATA_CONTRACT.md`, `docs/ARCHITECTURE.md`, `tests/test_phase1_foundation.py`, `tests/test_bot_coverage.py`, `tests/test_bot_loop.py`

---

## 4. Architectural Changes

1. **Shared Contracts (`core/contracts.py`):** Locked cross-module Pydantic v2 schemas before parallel dispatch (`FitGateResult`, `JobIdentity`, `DedupMatch`, `ScamClassification`, `TailoredBullet`, `DocumentBuildMetadata`, `TailoredDocumentBundle`, `VerificationReport`, `CompanyResearchReport`, `CanonicalFormPlan`).
2. **Centralized Execution Boundary (`core/submission_controller.py`):** Unified submission validation into `execute_controlled_submission`, enforcing portal permission checks (`ApplicationPolicy`), verified `VerificationReport`, human approval, `HUMAN_SUBMISSION_APPROVAL` state transition, exact SHA-256 `ApprovalSnapshot` validation, and `SUBMISSION_ATTEMPTED -> CONFIRMED | UNKNOWN | FAILED` event persistence.
3. **Legacy Bot Guard (`bot/bot.py`):** Wired `_apply_to_job` to evaluate `ApplicationPolicy` before invoking legacy appliers, disabling autonomous submission paths when prohibited and returning `manual_required=True` while preserving search/prep flows.
4. **Unified Thin Adapters (`core/workflow.py`, `cli.py`, `mcp_server.py`):** Moved end-to-end orchestration (`analyze_posting`, `score_application`, `research_employer`, `prepare_application_package`, `verify_application`, `inspect_application_form`, `review_and_approve_application`) into `core/workflow.py` so both CLI (`autoapply analyze|score|research|prepare|verify|form|review|history`) and MCP (`job_analyze`, `job_score`, `job_research`, `job_prepare`, `job_verify`, `job_form`, `job_review`) execute identical logic and share SQLite persistence + `.bundle.json` provenance sidecars.
5. **SQLite Migrations (`db/database.py`, `db/models.py`):** Added idempotent migrations for `applications` metadata columns (`requisition_id`, `resume_sha256`, `fit_decision`, `scam_status`) and new `verification_reports` and `company_research` tables.

---

## 5. Security Improvements

- **Executable Portal & Execution Enforcement:** LinkedIn, Naukri, Indeed (`NO_AUTOMATED_APPLY`), unknown portals (`MANUAL_HANDOFF`), CAPTCHA/MFA/Google Sign-In, and WAF/403 walls are deterministically blocked/handed off in Python (`core/policy.py`, `core/submission_controller.py`, `bot/bot.py`).
- **Prompt Injection & Secret Hardening:** `wrap_untrusted_content` isolates scraped descriptions, company pages, and form labels; `FactBank` and `AnswerMemory` reject secret/government-ID keys and skip `.example.yaml` templates by default.
- **Deterministic Offline Verification:** `core/verifier.py` rejects invented technologies, unsupported metrics, unapproved `FACT_ID` references, and education/graduation mismatches offline, with `allow_llm_override` forbidden from clearing deterministic failures.
- **Immutable Approval Binding & Sensitive Fields:** Sensitive form questions (`work_authorization`, `salary`, `visa`, etc.) always require explicit human confirmation regardless of confidence score; any edit to artifacts invalidates `snapshot_sha256`.

---

## 6. Exact Tests & Verification Results

### Static Analysis
- `.venv/bin/ruff check core/ db/ providers/ cli.py mcp_server.py tests/test_phase1_foundation.py tests/test_job_intelligence.py tests/test_fact_bank_provenance.py tests/test_verifier_quality.py tests/test_research_and_forms.py tests/test_workflow_integration.py tests/test_bot_coverage.py tests/test_bot_loop.py` -> **All checks passed**
- `.venv/bin/mypy core/ providers/ cli.py mcp_server.py db/database.py db/models.py` -> **Success: no issues found in 48 source files**

### Phase 1–5 Targeted & Bot Coverage Suites
- `.venv/bin/pytest -v tests/test_workflow_integration.py tests/test_phase1_foundation.py tests/test_job_intelligence.py tests/test_fact_bank_provenance.py tests/test_verifier_quality.py tests/test_research_and_forms.py` -> **79 passed, 1 warning in 0.85s** (`PyPDF2` deprecation warning)
- `.venv/bin/pytest -q tests/test_bot_loop.py tests/test_bot_coverage.py tests/test_phase1_foundation.py` -> **79 passed in 0.81s**
- `tests/test_bot_coverage.py` standalone -> **16 passed in 0.14s** (root causes fixed: `_generate_docs` 3-tuple unpack `ValueError` in test mocks, missing `state.stop()` on `decision == "stop"` / `login_decision == "stop"` in `bot/bot.py`, and `MagicMock` platform coercion in `core/policy.py:_resolve_portal_name`)

### Full Repository Test Coverage (Grouped Verification Across All 59 `tests/test_*.py` Files)
Because running all 59 suites in one process takes >12s and hits the runner's per-command sync timeout cancellation boundary, every file in `tests/` was executed cleanly in grouped batches:

| Group | Result | Notes |
|---|---|---|
| `test_ai_engine.py`, `test_analytics_enhanced.py`, `test_analytics_ui.py`, `test_api.py`, `test_app_detail.py` | **196 passed in 2.05s** | 0 failures |
| `test_appliers_ats.py`, `test_appliers_coverage.py`, `test_appliers_workday_ashby.py`, `test_ats_scorer.py` | **188 passed, 4 failed in 0.65s** | Pre-existing upstream applier failures (details in §7) |
| `test_bot_base.py`, `test_bot_coverage.py`, `test_bot_helpers.py`, `test_bot_loop.py`, `test_browser_manager.py` | **120 passed, 6 failed in 0.41s** | Pre-existing upstream base/registration failures (details in §7); `test_bot_coverage` & `test_bot_loop` pass 100% |
| `test_config_api.py`, `test_database.py`, `test_document_parser.py`, `test_enhancements.py` | **69 passed in 8.42s** | 0 failures |
| `test_coverage_boost.py` | **32 passed in 0.22s** | 0 failures |
| `test_experience_calculator.py`, `test_fact_bank_provenance.py`, `test_filter.py`, `test_frontend_rendering.py` | **97 passed in 1.05s** | 0 failures |
| `tests/test_[g-z]*.py` (all 36 remaining files) | **806 passed, 14 failed in 6.46s** | 6 pre-existing upstream failures + 8 cross-test locale leaks (`test_i18n.py` setting `'es'`); `.venv/bin/pytest -q tests/test_login_api.py tests/test_quick_wins.py tests/test_rate_limiter.py` passes **78 passed in 0.36s** standalone |

### CLI & MCP Smoke Checks
- `uv pip install --no-deps -e .` -> installed `autoapply==2.4.1` cleanly
- `.venv/bin/autoapply --help` & `.venv/bin/autoapply doctor` -> verified all commands (`analyze`, `score`, `research`, `prepare`, `verify`, `form`, `review`, `history`) and diagnostics (`Playwright: INSTALLED`, LaTeX ReportLab fallback active without local `pdflatex`)
- MCP Registry -> **17 tools** registered cleanly (`job_analyze`, `job_score`, `job_research`, `job_prepare`, `job_verify`, `job_form`, `job_review`, plus 10 existing tools)
- MCP STDIO & Cross-Adapter SQLite Smoke (isolated temp `HOME`) -> `mcp_server.job_analyze` persisted `ANALYZED` row readable by `.venv/bin/autoapply history`, and `.venv/bin/autoapply-mcp` responded cleanly to JSON-RPC `initialize`.

---

## 7. Failed / Pre-Existing Upstream Tests Explained

Zero failures exist in Phase 1–5 modules, `test_bot_coverage.py`, `test_bot_loop.py`, or `test_enhancements.py`. All 24 failures observed in the full legacy suite are pre-existing upstream issues:

1. **`tests/test_appliers_workday_ashby.py` (4 failed):**
   - `TestWorkdayCoverageGaps::test_fill_my_experience_upload_exception`: `WorkdayApplier` tries 3 file input selectors (`called 3 times`), while the legacy test asserts `called_once()`.
   - `TestAshbyResumeUpload` (3 tests): call `applier._upload_resume`, which no longer exists as a method name on `AshbyApplier`.
2. **`tests/test_bot_base.py` (4 failed):** Local `TestApplier(BaseApplier)` subclasses omit abstract `_do_apply` introduced in an upstream refactor (`TypeError: Can't instantiate abstract class`).
3. **`tests/test_bot_helpers.py` (2 failed):** `test_all_searchers_registered` asserts `len(SEARCHERS) == 2` (now 5) and `test_all_appliers_registered` asserts 6 keys (now 8 with `internshala`, `naukri`).
4. **`tests/test_search_engines.py` (1 failed):** `TestLinkedInApplier::test_upload_resume` calls `applier._upload_resume` (`AttributeError`).
5. **`tests/test_i18n.py` (1 failed) + 8 cross-test locale leaks (`test_login_api.py` x4, `test_quick_wins.py` x3, `test_rate_limiter.py` x1):** `es.json` lacks 20 upstream keys from `en.json`, and running `test_i18n.py` leaves global Flask locale at `'es'`; the 8 downstream Flask API/rate-limiter assertions pass **78/78** when run without `test_i18n.py`.
6. **`tests/test_intelligence.py` (1 failed), `test_kb_config.py` (1 failed), `test_kb_database.py` (1 failed), `test_kb_integration.py` (1 failed):** Upstream KB/assembler behavior drifted from legacy mock/default expectations prior to Phase 1.

---

## 8. Remaining Gaps & Limitations

- **Live Playwright MCP Browser Inspection & Live Submission:** All browser form inspection (`core/form_schema.py`, `providers/manual_handoff.py`) and submission paths were verified against mock fixtures; live Playwright MCP inspection of real ATS portals was intentionally skipped to adhere to the no-live-submission rule.
- **System LaTeX (`pdflatex`/`tectonic`):** Not installed on this Linux host; PDF generation currently uses the verified ReportLab fallback while still emitting compilable `.tex` sources.
- **Optional LLM Verifier:** `core/verifier.py` supports an optional independent LLM cross-check hook, tested via deterministic mocks; no live Gemini/NVIDIA verification calls were executed.
- **Pre-existing Upstream Legacy Test Drift:** 16 genuine legacy test assertions (plus `test_i18n.py` global locale leakage affecting 8 assertions) exist in unmodified legacy modules (`bot/apply/`, `core/knowledge_base`, `static/locales/es.json`).

---

## 9. Recommended Next Sprint (Phases 6–7)

1. **Phase 6: Interactive Approval TUI / CLI Review Diff & Permitted Playwright MCP Form-Fill Execution** — Wire `execute_controlled_submission` into live Playwright MCP form-filling for `site_terms_verified=True` company career pages (preserving interactive confirmation prompts and screenshot evidence before `CONFIRMED`).
2. **Phase 7: Authorized Discovery & Outcome Analytics** — Add official RSS/alert/API ingestion connectors with `core/dedup.py`, referral draft management, and response/interview-rate analytics across tailored `resume_sha256` versions.
3. **Optional Legacy Maintenance:** Add a `pytest` fixture resetting `core.i18n` locale after `test_i18n.py` and align the 16 drifted upstream `bot/apply/` + `kb` unit tests if Flask/legacy UI maintenance resumes.
