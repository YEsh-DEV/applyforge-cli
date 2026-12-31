# Security Model Comparison: `Get-hired` vs `applyforge-cli`

**Scope:** Design-only threat and control audit comparing `Naseer-010/Get-hired` (`Apache-2.0`) against `applyforge-cli` (`MIT`, branch `feat/public-distribution-skills-browser`).

---

## 1. Control Architecture Side-by-Side

| Security Boundary | `applyforge-cli` (Current Python Implementation) | `Get-hired` (Rust + Node Playwright Sidecar) | Assessment |
|---|---|---|---|
| **Authorization Token / Capability** | `ApprovalSnapshot` (`core/approval.py`) binds `application_id`, company/title, URL, SHA-256 of resume PDF, cover letter, canonical answers JSON (`canonical_answers_hash`), and `POLICY_VERSION`. Runtime capability enforced via `authorized_submission_context` (`ContextVar` in `core/submission_controller.py`, checked in `BaseApplier.apply()` `bot/apply/base.py`). | Compile-time typestate wrapper `Approved<T>` (`crates/core/src/approval.rs`) with private `inner: T`. `submit_application(driver, approved: Approved<SubmitRequest>)` refuses unapproved payloads at compile time. | **Get-hired stronger at compile-time API misuse prevention**; ApplyForge binds exact document + answer hashes to approval. |
| **State Machine & Replay Prevention** | `ApplicationState` (`core/state_machine.py`) enforces legal transitions (`NEW -> ... -> HUMAN_SUBMISSION_APPROVAL -> SUBMISSION_ATTEMPTED -> CONFIRMED/UNKNOWN/FAILED`), persisted in `application_events` (`db/database.py`). Snapshots are single-use (`is_snapshot_consumed_or_revoked`, `mark_approval_snapshot_consumed`). | Sidecar persists `submit_intent` before clicking (`sidecar/playwright/index.mjs`) and refuses repeat submit if `submit_intent && !receipt`. SQLite `ActionRepo::claim_capped` tracks daily caps and intent rows. | ApplyForge enforces FSM + single-use snapshots atomically in SQLite; `Get-hired` has a store/engine skip gap (`engine.rs:1432-1450`). |
| **Pre-Submit Verification Gate** | `execute_controlled_submission` (`core/submission_controller.py`) checks persisted `verification_reports` (`_validate_verification_gate`) matched to `resume_sha256` before attempting submission. Fails closed if missing or stale. | `GuardedProvider` caps LLM UTF-8 bytes; outreach drafts pass `verify_draft`; ATS form submit checks DOM validation + unchanged values + `review_token` in sidecar. | ApplyForge verifies **document truth/fact provenance**; `Get-hired` verifies **live DOM snapshot integrity** right before clicking Submit. |
| **Portal Policy Enforcement** | `evaluate_portal_policy` (`core/policy.py`): LinkedIn/Naukri `PREPARE_ONLY`, Indeed `NO_AUTOMATED_APPLY`, unknown `MANUAL_HANDOFF`, explicit verification required for career pages. | Host allowlist in `crates/apply/src/adapters.rs` (`greenhouse.io`, `lever.co`, `ashbyhq.com`) plus public JSON discovery APIs. | ApplyForge has explicit, documented portal policy modes tested across CLI, MCP, and `BaseApplier`. |
| **Dry-Run Representation** | Explicit non-submission mode (`apply_cmd --dry-run` / manual handoff); never marks `CONFIRMED` without confirmation evidence. | `submit_application` returns `SubmitOutcome { submitted: true }` even on dry-run paths. | **ApplyForge strictly safer**; `Get-hired` dry-run return flag risks misreporting simulation as real submission. |
| **Browser Profile & Secret Isolation** | `validate_isolated_profile_dir` (`bot/browser.py`) isolates profiles inside ApplyForge data dirs (`0o700` dir / `0o600` YAML via `restrict_local_permissions`); secrets stripped from MCP/LLM context (`get_non_secret_context`). | Atomic sidecar session JSON files (`0700`/`0600`) with lockfiles (`sidecar/playwright/index.mjs`); OAuth tokens stored in local store for Gmail. | Comparable filesystem hygiene; ApplyForge keeps zero email OAuth credentials in project scope. |

---

## 2. Anti-Bot, Firewall, WAF & CAPTCHA Audit

Neither `applyforge-cli` nor `Get-hired` implements firewall, Cloudflare, or CAPTCHA bypasses:

- **`Get-hired` behavior (`sidecar/playwright/index.mjs`):** Explicitly scans DOM frames and visible text for reCAPTCHA, hCaptcha, Cloudflare Turnstile, Cloudflare challenge frames, and `"verify you are human"` / `"unusual traffic"`. On match, it halts and requires manual operator completion (plus an explicit operator receipt). Its discovery tier reduces WAF exposure simply by querying publisher-exposed JSON APIs rather than scraping protected HTML.
- **`applyforge-cli` behavior (`core/policy.py`, `bot/browser.py`):** Explicitly strips stealth arguments/automation-masking flags, forbids proxy rotation and fingerprint spoofing, enforces `HUMAN_HANDOFF` on CAPTCHA/MFA/Google Sign-In, and enforces `STOP` on HTTP `403` / WAF challenge pages.
- **Untrusted Page Content:** ApplyForge isolates HTML/text scraped via `core/researcher.py` / `job_fetch_url` as untrusted data and validates every generated claim/answer against `FactBank` and `validate_form_answer` before presentation.

---

## 3. Documented vs Actual Contradictions in `Get-hired`

Reviewing `scratch/get-hired/` exposed five implementation gaps relevant when designing ApplyForge's future Rust boundary:

1. **Unused `AutoOptIn` Plumbing:** `ApprovalDecision::AutoOptIn` and `allow_auto_source` remain compiled in `crates/core/src/approval.rs` and `crates/pipeline/src/engine.rs` even though `Pipeline::with_outreach` resets `_auto_approve_sources` to empty. **Lesson for ApplyForge:** Delete deprecated auto-submit variants completely rather than disabling them at construction time.
2. **Engine Replay Bypass (`crates/pipeline/src/engine.rs:1432-1450`):** When `ActionRepo::get` sees an existing row, `execute_approved_application` skips `claim_capped`, relying on the Node sidecar's local file lock (`submit_intent`) to prevent duplicate submission. **Lesson:** SQLite transactional lease/state transition must remain the single source of truth; sidecar locks are defense-in-depth only.
3. **Telegram Card Token Gap (`crates/channels/src/approval_card.rs`):** Cold email cards bind `review_card_token`, whereas ATS application cards emit `approve_app:{app_id}` without the form's `review_token` and always display `"Approve & Submit"`. **Lesson:** Never decouple human approval UI from the exact `ApprovalSnapshot` / `review_token` digest.
4. **Dry-Run Outcome Ambiguity (`crates/apply/src/submitter.rs:94-95`):** Returning `submitted: true` on dry-run violates the invariant that `CONFIRMED` / `submitted` means real employer acceptance. **Lesson:** Model `SubmissionOutcome` as an enum (`Confirmed`, `SimulatedDryRun`, `Unknown`, `Failed`, `HaltedForHuman`).
5. **Reconcile Coverage (`crates/cli/src/main.rs`):** `actions reconcile` supports Gmail `SendReceipt` reconciliation, not ambiguous ATS `submit_intent` states. **Lesson:** Ensure `UNKNOWN` application outcomes stay explicit and reviewable in `applyforge history` and MCP tools.

---

## 4. Hardening Patterns to Adopt in `applyforge-cli`

1. **Compile-Time Typestate Capability (Future Rust Core):** Replace runtime `ContextVar` checks (`authorized_submission_context`) with an opaque `Approved<SubmitRequest>` whose only constructor requires validating both the persisted `VerificationReport` SHA-256 and unused single-use `ApprovalSnapshot` inside SQLite.
2. **Pre-Submit DOM Review Binding (Browser Layer):** When assisted career-page filling runs via `BrowserManager` or a future sidecar, compute a `dom_review_digest` over visible field labels, filled values, and resolved submit selector during `HUMAN_REVIEW`; re-verify that DOM values have not drifted and no CAPTCHA appeared right before clicking Submit, writing a local `submit_intent` record immediately prior to click so process crash resolves to `UNKNOWN` rather than retry.
3. **Strict Enumerated Outcomes:** Never overload booleans (`submitted: bool`) across dry-run, blocked, unknown, and confirmed states.
