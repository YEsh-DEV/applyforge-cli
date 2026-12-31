# ApplyForge Rust Migration Report

**Branch:** `feat/rust-native-migration`  
**Target Architecture:** 12-crate Cargo workspace (`v2.5.0-rust`) + Node.js Playwright STDIO sidecar  

---

## 1. Architecture Delivered

ApplyForge now separates domain state, security policy, persistence, intelligence, document generation, and sidecar IPC into compile-time-bounded crates with `#![forbid(unsafe_code)]`:

| Crate | Responsibility |
|---|---|
| `crates/domain` | Typed jobs, `ProfileDocument`, `FactBankDocument`, `AnswerMemoryDocument`, `FitGateResult`, `VerificationReport`, `ApprovalSnapshot`, `FormReviewToken` |
| `crates/profile` | Local YAML parsing, secret/credential scanning, PII redaction, `APPLYFORGE_DATA_DIR` isolation, `0700`/`0600` permission hardening, stopword-filtered Jaccard answer matching |
| `crates/policy` | Portal classification (`PrepareOnly`, `NoAutomatedApply`, `ManualHandoff`, `HumanHandoff`, `Stop`, `AssistedFillAllowed`), FSM transition validation, `Approved<T>` typestate, SHA-256 `ApprovalSnapshot` & `FormReviewToken` DOM fingerprint checks |
| `crates/store` | `rusqlite` SQLite WAL engine, automatic pre-migration backup (`backups/autoapply.auto-*.db`), idempotent legacy column upgrades (`salary`, `cover_letter_path`, `description_path`, `requisition_id`, `resume_sha256`, `fit_decision`, `scam_status`, `error_message`, `workflow_state`), single-use snapshot consumption, `CONFIRMED` evidence guard |
| `crates/sources` | Public Greenhouse/Lever/Ashby JSON fetchers, `?gh_jid=` resolution, HTTP liveness probes, public ATS question extraction |
| `crates/intelligence` | Untrusted prompt-injection isolation wrappers, canonical UTM-stripped deduplication, `S = 0.30K + 0.25P + 0.20E + 0.15R + 0.10L` Fit Gate, non-auto-rejecting vs critical-hit scam classification, source-tiered research, 14-class form taxonomy |
| `crates/documents` | Reverse-chronological grounded builder (`Present`/`Current` first), `minijinja` `\VAR{}`/`\BLOCK{}` LaTeX renderer, pure-Rust PDF 1.4 fallback, `lopdf` text verification, deterministic verifier, `pdftoppm` visual layout QA, HTML provenance comment stripping before PDF output |
| `crates/llm` | `RemoteLlmConsent` opt-in gate (`APPLYFORGE_ALLOW_REMOTE_LLM=true`), `SanitizedLlmPayload` stripping contact PII and sensitive answers, secret-redacted NVIDIA/Gemini/OpenAI fallback |
| `crates/browser-client` | Pre-sidecar `evaluate_portal_policy` firewall, `FormReviewToken` validation, Chromium/Chrome/Brave isolated-profile launch over STDIO JSON-lines (`sidecar/playwright/index.mjs`) |
| `crates/workflow` | Single authoritative orchestrator for `search`, `analyze`, `score`, `research`, `prepare`, `verify`, `review`, `run_guided_application_session` (including `--inspect-browser --prefill-only`), fail-closed verification check, `dogfooding_logs` failure classifier |
| `crates/cli` | Native `applyforge` binary (`doctor`, `status`, `search`, `apply`, `history`, `profile show`, `application review`, `dogfood-report`, `analyze`, `score`, `research`, `prepare`, `verify`, `review`, `check-liveness`, `context`) |
| `crates/mcp` | Thin STDIO JSON-RPC server (`applyforge-mcp`, 17 typed tools) calling `applyforge-workflow` & core crates without business-logic duplication |

---

## 2. Hardening Issues Caught & Fixed During Migration

1. **Legacy SQLite Column & Type Compatibility (`crates/store`):** Migration integration testing exposed missing `ALTER TABLE` migrations (`cover_letter_path`, `salary`, `error_message`) and `REAL` vs `INTEGER` `match_score` coercion on legacy tables. Fixed cleanly with `rows` error propagation instead of silent drops.
2. **Data Directory Isolation Leak (`crates/profile`):** Parity testing caught `resolve_user_paths(None)` falling back to repo `./profile` even when `APPLYFORGE_DATA_DIR` was explicitly exported in the environment. Fixed so explicit or `APPLYFORGE_DATA_DIR` populated profiles always take strict precedence over CWD.
3. **Verification Fail-Closed Gate (`crates/workflow`):** Tightened `review_and_approve_application` to require a persisted passing `verification_reports` row matching the application's current `resume_sha256` before issuing an `ApprovalSnapshot`.
4. **Evidence Guard on `CONFIRMED` (`crates/store`):** Enforced non-empty `confirmation_evidence` in `transition_application` matching Python's `validate_transition`.
5. **Visible Comment Leakage (`crates/documents`):** Stripped `<!-- CLAIM_* -->` provenance comments before `.tex` and fallback PDF rendering while preserving them in `.md`.
6. **Playwright Event-Loop Deadlock (`sidecar/playwright/test_sidecar.mjs`):** Replaced blocking `spawnSync` against an in-process HTTP fixture server with async `spawn`.

---

## 3. Known Limitations & Next Pilot Steps

- **`pdflatex` / `tectonic`:** Not installed in the current host environment; fallback single-column PDF generation (`rust_pdf_fallback`) works cleanly, while native TeX output remains pending host installation of `texlive-latex-base` or `tectonic`.
- **Stage C Live Submission:** Deliberately disabled/manual-only in all prefill runs (`never_click_submit: true`, `submitted: false`).
- **Live Remote LLM Integration:** Consent gate, secret redaction, and PII payload sanitization were tested offline; live API completion checks were not invoked in automated tests.
