# ApplyForge Architecture (Phases 1–5)

ApplyForge is organized into four cleanly separated layers so business rules, security invariants, and state transitions never depend on a specific LLM client or UI.

---

## 1. Layered Separation

```text
+-------------------------------------------------------------------+
| 4. Integrations                                                   |
|    - Antigravity / Claude Code Plugin (.agents/plugins/...)       |
|    - Future ChatGPT App / External MCP Clients                    |
+-------------------------------------------------------------------+
| 3. Adapters (Thin Interfaces — Zero Business Logic)               |
|    - ApplyForge CLI (cli.py)                                      |
|    - ApplyForge MCP (mcp_server.py: STDIO now, HTTP planned)      |
|    - Providers (providers/manual_handoff.py)                      |
+-------------------------------------------------------------------+
| 2. Deterministic Policy, Security & Workflow Layer (ApplyForge Core)
|    - core/contracts.py             (Shared Phase 2-5 schemas)     |
|    - core/policy.py                (Portal rules & gate)          |
|    - core/approval.py              (SHA-256 immutable snapshots)  |
|    - core/state_machine.py         (Strict transitions + events)  |
|    - core/submission_controller.py (Central execution boundary)   |
|    - core/workflow.py              (Shared CLI/MCP orchestrator)  |
|    - core/security_guard.py        (Secret blocklist, redaction,  |
|                                     untrusted-input isolation)    |
|    - core/schemas.py               (Profile, FactBank, Answers)   |
+-------------------------------------------------------------------+
| 1. Intelligence, Verification & Persistence (ApplyForge Core)     |
|    - Phase 2: core/fit_gate.py, core/dedup.py, core/scam_detector.py
|    - Phase 3: core/fact_bank.py, core/claim_provenance.py,        |
|               core/package_builder.py, core/latex_compiler.py     |
|    - Phase 4: core/verifier.py, core/ats_validation.py            |
|    - Phase 5: core/researcher.py, core/form_schema.py,            |
|               core/answer_memory.py                               |
|    - Shared:  core/liveness.py, core/qa_engine.py, core/filter.py,|
|               core/ai_engine.py (optional batch LLM fallback)     |
|    - Persistence: db/database.py (SQLite WAL + migrations)        |
+-------------------------------------------------------------------+
```

### Provider Independence
`ApplyForge Core` does not require Claude Code, Gemini, NVIDIA, or any single LLM vendor. In CLI/MCP brain mode, the connected AI client supplies reasoning directly and Core handles deterministic validation, LaTeX/PDF rendering, policy enforcement, and persistence.

---

## 2. Deterministic Controls (Code > Prompts)

Instructions in `AGENTS.md` guide behavior, but **executable Python** enforces safety:

1. **`ApplicationPolicy` (`core/policy.py`):**
   - `linkedin` -> `PREPARE_ONLY` (automated submission rejected).
   - `naukri` -> `PREPARE_ONLY` (automated submission rejected).
   - `indeed` -> `NO_AUTOMATED_APPLY` (third-party Apply rejected).
   - Unknown portals -> `MANUAL_HANDOFF` by default.
   - Company career pages -> require `site_terms_verified=True` before assisted filling; still require an explicit valid approval snapshot before submission.
   - `CAPTCHA`, `MFA`, or `Google Sign-In` -> `HUMAN_HANDOFF` (user acts manually in visible browser).
   - `WAF` / security challenge / `HTTP 403` -> `STOP` (no bypass, stealth, fingerprinting, or proxy rotation).

2. **Immutable Approval Snapshots (`core/approval.py`, `core/submission_controller.py`, `cli.py`):**
   - Computes `snapshot_sha256` binding `application_id`, `employer`, `job_title`, `job_url`, `resume_sha256`, `cover_letter_sha256`, `proposed_answers_sha256`, and `policy_version`.
   - `review --answers-json` persists validated `proposed_answers_json` and `apply --answers-json` verifies submitted answers match `proposed_answers_sha256` (rejecting any omitted or modified answer payload).
   - `execute_controlled_submission` fails closed against persisted `verification_reports` (missing, failed, cross-app, stale `DOCUMENTS_GENERATED`, or changed `resume_sha256`) and enforces single-use snapshot consumption.
   - `bot/apply/base.py::BaseApplier.apply()` requires an active `ContextVar` capability (`authorized_submission_context`) minted exclusively by `execute_controlled_submission`.

3. **Strict State Machine (`core/state_machine.py`, `mcp_server.py`):**
   - Legal chain:
     `NEW -> ANALYZED -> FIT_APPROVED -> DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED -> HUMAN_REVIEW -> APPLICATION_READY -> HUMAN_SUBMISSION_APPROVAL -> SUBMISSION_ATTEMPTED -> CONFIRMED | UNKNOWN | FAILED`
   - Illegal transitions raise `IllegalStateTransitionError`.
   - Transitioning to `CONFIRMED` requires non-empty `confirmation_evidence`; `job_track_application` rejects workflow lifecycle status spoofing while preserving manual tracking statuses.
   - Every transition is persisted in `application_events`.

---

## 3. MCP Product Boundary & Transport Roadmap

- **Current (Phase 1):** Local `STDIO` transport via `.venv/bin/autoapply-mcp` wrapped by the workspace plugin (`.agents/plugins/autoapply-copilot/`).
- **Runtime Polish:** CLI startup (`cli.py`) automatically loads local `.env` without overriding shell variables (`config.settings.load_local_dotenv`), initializes `BrowserManager` lazily only after policy and approval checks pass, filters HTML nav boilerplate in `core/researcher.py`, and maps explicit `first_name`/`last_name` form controls in `core/form_schema.py`.
- **Future:** Optional `Streamable HTTP` transport with explicit bearer auth and scope checks, plus standalone Claude Code / ChatGPT App wrappers consuming the same `ApplyForge Core` package.
- **Out of scope in Phase 1:** Cloud multi-tenancy, public app directory submission, autonomous portal submission.
