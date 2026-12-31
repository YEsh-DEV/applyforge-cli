# Get Hired (`Naseer-010/Get-hired`) Technical Study & Architecture Comparison

**Scope:** Design-only comparative study of `Naseer-010/Get-hired` (`v0.1.3`, `Apache-2.0`) against `applyforge-cli` (`feat/public-distribution-skills-browser`, `MIT`). No production code was modified during this study.

---

## 1. Executive Summary

`Get-hired` is a Rust-first career outreach and application pipeline organized as a 10-crate Cargo workspace paired with a Node.js Playwright sidecar (`sidecar/playwright/`). Its highest-value contributions for ApplyForge are:

1. **API/feed-first job discovery** (`crates/sources`), cutting browser dependency to form-fill only.
2. **Type-enforced delivery gates** (`Approved<T>` in `crates/core/src/approval.rs`) and **pre-click browser intent persistence** (`submit_intent` + `review_token` in `sidecar/playwright/index.mjs`).
3. **Clear separation between cold email outreach and ATS application submission** (`crates/outreach` vs `crates/apply`).

Conversely, ApplyForge is already ahead in **claim-level resume provenance** (`core/fact_bank.py`, `core/claim_provenance.py`), **deterministic document/visual PDF verification** (`core/verifier.py`, `core/ats_validation.py`), **multi-agent portable `SKILL.md` packaging** (`skills/applyforge/`), and **clean offline deterministic testing**. Furthermore, several documented invariants in `Get-hired` are weakened or unimplemented in code (see §4 and [SECURITY_MODEL_COMPARISON.md](./SECURITY_MODEL_COMPARISON.md)), so patterns should be **adapted cleanly under MIT** rather than copied wholesale.

---

## 2. `Get-hired` Workspace Architecture

```text
  CLI / TUI / Daemon / MCP (rmcp) / Telegram
        │
        ▼
  crates/pipeline (sequential orchestrator + tokio-cron-scheduler + MCP backend)
   ├── crates/sources    ──► Public ATS JSON (Greenhouse, Lever, Ashby, Workable), HN, YC, Remotive, RSS
   ├── crates/outreach   ──► Scoring, dossier provenance, char-capped drafts, PKCE Gmail delivery
   ├── crates/apply      ──► ATS field mapping, Approved<SubmitRequest>, JSON-lines BrowserDriver
   │                           └──► sidecar/playwright/index.mjs (Chromium, review_token, submit_intent)
   ├── crates/llm        ──► OpenAI / Anthropic / Gemini / Faux + GuardedProvider
   └── crates/core + crates/store (SQLite WAL via sqlx, domain types, EvidenceBank, ApprovalGate)
```

| Crate / Component | Primary Responsibility | Verified Implementation Notes |
|---|---|---|
| `crates/core` | Domain types, `EvidenceBank`, `Approved<T>`, `ApprovalGate`, errors | Private `inner: T` in `approval.rs`; retains `ApprovalDecision::AutoOptIn` variant |
| `crates/store` | `sqlx 0.8` SQLite WAL repos (`OpportunityRepo`, `ActionRepo`, `PipelineStateRepo`) | Migrations `006` and `007` exist in `migrations/` but are omitted in `crates/store/src/db.rs` |
| `crates/sources` | Public ATS & feed connectors, `scraper` HTML stripping | 30s client timeout (`lib.rs`); 6h cooldown in `remotive.rs`; no built-in HTTP 429 retry/backoff |
| `crates/llm` | Model providers + `GuardedProvider` (`guard.rs`) | Enforces UTF-8 byte limits and checks non-stopped finish reasons |
| `crates/outreach` | Preference scoring (`[-0.2, +0.2]`), verified contacts, drafting, Gmail | Fail-closed `verify_draft`; PKCE Gmail OAuth (`gmail.rs`) requires `Approved<EmailPayload>` |
| `crates/apply` + `sidecar/playwright` | ATS URL matching (`greenhouse.io`, `lever.co`, `ashbyhq.com`), form prep & submit | JSON-lines over STDIO; `0700`/`0600` session files; CAPTCHA detection halts submission |
| `crates/channels` | Telegram bot & approval cards | Email cards embed `review_card_token`; application cards omit token and label `"Approve & Submit"` |
| `crates/pipeline` | `Engine` orchestration, review delivery, `scheduler.rs`, `mcp_backend.rs` | Resets `_auto_approve_sources` to empty in `with_outreach`; 6 read-only MCP tools |
| `crates/plugin-api` | `ToolSafety` (`ReadOnly` vs `Gated`) & `GetHiredMcpServer` (`rmcp`) | Clean tool boundary between read-only discovery and gated external side effects |
| `crates/cli` | `clap` CLI, `figment` env config (`GET_HIRED__*`), daemon lock (`fs2`), doctor | `actions reconcile` covers Gmail receipts (`SendReceipt`), not ATS applications |

---

## 3. Module-by-Module Comparison & Integration Decisions

| Domain | `Get-hired` Module | `applyforge-cli` Equivalent | Decision | Rationale |
|---|---|---|---|---|
| **Domain Contracts & Policy** | `crates/core/src/{types,approval}.rs` | `core/{contracts,policy,approval,state_machine}.py` | **Adapt** | Keep ApplyForge's deterministic portal matrix (`PREPARE_ONLY` LinkedIn/Naukri, `NO_AUTOMATED_APPLY` Indeed, `MANUAL_HANDOFF` unknown) and SHA-256 `ApprovalSnapshot`; adopt Rust typestate `Approved<T>` in migration Phase R1. |
| **Submission Guard** | `submitter.rs` + `sidecar/playwright/index.mjs` (`review_token`, `submit_intent`) | `core/submission_controller.py` + `bot/apply/base.py` (`authorized_submission_context`) | **Adapt** | Combine ApplyForge's server-side SQLite verification/snapshot gate with Get-Hired's browser-side pre-click `submit_intent` lockfile and DOM `review_token` check. Reject Get-Hired's `submitted: true` on dry-run. |
| **Public Job Discovery** | `crates/sources/src/{ats,hn,yc,remotive,rss}.rs` | `core/liveness.py`, `bot/search/` | **Adopt Pattern** | Replace scraping-heavy discovery with direct public ATS JSON APIs (`Greenhouse`, `Lever`, `Ashby`, `Workable`) + feeds (`HN`, `YC`, `RSS`) and explicit per-source cooldowns. Keep `evaluate_portal_policy` isolated from discovery. |
| **Deduplication** | `OpportunityRepo::observe` (`crates/store`) | `core/dedup.py` (`find_duplicate`) | **Retain + Extend** | ApplyForge already implements multi-stage exact + fuzzy dedup (`_stage_a_field` + `_posting_similarity`). Add Get-Hired's missing URL canonicalization (`utm_*`, host/path normalization) rather than copying `OpportunityRepo`. |
| **Fit Scoring & Scam Checks** | `crates/outreach/src/scorer.rs` | `core/{fit_gate,scam_detector}.py` | **Retain** | ApplyForge's deterministic weighted rubric (`S = 0.30K + 0.25P + 0.20E + 0.15R + 0.10L`), unknown-vs-failure split, and non-auto-reject scam flags are stricter and better tested. |
| **Fact Bank & Documents** | `EvidenceBank` (`crates/core/src/evidence.rs`) | `core/{fact_bank,claim_provenance,package_builder,latex_compiler}.py`, `templates/latex/*.tex.j2` | **Retain** | ApplyForge's approved/unapproved claim separation, XYZ non-fabrication rules, and Jinja+LaTeX/ReportLab compilation are significantly more mature. |
| **Verification & Visual QA** | Minimal structural checks | `core/{verifier,ats_validation}.py`, `skills/applyforge/scripts/inspect_pdf.py` | **Retain** | ApplyForge enforces deterministic metrics/tech/education/answer-memory consistency plus `pdftoppm` visual page inspection. |
| **Browser Engine** | Node `sidecar/playwright/index.mjs` (`PlaywrightSidecar`) | `bot/browser.py` (`BrowserManager`) | **Adapt** | Keep Python `BrowserManager` for now; adopt STDIO JSON-lines sidecar boundary when migrating `core` to Rust so DOM automation stays isolated from Rust core. Reject stealth/anti-bot workarounds (neither repo uses them). |
| **Channels & Outreach** | `crates/channels` + `crates/outreach` (`gmail.rs`, `followup.rs`) | `core/researcher.py` + `skills/applyforge/workflows/recruiter-communication.md` | **Reject auto-send; Adapt draft receipts** | Keep ApplyForge's human-sent drafting (`_build_referral_suggestions`) cleanly separated from ATS application records; do not auto-send emails or approve via Telegram without token binding. |
| **MCP & Agent Interface** | `crates/plugin-api/src/mcp.rs` (6 read-only tools) + `crates/pipeline/mcp_backend.rs` | `mcp_server.py` (17 scoped tools over `core/workflow.py`) + `skills/applyforge/SKILL.md` | **Retain** | ApplyForge's MCP + progressive-disclosure `SKILL.md` architecture lets Codex/OpenCode/Claude Code drive the full lifecycle without duplicating core logic. |

---

## 4. Key Gaps Observed in `Get-hired` (Do Not Replicate)

Code inspection across `scratch/get-hired/` found concrete discrepancies between documentation and runtime behavior:
1. **Unapplied Migrations:** `crates/store/src/db.rs` skips `006_*.sql` and `007_*.sql` in its migration list.
2. **Undelivered URL Dedup:** `OpportunityRepo::observe` (`crates/store/src/repos/opportunity_repo.rs`) does not normalize URLs despite architectural documentation claiming URL deduplication.
3. **Engine vs Store Replay Gap:** `Engine::execute_approved_application` (`crates/pipeline/src/engine.rs:1432-1450`) bypasses `ActionRepo::claim_capped` when an intent row exists, deferring duplicate protection to the local JSON sidecar state rather than SQLite state-machine enforcement.
4. **Misleading Dry-Run Flag:** `crates/apply/src/submitter.rs` sets `SubmitOutcome { submitted: true }` even when `dry_run` is enabled.
5. **Channel Token Mismatch:** Telegram application cards (`crates/channels/src/approval_card.rs`) omit `review_token` and always render `"Approve & Submit"` even for dry-run actions.

---

## 5. Licensing & IP Boundary (`Apache-2.0` vs `MIT`)

`Naseer-010/Get-hired` is licensed under **Apache License 2.0**, which includes an explicit patent grant and `NOTICE`/modification preservation requirements. `applyforge-cli` is licensed under **MIT** (preserving upstream MIT notices).

- **Policy:** Do **not** copy Rust or Node source files verbatim from `Get-hired` into an MIT-licensed tree without either dual/compatible licensing review or clean-room reimplementation.
- **Approved Action:** Use this study solely as architectural specification (trait boundaries, public API endpoints, sidecar protocol shapes, benchmark methodology) when writing original ApplyForge code.

---

## 6. Related Design Blueprints

- [SECURITY_MODEL_COMPARISON.md](./SECURITY_MODEL_COMPARISON.md) — Type-level `Approved<T>` vs `ApprovalSnapshot`, sidecar intent persistence, and contradiction analysis.
- [API_FIRST_DISCOVERY_ARCHITECTURE.md](./API_FIRST_DISCOVERY_ARCHITECTURE.md) — Public ATS endpoints, canonical schema, dedup, rate limiting, and discovery-vs-policy split.
- [RUST_MIGRATION_BLUEPRINT.md](./RUST_MIGRATION_BLUEPRINT.md) — Hybrid Rust core + LaTeX + Playwright sidecar migration roadmap (`R1`–`R6`).
- [PERFORMANCE_BENCHMARK_PLAN.md](./PERFORMANCE_BENCHMARK_PLAN.md) — Reproducible benchmark matrix and explicit non-Rust bottlenecks.
