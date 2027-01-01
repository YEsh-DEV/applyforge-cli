# ApplyForge Full System Architecture & Operations Guide

A practical technical reference covering everything currently built in ApplyForge, how the layers interact end-to-end, how to operate it daily during personal dogfooding (Stages A -> B -> C), and prioritized engineering improvements.

---

## 1. End-to-End Architecture Diagram

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ 1. ENTRY SURFACES (Thin Adapters — Zero Duplicated Core Logic)             │
│  • CLI (`cli.py`): `applyforge apply <URL>`, `status`, `profile show`,      │
│    `application review <ID>`, `dogfood-report`, `doctor`, `install-skills`  │
│  • STDIO MCP (`mcp_server.py`): 17 typed tools (Codex / OpenCode / Claude)  │
│  • Canonical Skills (`skills/applyforge/`): `SKILL.md` + 15 refs + workflows│
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 2. ORCHESTRATION & INTELLIGENCE (`core/workflow.py`)                       │
│  • URL & ATS ingest (`bot/search/web_ats.py`): Greenhouse/Lever/Ashby/web  │
│  • Analysis (`liveness`, `dedup`, `scam_detector`, `wrap_untrusted_content`)│
│  • Fit Gate (`core/fit_gate.py`): Hard must-haves + weighted score S       │
│  • Employer Research (`core/researcher.py`): Official vs opinion tiers     │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 3. DOCUMENT TRUTH, RENDERING & QUALITY QA                                  │
│  • Evidence (`core/fact_bank.py`, `core/claim_provenance.py`): `CLAIM_*`   │
│  • LaTeX & PDF (`core/package_builder.py`, `core/latex_compiler.py`):      │
│    Jinja2 `templates/latex/*.tex.j2` -> `pdflatex` or ReportLab fallback   │
│  • Deterministic Verifier (`core/verifier.py`, `core/ats_validation.py`):  │
│    Metric/tech/education checks, human-voice lint, `inspect_pdf.py` PNG QA │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 4. SECURITY BOUNDARY, FORMS & DURABLE SQLITE STATE                         │
│  • Policy (`core/policy.py`): PREPARE_ONLY (LinkedIn/Naukri),               │
│    NO_AUTOMATED_APPLY (Indeed), ASSISTED_FILL_ALLOWED / MANUAL_HANDOFF     │
│  • Forms (`core/form_schema.py`, `core/answer_memory.py`): 14-class        │
│    taxonomy + `requires_user_confirmation` + secret rejection               │
│  • State Machine & Approvals (`state_machine.py`, `approval.py`,           │
│    `submission_controller.py`, `bot/apply/base.py`): SHA-256 single-use    │
│    `ApprovalSnapshot`, verified-PDF hash gate, `UNKNOWN` crash safety      │
│  • SQLite (`db/database.py`): WAL, `0600` perms, `dogfooding_logs` ledger  │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 5. ISOLATED BROWSER ENGINE (`bot/browser.py`)                              │
│  • Engines: Playwright Chromium (default), Chrome, Brave (config/env)       │
│  • Isolated `~/.autoapply/browser_profile` (`0700`); zero stealth/bypass   │
│  • `inspect_url_form_fields`: SPA form DOM inspection, HALTS on CAPTCHA/403│
└────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Implemented Subsystems in Detail

### A. Job Intelligence & URL Ingest (`bot/search/web_ats.py`, `core/{liveness,dedup,scam_detector,fit_gate}.py`)
- **ATS-First Retrieval:** Directly hits unauthenticated public JSON endpoints for `Greenhouse` (`boards-api.greenhouse.io`, including `?gh_jid=` embedded URLs on custom career domains), `Lever` (`api.lever.co`, including `lists[]` sections), and `Ashby` (`api.ashbyhq.com`), plus HTTP liveness verification (`core/liveness.py`).
- **Two-Stage Fit Gate:** Distinguishes unknown qualifications from confirmed blockers (`eligible`, `decision`, `missing_requirements`), scoring roles with `S = 0.30K + 0.25P + 0.20E + 0.15R + 0.10L`.
- **Anti-Duplicate & Scam Guard:** 2-stage exact ID/URL + fuzzy composite matching (`find_duplicate`) and non-auto-rejecting red-flag classification (`classify_scam`).

### B. Evidence-Backed Candidate Storage & Provenance (`profile/`, `core/{schemas,fact_bank,claim_provenance}.py`)
- **Structured Private Storage:** Local gitignored `profile/profile.yaml`, `profile/facts/*.yaml`, and `profile/answer-memory.yaml`, protected with POSIX `0o700`/`0o600` permissions (`restrict_local_permissions`).
- **Zero-Fabrication Proof Chain:** Every resume claim resolves to a `FactClaim.id` (`CLAIM_*`) with `verified=True`. Technologies, numbers/percentages/ranks, and graduation years must trace back to `profile.yaml` or verified `FactBank` entries.

### C. Verifier, Style Linter & Visual PDF QA (`core/{verifier,ats_validation,latex_compiler,package_builder}.py`, `skills/applyforge/scripts/inspect_pdf.py`)
- **Deterministic Verifier:** Fails closed on missing claim refs, unverified metrics/technologies, graduation/degree conflicts, or answer-memory contradictions (optional LLM verifier cannot override deterministic failures).
- **Formatting & Voice Checks:** `validate_resume_format`, `validate_cover_letter_format`, `validate_typography_and_dates` (Unicode ligatures, emojis, mixed dates), `lint_human_voice` (clichés, trailing `-ing` clauses — never forcing numeric metrics), and `inspect_pdf_visual_layout` (`pdftoppm` + `Pillow` checking blank pages, edge clipping, underfilled trailing pages, widows, font embedding, and keyword survival).

### D. Security Boundary, State Machine & Failure Classification (`core/{policy,state_machine,approval,submission_controller,security_guard}.py`, `db/database.py`)
- **Hard Portal Rules:** LinkedIn & Naukri = `PREPARE_ONLY`; Indeed = `NO_AUTOMATED_APPLY`; unknown portals = `MANUAL_HANDOFF`; career pages = verification required; CAPTCHA/MFA/WAF/`403` = immediate human handoff (`STOP` / `HUMAN_HANDOFF`).
- **End-to-End Integrity:** Legal FSM transitions (`NEW -> ANALYZED -> FIT_APPROVED -> DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED -> HUMAN_REVIEW -> APPLICATION_READY -> HUMAN_SUBMISSION_APPROVAL -> SUBMISSION_ATTEMPTED -> CONFIRMED / UNKNOWN / FAILED`), persisted `verification_reports` SHA-256 verification before submission, single-use `ApprovalSnapshot` over PDF + cover letter + canonical answers + policy version, and `authorized_submission_context` guarding `BaseApplier.apply()`.
- **Pilot Ledger (`dogfooding_logs`):** Stores stage outcomes, hashed artifacts, redacted form plans, failure stages, `retry_safe` flags, and recovery instructions with API-key/PII redaction (`redact_sensitive_data`).

---

## 3. Daily Operating Workflow (Stages A -> B -> C)

| Stage | Objective | Command / Flow | Submission Allowed? |
|---|---|---|---|
| **Stage A** (Real Job Prep) | Validate JD fetch, fit score, research, grounded resume/CL PDFs, verifier & public ATS questions | `applyforge apply "<JOB_URL>" --domain <co.com> --fetch-live --mode dry-run` -> review PDFs & `applyforge application review <ID>` | **No** (`dry-run`) |
| **Stage B** (Real Form Inspect) | Verify live DOM control extraction via isolated Chromium profile (`APPLYFORGE_BROWSER=chromium`) | `applyforge apply "<JOB_URL>" --domain <co.com> --fetch-live --inspect-browser --site-terms-verified --mode dry-run` | **No** (`dry-run` — never clicks Submit) |
| **Stage C** (Supervised Single Submit) | Inspect every prepared document and filled answer, approve exact `ApprovalSnapshot`, submit 1-by-1 | `applyforge review --job-id <ID> --answers-json <ans.json> --approve` -> `applyforge apply --job-id <ID> --mode review --site-terms-verified --answers-json <ans.json>` | **Only after explicit human confirmation on permitted portals** |

**Manual Fallback When Blocked (HTTP 403 / Login / CAPTCHA):**
Open the URL in your regular browser, save the copied job description into `jd.txt`, and run:
`applyforge apply "<JOB_URL>" --jd-file jd.txt --company "<Company>" --title "<Role>" --mode dry-run`

---

## 4. Prioritized Improvement Roadmap (Driven by Dogfooding Findings)

1. **Interactive Screening Q&A Loop in `applyforge apply`:** Prompt interactively for unresolved `confirmation_needed` questions during review, saving approved answers cleanly back into `profile/answer-memory.yaml` (keeping `work_authorization` / `salary` confirmation-gated) and feeding `answers.json` seamlessly.
2. **Stage B Pre-Submit Assisted Prefill Driver (`--prefill-only`):** Extend `inspect_url_form_fields` into an explicit "fill permitted text/select/file inputs in visible Chromium and pause before clicking Submit" mode with DOM `review_token` binding (adapted from `Get-hired`'s sidecar pattern) so users can inspect prefilled forms live in Chromium before clicking Submit themselves.
3. **Chronological Resume Bullet Ordering & Length Guard:** Sort experience/project subsections by parsed end-date (`Present` / latest year descending) in `build_grounded_resume_and_cover_letter`, and trim/flag FactBank claims `>260` characters so generated bullets never wrap past 2 lines.
4. **TeX Environment & First-Class Ashby/Workday Question APIs:** Install `pdflatex` / TinyTeX on primary dev hosts for publication-grade typography and expand `fetch_public_ats_questions` for Ashby/Workday public GraphQL/REST endpoints to eliminate unnecessary browser launches.
5. **Measured Performance & Selective Rust Phase R1 (Implemented in `feat/rust-native-migration`):** Implemented as the full 12-crate Cargo workspace (`target/release/applyforge`, `target/release/applyforge-mcp`) paired with `sidecar/playwright/index.mjs`.

---

## 5. Rust Native Workspace Architecture (`feat/rust-native-migration`)

- **Rust 12-Crate Runtime:** `target/release/applyforge` (CLI) and `target/release/applyforge-mcp` (17-tool STDIO MCP) implement domain schemas, policy gates, SQLite WAL persistence, Fit Gate, grounded document synthesis, deterministic verifier, PII-stripped LLM fallback (`APPLYFORGE_ALLOW_REMOTE_LLM=true`), and workflow orchestration with zero Python runtime dependencies (`#![forbid(unsafe_code)]`).
- **Node Playwright STDIO Sidecar (`sidecar/playwright/index.mjs`):** Executes isolated Chromium `inspect` and `--prefill-only` actions (`never_click_submit: true`, `submitted: false`), enforced behind Rust `evaluate_portal_policy` and SHA-256 `FormReviewToken` verification.
- **Full Migration Docs:** See [RUST_MIGRATION_REPORT.md](RUST_MIGRATION_REPORT.md), [RUST_FEATURE_PARITY_MATRIX.md](RUST_FEATURE_PARITY_MATRIX.md), and [RUST_TEST_REPORT.md](RUST_TEST_REPORT.md).
