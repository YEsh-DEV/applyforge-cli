# ApplyForge (`applyforge-cli`)

**CLI-first, human-supervised job application assistant with evidence-backed LaTeX/PDF tailoring, deterministic verification, and MCP tool integration.**

ApplyForge separates AI reasoning (via your CLI coding agent or optional NVIDIA NIM / Gemini API fallback) from deterministic Python safety controls, SQLite state tracking, and SHA-256 approval gates. Everything runs locally on your machine.

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP Tools](https://img.shields.io/badge/MCP-17%20tools-0ea5e9.svg)](#mcp-server-integration)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Key Capabilities

- **CLI & MCP Brain-First Workflow** — Use `autoapply` CLI commands or `autoapply-mcp` (17 STDIO tools) directly from your coding agent (`analyze -> score -> research -> prepare -> verify -> form -> review -> apply`).
- **Evidence-Backed Fact Bank (`PROVENANCE`)** — Resumes bind bullets to verified `FACT_ID` / `CLAIM_ID` entries (`profile/facts/*.yaml`), preventing fabricated metrics, skills, or experience.
- **Two-Stage Fit Gate & Dedup** — Evaluates mandatory requirements (distinguishing unknown from confirmed failures), scores weighted fit (`0.30K + 0.25P + 0.20E + 0.15R + 0.10L`), detects duplicate requisitions, and surfaces non-fatal scam/ghost-job warnings.
- **Source-Tiered Company Research** — Separates `official`, `independent`, `employee_opinion`, and `unverified` sources while filtering navigation chrome and isolating untrusted page content.
- **Deterministic Offline Verifier & ATS PDF Check** — Validates claims, technologies, graduation dates, and extracted PDF readability (`PyPDF2`) offline without requiring external LLM calls.
- **Canonical Form Schema & Manual Handoff** — Extracts form fields, auto-fills only safe verified profile/memory values (`first_name`, `last_name`, `email`, etc.), flags sensitive/unknown fields for confirmation, and quarantines prompt injections or forbidden ID/secret requests.
- **LaTeX & ReportLab PDF Pipeline** — Renders tailored `.tex` sources via Jinja2 templates and compiles via `pdflatex` when installed, falling back cleanly to ReportLab PDFs.
- **Multi-Provider LLM Fallback** — Supports NVIDIA NIM (with `NVIDIA_MODEL` env override and active model fallback), Google Gemini, Anthropic, OpenAI, and DeepSeek with secret redaction across logs and errors.

## Quick Start (CLI & `uv`)

**Prerequisites:** Python 3.11+, [`uv`](https://docs.astral.sh/uv/), and Chromium (optional `pdflatex` or TinyTeX for native LaTeX compilation; ReportLab fallback works out of the box).

```bash
# 1. Clone and install into .venv
git clone https://github.com/YEsh-DEV/applyforge-cli.git
cd applyforge-cli
uv venv .venv && source .venv/bin/activate
uv pip install -e ".[dev]"

# 2. Configure optional local environment secrets (.env is auto-loaded by CLI)
cp .env.example .env
# Edit .env locally to add NVIDIA_API_KEY, optional NVIDIA_MODEL, or GEMINI_API_KEY

# 3. Copy candidate profile & fact-bank templates (never committed to Git)
cp profile/profile.example.yaml profile/profile.yaml
cp profile/answer-memory.example.yaml profile/answer-memory.yaml
cp profile/facts/projects.example.yaml profile/facts/projects.yaml

# 4. Initialize runtime config and verify environment health
.venv/bin/autoapply init
.venv/bin/autoapply doctor
```

### End-to-End CLI Pipeline

```bash
# 1. Analyze URL (liveness, portal policy, dedup, scam signals) -> ANALYZED
.venv/bin/autoapply analyze --url "https://boards.greenhouse.io/company/jobs/123" --title "Backend Intern" --company "Company"

# 2. Score eligibility & weighted fit -> FIT_APPROVED
.venv/bin/autoapply score --job-id 1

# 3. Run source-tiered company research
.venv/bin/autoapply research --company "Company" --domain "company.com" --fetch-live

# 4. Render LaTeX/PDF resume & cover letter with Claim-ID provenance -> DOCUMENTS_GENERATED
.venv/bin/autoapply prepare --job-id 1 --resume-md tailored.md --cover-letter-file cover.txt

# 5. Run deterministic verifier + PDF ATS extraction check -> DOCUMENTS_VERIFIED
.venv/bin/autoapply verify --job-id 1 --resume-md tailored.md

# 6. Inspect extracted form controls & classify sensitive/unknown answers
.venv/bin/autoapply form --job-id 1 --fields-json fields.json

# 7. Record explicit SHA-256 human approval -> HUMAN_SUBMISSION_APPROVAL
.venv/bin/autoapply review --job-id 1 --answers-json approved_answers.json --approve

# 8. Inspect tracked statuses and workflow states
.venv/bin/autoapply history
```

---

## Architecture & Workflow State Machine

```text
NEW ─▶ ANALYZED ─▶ FIT_APPROVED ─▶ DOCUMENTS_GENERATED ─▶ DOCUMENTS_VERIFIED
                                                                  │
 CONFIRMED / UNKNOWN / FAILED ◀─ SUBMISSION_ATTEMPTED ◀─ HUMAN_SUBMISSION_APPROVAL ◀─ APPLICATION_READY ◀─ HUMAN_REVIEW
```

`ApplyForge Core` (`core/`, `db/`, `providers/`) contains all policy, verification, provenance, and persistence logic independently of any LLM vendor or UI. `cli.py` and `mcp_server.py` act strictly as thin adapters calling the shared `core/workflow.py` orchestrator.

## MCP Server Integration (`autoapply-mcp`)

Run `.venv/bin/autoapply-mcp` over STDIO to expose 17 scoped, typed tools directly to Claude Code / Antigravity:

| Category | MCP Tools |
|---|---|
| **Discovery & Research** | `job_get_context`, `job_check_policy`, `job_search_public_ats`, `job_fetch_url`, `job_check_liveness`, `job_research` |
| **Workflow Lifecycle** | `job_analyze`, `job_score`, `job_prepare`, `job_verify`, `job_form`, `job_review` |
| **Documents & Tracking** | `job_render_latex_package`, `job_tailor_with_api`, `job_answer_question`, `job_track_application`, `job_list_applications` |

---

## Security & Portal Policy Guarantees

- **LinkedIn & Naukri (`PREPARE_ONLY`):** Never auto-submitted; documents and answers are prepared for manual user submission.
- **Indeed (`NO_AUTOMATED_APPLY`):** Third-party automated Apply rejected.
- **Company Career Pages (`Greenhouse`, `Lever`, `Ashby`, `Workday`, etc.):** Default to `MANUAL_HANDOFF` until `site_terms_verified=True` and explicit approval are provided.
- **Security Challenges (`HUMAN_HANDOFF` / `STOP`):** CAPTCHA, MFA, Google OAuth, and WAF/HTTP 403 immediately hand off or stop—no CAPTCHA solving, stealth plugins, fingerprint spoofing, or proxy evasion.
- **Fail-Closed Verification & Single-Use Approvals:** `core/submission_controller.py` verifies persisted `verification_reports` (with `resume_sha256` & freshness), binds PDF/cover letter/`--answers-json` digests into `snapshot_sha256`, consumes snapshots single-use, records uncertain submit crashes as `UNKNOWN`, and restricts `BaseApplier.apply()` via `ContextVar` capability (`authorized_submission_context`).
- **Prompt Injection & Secret Guards:** External job descriptions, web pages, and form labels are wrapped in `<untrusted_data executable="false">`, forbidden credentials/IDs are blocked from YAML/JSON/DB, and secrets/PII are masked by `RedactingFilter`.

---

## Configuration & LLM Providers

All settings are stored locally (`~/.autoapply/config.json`) alongside gitignored `.env` / OS Keyring secrets:

| Setting | Description |
|---------|-------------|
| **Primary / Fallback LLMs** | Supports `nvidia` (default `qwen/qwen4-35b-a3b` + fallback chain), `google` (Gemini), `anthropic`, `openai`, `deepseek` |
| **Environment Overrides** | `NVIDIA_API_KEY`, `NVIDIA_MODEL`, `GEMINI_API_KEY` (CLI auto-loads local `.env` without overriding shell vars) |
| **Fit Gate Minimum** | Configurable `minimum_fit_score` (`strong_match >= 85`, `worth_considering >= 70`, `weak_match >= 50`, `skip < 50`) |
| **Profile & Fact Bank** | Candidate identity (`profile/profile.yaml`), verified claims (`profile/facts/*.yaml`), approved answers (`profile/answer-memory.yaml`) |

## Project Structure

```text
applyforge-cli/
├── AGENTS.md                 # CLI-first AI agent workspace runbook
├── DATA_CONTRACT.md          # System-layer vs gitignored user-layer contract
├── cli.py                    # Thin CLI adapter (autoapply)
├── mcp_server.py             # Thin STDIO MCP server (autoapply-mcp, 17 tools)
├── config/settings.py        # Pydantic v2 config & local .env loader
├── core/
│   ├── workflow.py           # Unified orchestrator shared by CLI & MCP
│   ├── policy.py             # Portal policy engine (PREPARE_ONLY / MANUAL_HANDOFF / STOP)
│   ├── approval.py           # Immutable SHA-256 ApprovalSnapshot creation & validation
│   ├── state_machine.py      # Strict lifecycle state machine + application_events audit
│   ├── submission_controller.py # Fail-closed verification & ContextVar capability boundary
│   ├── security_guard.py     # Secret blocklist, PII/key log redaction, untrusted isolation
│   ├── fit_gate.py           # Two-stage eligibility & weighted fit scoring
│   ├── dedup.py              # Exact requisition/ATS ID & fuzzy JD deduplication
│   ├── scam_detector.py      # Non-fatal fraud & ghost-job signal classification
│   ├── fact_bank.py          # Evidence-backed FACT_ID retrieval & provenance
│   ├── claim_provenance.py   # Bullet-to-FACT_ID mapping & reproducible metadata
│   ├── verifier.py           # Offline deterministic package & consistency verifier
│   ├── ats_validation.py     # PDF readability & text-extraction ATS checks
│   ├── researcher.py         # Source-tiered company research + draft-only referrals
│   ├── form_schema.py        # Canonical form classifier & prompt-injection quarantine
│   ├── answer_memory.py      # Previously approved answer retrieval
│   ├── ai_engine.py          # Optional multi-provider LLM fallback (NVIDIA NIM + Gemini)
│   └── latex_compiler.py     # Jinja2 LaTeX rendering + ReportLab PDF fallback
├── providers/
│   └── manual_handoff.py     # First-class manual-handoff provider
├── db/
│   ├── database.py           # Transactional SQLite WAL store & migrations
│   └── models.py             # Typed persistence models
├── profile/                  # Example templates committed; real profile YAML gitignored
├── bot/                      # Playwright drivers (apply gated by capability context)
├── docs/                     # Architecture, integration & readiness reports
└── tests/                    # Comprehensive unit, security, E2E & integration suites
```

## Documentation

| Guide | Description |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | 4-layer separation, deterministic gates & MCP transport boundary |
| [Data Contract](DATA_CONTRACT.md) | System-layer vs gitignored user-layer privacy rules |
| [Integration Report](docs/ACCELERATED_INTEGRATION_REPORT.md) | Phases 1–5 sprint integration details |
| [Readiness Audit Report](docs/READINESS_AUDIT_REPORT.md) | Security hardening, live NVIDIA/Chromium checks & verified limitations |
| [Agent Runbook](AGENTS.md) | CLI-first workflow rules for Antigravity / coding agents |
| [Changelog](CHANGELOG.md) | Release history |

## Your Data (Local-Only)

Personal profiles, fact banks, answer memory, `.env` keys, SQLite tracking DBs, and generated PDFs stay local and gitignored (`.gitignore`):

```text
~/.autoapply/ (or local profile/)
├── autoapply.db              # Applications, events, SHA-256 snapshots, verification, research
├── profile/
│   ├── profile.yaml          # Candidate identity & target preferences (no passwords/gov IDs)
│   ├── answer-memory.yaml    # Approved reusable form answers
│   ├── facts/*.yaml          # Evidence-backed education, experience, projects, skills, achievements
│   ├── resumes/              # Generated .md, .tex, .pdf, and .bundle.json sidecars
│   └── cover_letters/        # Tailored cover letters
└── browser_profile/          # Dedicated local Playwright browser session
```

## Testing & Verification

Run the critical Phases 1–5, security, workflow, E2E browser, and bot suites:

```bash
.venv/bin/ruff check core/ db/ providers/ cli.py mcp_server.py
.venv/bin/mypy config/settings.py core/ bot/apply/base.py db/database.py db/models.py providers/ cli.py mcp_server.py
.venv/bin/pytest -q tests/test_security_reliability_audit.py tests/test_nvidia_and_mcp_hardening.py tests/test_e2e_browser_form_smoke.py tests/test_phase1_foundation.py tests/test_workflow_integration.py tests/test_job_intelligence.py tests/test_fact_bank_provenance.py tests/test_verifier_quality.py tests/test_research_and_forms.py tests/test_bot_coverage.py tests/test_bot_loop.py
```

See [READINESS_AUDIT_REPORT.md](docs/READINESS_AUDIT_REPORT.md) for current verification details and host limitations (for example, `pdflatex` binary availability vs. ReportLab PDF fallback).

## Tech Stack

| Layer | Technology |
|---|---|
| CLI & MCP Adapters | Click, Rich (`cli.py`), Official MCP Python SDK STDIO (`mcp_server.py`) |
| Core Engine & Schemas | Python 3.11+, Pydantic v2 |
| Persistence | SQLite WAL (`db/database.py`) with transactional schema migrations |
| Browser Inspection | Playwright (headless/visible Chromium; no stealth or CAPTCHA bypass) |
| LLM Integration | Multi-provider (`nvidia` NIM, `google` Gemini, `anthropic`, `openai`, `deepseek`) |
| Documents | Jinja2 LaTeX templates, `pdflatex` when installed + ReportLab fallback, `PyPDF2` extraction checks |
| Quality Gates | `pytest`, `ruff`, `mypy` |

## Safety & Usage Disclaimer

> - **Supervised use only:** ApplyForge is built as a local preparation and human-supervised workflow assistant.
> - **Respect platform policies:** LinkedIn and Naukri are locked to `PREPARE_ONLY`, Indeed disallows third-party automated Apply (`NO_AUTOMATED_APPLY`), and CAPTCHAs/MFA/OAuth/WAF walls trigger immediate human handoff (`HUMAN_HANDOFF` / `STOP`).
> - You remain solely responsible for reviewing tailored resumes, form answers, and employer terms before submitting any application.

## Contributing

1. Fork or clone the repo (`YEsh-DEV/applyforge-cli`)
2. Create a feature branch (`git checkout -b feat/my-change`)
3. Make surgical changes and add tests
4. Run `.venv/bin/ruff check`, `.venv/bin/mypy`, and `.venv/bin/pytest` to verify
5. Open a pull request against `master`

## License

MIT License. See [LICENSE](LICENSE) for details.
