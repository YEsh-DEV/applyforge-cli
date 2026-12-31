# ApplyForge Rust Migration Blueprint (Hybrid Architecture)

**Scope:** Architecture and phased migration plan derived from studying `Naseer-010/Get-hired`'s 10-crate Rust layout. **Design-only deliverable** — zero Rust code or Cargo files are introduced in this sprint.

---

## 1. Strategic Decision: Hybrid Incremental Migration, Not Big-Bang Rewrite

Rewriting ApplyForge's mature Python document verification (`core/verifier.py`), Jinja2+LaTeX compilation (`core/package_builder.py`, `templates/latex/*.tex.j2`), and Playwright bindings in one pass risks regressing security gates (`submission_controller.py`, `approval.py`) that are already covered by tests.

Instead, target a **Hybrid Architecture**:
- Move deterministic, security-critical state machines, policy evaluation, SQLite store, deduplication, and concurrent HTTP discovery to **Rust**.
- Keep **LaTeX/Jinja/ReportLab rendering** and **Agent Skills (`SKILL.md`)** outside Rust.
- Keep **Playwright** as an isolated Node.js STDIO JSON-lines sidecar (the proven `Get-hired` `PlaywrightSidecar` pattern) or Python host bridge until Rust stabilizes.

```text
  Codex / OpenCode / Claude Code (SKILL.md)    &    applyforge CLI / STDIO MCP
                     │                                        │
                     └───────────────────┬────────────────────┘
                                         ▼
                     ┌────────────────────────────────────────┐
                     │        Rust Core & Security Engine     │
                     │  applyforge-core  │ applyforge-policy  │
                     │  applyforge-store │ applyforge-sources │
                     │  applyforge-verifier-det (types/hashes)│
                     └──────────┬─────────────────┬───────────┘
           PyO3 / JSON-RPC      │                 │   STDIO JSON-lines
           ┌────────────────────▼──┐           ┌──▼──────────────────────┐
           │ Document Engine       │           │ Node Playwright Sidecar │
           │ templates/latex/*.j2  │           │ BrowserManager isolation│
           │ pdflatex / ReportLab  │           │ review_token / CAPTCHA  │
           └───────────────────────┘           └─────────────────────────┘
```

---

## 2. Python-to-Rust Crate Mapping & Phased Roadmap

| Phase | Target Crate | Replaces / Wraps (`applyforge-cli`) | Primary Reason to Migrate |
|---|---|---|---|
| **R1** | `applyforge-core`, `applyforge-policy`, `applyforge-store` | `core/{contracts,policy,state_machine,approval,submission_controller}.py`, `db/database.py` | Compile-time `Approved<T>` typestate, strict SQLite WAL transactions (`sqlx`), elimination of dynamic Python state drift. |
| **R2** | `applyforge-sources`, `applyforge-dedup` | `core/{dedup,liveness}.py`, future ATS polling | Bounded async concurrency (`tokio`), ETag caching, zero-GIL HTML stripping (`scraper`), canonical URL + ID dedup at high volume. |
| **R3** | `applyforge-intelligence` | `core/{fit_gate,scam_detector,fact_bank}.py` | Deterministic weighted scoring (`S = 0.30K + ...`) and fast indexed claim matching without cold-starting Python per lookup. |
| **R4** | `applyforge-verifier` | Deterministic checks in `core/{verifier,claim_provenance,ats_validation,form_schema}.py` | Fast regex/set provenance, answer length/enum validation, and SHA-256 verification report persistence. Keep PDF/image rendering external. |
| **R5** | `applyforge-browser-bridge` + Node Sidecar | `bot/browser.py` (`BrowserManager`) & `bot/apply/*` | Decouple Rust core from Chromium via a compact JSON-lines protocol (`inspect`, `fill`, `submit_with_review_token`), preserving isolated profiles and zero stealth flags. |
| **R6** | `applyforge-cli` + `applyforge-mcp` | `cli.py`, `mcp_server.py` | Single native binary + sub-5ms STDIO MCP startup (`rmcp`), shelling out only to `pdflatex`/Python doc worker + Playwright sidecar when needed. |

**Retained Outside Rust:**
- `templates/latex/*.tex.j2` and `pdftoppm` visual PNG pipeline (document formatting should not be rewritten in Rust strings).
- `skills/applyforge/` (`SKILL.md`, references, workflows, installer) — Markdown/agent native.
- Optional LLM HTTP clients (`NVIDIA` / `Gemini`) can migrate last; network RTT dwarfs JSON serialization speed.

---

## 3. IPC / FFI Boundary Choice: PyO3 vs STDIO Subprocess

| Phase Window | Recommended Boundary | Why |
|---|---|---|
| **Transition (`R1`–`R4`)** | **PyO3 native Python wheel module (`_applyforge_rs`)** built with `maturin` | Lets `cli.py`, `mcp_server.py`, and all existing pytest suites (`tests/test_phase1_foundation.py`, `test_security_reliability_audit.py`) invoke Rust `evaluate_portal_policy`, `ApprovalSnapshot`, `dedup`, and `fit_gate` in-process with zero CLI breakage. |
| **Post-CLI Cutover (`R5`–`R6`)** | **Native Rust binary (`applyforge`) invoking STDIO JSON-lines workers** (`document-worker`, `playwright-sidecar`) | Removes Python runtime requirement for core CLI/MCP distribution while keeping Chromium and LaTeX isolated in dedicated child processes. |

---

## 4. SQLite Migration Continuity & Rollback Strategy

1. **Additive, Backward-Readable Migrations:** Any SQLite tables touched in Phase R1 (`applications`, `application_events`, `approval_snapshots`, `verification_reports`, `company_research`) must preserve exact column names and enum strings (`ApplicationState`) defined in `db/database.py` and `DATA_CONTRACT.md`. Every SQLite migration list must be test-asserted against all numbered migration files so none are silently skipped (avoiding `Get-hired`'s `006`/`007` omission).
2. **Golden Parity Corpus:** Run Python and Rust implementations side-by-side against identical JSON test fixtures extracted from `tests/test_professional_writing_quality.py`, `tests/test_fact_bank_provenance.py`, `tests/test_verifier_quality.py`, and `tests/test_job_intelligence.py`. Fail CI if policy action, fit score, claim error codes, or SHA-256 snapshot digests diverge by 1 bit.
3. **Feature-Flag Rollback (`APPLYFORGE_CORE_BACKEND=python|rust`):** During `R1`–`R4`, keep both PyO3 and Python paths selectable behind an env switch so any behavioral discrepancy reverts cleanly without touching user SQLite databases or `profile/` YAMLs.
