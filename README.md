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

```
AutoApply/
├── app.py                  # Flask + SocketIO backend (API, WebSocket events)
├── run.py                  # Entry point (port detection, server launch)
├── config/settings.py      # Pydantic config models
├── db/database.py          # SQLite database layer
├── core/
│   ├── ai_engine.py        # Multi-provider LLM API for document generation
│   ├── filter.py           # Job scoring and ATS detection
│   ├── resume_renderer.py  # PDF resume generation (ReportLab)
│   ├── scheduler.py        # Time-based bot scheduling
│   ├── knowledge_base.py   # KB CRUD, LLM extraction, resume ingestion
│   ├── document_parser.py  # PDF/DOCX/TXT/MD text extraction
│   ├── resume_parser.py    # Markdown resume → KB entries
│   ├── resume_scorer.py    # TF-IDF cosine similarity scoring
│   ├── jd_analyzer.py      # JD keyword extraction, section detection
│   ├── experience_calculator.py  # Domain-specific years from roles
│   ├── resume_assembler.py # Score, select, render, compile resumes from KB
│   ├── latex_compiler.py   # LaTeX → PDF compilation (TinyTeX/pdflatex)
│   ├── ats_scorer.py       # ATS compatibility scoring (6 platforms)
│   ├── ats_profiles.py     # ATS platform-specific scoring profiles
│   └── kb_migrator.py      # Auto-migrate legacy .txt/.md files to KB
├── bot/
│   ├── bot.py              # Main bot loop (search → filter → generate → apply)
│   ├── browser.py          # Playwright browser manager
│   ├── search/             # LinkedIn and Indeed scrapers
│   └── apply/              # Platform-specific appliers (LinkedIn, Indeed, Greenhouse, Lever, Workday, Ashby)
├── templates/index.html    # Single-page dashboard (HTML shell)
├── static/
│   ├── css/main.css        # Extracted stylesheet
│   ├── js/                 # 17 ES modules (app.js entry point)
│   └── locales/en.json     # i18n string catalog (430+ keys, 25 sections)
├── routes/                 # 8 Flask Blueprints (bot, applications, config, profile, login, analytics, lifecycle, knowledge_base)
├── electron/               # Electron desktop shell
│   ├── main.js             # App window, tray, lifecycle
│   ├── python-backend.js   # Python process management
│   ├── icons/              # Generated app icons (PNG, ICO, ICNS)
│   └── scripts/            # Build scripts (version sync, icon gen, Python bundling)
├── tests/                  # 1385 tests (pytest)
└── docs/                   # User and developer documentation
```

## Documentation

| Guide | Description |
|-------|-------------|
| [Setup & Installation](docs/guides/setup.md) | Install, first launch, platform login |
| [How the Bot Works](docs/guides/how-the-bot-works.md) | Full pipeline — searching, scoring, applying |
| [Writing Experience Files](docs/guides/experience-files.md) | Describe your background for better AI-generated resumes |
| [How AI Generation Works](docs/guides/ai-generation.md) | What happens when AutoApply creates your documents |
| [Application Flow](docs/architecture/application-flow.md) | Flowcharts for the full bot pipeline |
| [Configuration](docs/guides/configuration.md) | All settings explained |
| [Knowledge Base](docs/guides/knowledge-base.md) | Upload documents, build KB, assemble resumes with zero API calls |
| [Troubleshooting](docs/guides/troubleshooting.md) | Common problems and fixes |
| [API Reference](docs/api/endpoints.md) | REST API for developers |
| [Changelog](CHANGELOG.md) | Version history |

## Your Data

Everything stays on your machine at `~/.autoapply/`:

```
~/.autoapply/
├── config.json              # Your settings
├── autoapply.db             # Application history + Knowledge Base (SQLite)
├── profile/
│   ├── experiences/         # Your background (.txt files fed to AI)
│   ├── uploads/             # Uploaded career documents (PDF, DOCX, TXT, MD)
│   ├── resumes/             # Generated resumes (PDF)
│   ├── cover_letters/       # Generated cover letters
│   └── job_descriptions/    # Saved job postings (HTML)
├── browser_profile/         # Chrome login sessions (persisted)
└── backend.log              # Server logs
```

## Testing

```bash
python -m pytest tests/ -v
```

1385 tests covering settings, database, API endpoints, bot logic, AI engine, scoring/filtering, resume rendering, scheduling, login flow, applier modules, i18n, accessibility, security hardening, resilience, analytics, resume versioning, knowledge base, TF-IDF scoring, LaTeX compilation, ATS scoring, resume assembly, performance, intelligence, and migration.

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python, Flask, Flask-SocketIO, gevent |
| Database | SQLite (stdlib `sqlite3`) |
| Browser automation | Playwright (persistent context, system Chrome) |
| AI | Multi-provider LLM API (Anthropic, OpenAI, Google, DeepSeek) |
| PDF generation | ReportLab (fallback), LaTeX via Jinja2 templates (KB assembly) |
| Config | Pydantic v2 |
| Desktop | Electron |
| Frontend | Vanilla JS SPA (17 ES modules, no build step) |
| i18n | JSON locale files (`static/locales/`) with `t()` translation function |
| Accessibility | WCAG 2.1 AA (ARIA, keyboard nav, focus management, reduced motion) |
| Tests | pytest (1385 tests, 97% coverage on core modules) |

## Disclaimer

> **This software is provided for educational and personal-use purposes only.**
>
> - AutoApply automates interactions with third-party platforms (LinkedIn, Indeed, Greenhouse, Lever, Workday, Ashby). **Using automated tools may violate the Terms of Service of these platforms.** You are solely responsible for ensuring your use complies with all applicable terms, policies, and laws.
> - The authors and contributors are **not responsible** for any consequences arising from the use of this software, including but not limited to: account suspension or termination, legal action from platform providers, rejected or misattributed job applications, or any other damages.
> - This software is provided **"as is"** without warranty of any kind. Use it **at your own risk**.
> - The authors do not endorse or encourage violation of any platform's Terms of Service.

## Contributing

1. Fork the repo
2. Create a feature branch (`git checkout -b feature/my-feature`)
3. Make changes and add tests
4. Run `python -m pytest tests/ -v` to verify
5. Submit a pull request

## License

MIT License. See [LICENSE](LICENSE) for details.
