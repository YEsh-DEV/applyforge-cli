# ApplyForge (`applyforge`)

**Local-first, CLI-native, and Agent-Skill-ready job application toolkit with evidence-backed LaTeX/PDF tailoring, deterministic verification, isolated browser inspection, and STDIO MCP integration.**

ApplyForge keeps **you and your coding agent (Claude Code, Codex CLI, OpenCode, or Antigravity)** as the reasoning orchestrator while enforcing all security boundaries, portal policies, claim provenance checks, and SHA-256 human approvals in deterministic Python code. Everything stays local on your machine.

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP STDIO](https://img.shields.io/badge/MCP-17%20STDIO%20tools-0ea5e9.svg)](#mcp-server-integration)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## What ApplyForge Does & Who It Is For

ApplyForge is built for **students, engineers, and technical job seekers** who work in AI coding CLIs and want structured, honest, repeatable application preparation without surrendering control to blind auto-apply bots:

- **No fabricated claims:** Tailored resumes only cite verified entries from your local evidence-backed Fact Bank (`profile/facts/*.yaml`).
- **No stealth or ToS evasion:** Zero stealth flags, CAPTCHA solving, fingerprint spoofing, or proxy rotation. Blocked/restricted portals hand back cleanly to you.
- **No secret leakage:** Candidate profiles, fact banks, answer memory, SQLite databases, `.env` keys, and generated PDFs remain strictly local and gitignored.

---

## Key Features

- **CLI + Agent Skills + STDIO MCP:** Run `applyforge` directly from the terminal, connect `applyforge-mcp` (17 typed tools) via STDIO, or install canonical Open Skills (`skills/applyforge/`) for Claude Code, Codex CLI, and OpenCode via `applyforge install-skills`. Legacy `autoapply` and `autoapply-mcp` command aliases remain supported.
- **Two-Stage Fit Gate & Deduplication:** Checks mandatory eligibility (distinguishing unknown vs. confirmed failure), computes weighted fit (`0.30K + 0.25P + 0.20E + 0.15R + 0.10L`), deduplicates exact requisition IDs and fuzzy descriptions, and flags non-fatal scam/ghost-job indicators.
- **Evidence-Backed LaTeX & ReportLab PDF Pipeline:** Maps tailored bullets to `FACT_ID` / `CLAIM_ID` provenance bundles, renders Jinja2 `.tex` packages (`classic`, `modern`, `academic`, `minimal`), compiles via `pdflatex` when installed, and falls back to ReportLab PDFs offline.
- **Deterministic Offline Verifier (`verify`):** Audits claims, metrics, technologies, graduation dates, and extracted `PyPDF2` PDF readability without requiring an external LLM API key.
- **Source-Tiered Company Research (`research`):** Labels facts as `official`, `independent`, `employee_opinion`, or `unverified` and drafts referral notes without auto-sending.
- **Canonical Form Classification & Answer Memory (`form`):** Maps fields semantically, isolates prompt injections and forbidden credential/government-ID fields, reuses approved answers, and always pauses on unknown or sensitive questions (`work_authorization`, `visa_sponsorship`, compensation).
- **Configurable Non-Stealth Browser Engine:** Supports Playwright-managed `chromium` (default), optional `chrome`, and optional `brave` using dedicated ApplyForge-owned browser profiles (`~/.autoapply/browser_profile/`), never attaching to your personal browser profile.
- **Fail-Closed State Machine & SHA-256 Approvals:** Tracks every step in SQLite WAL events and binds approved PDFs, cover letters, and form answers to a single-use `snapshot_sha256`.

---

## Architecture Overview

```text
+-----------------------------------------------------------------------+
|  AI Coding Agents (Claude Code · Codex CLI · OpenCode · Antigravity)  |
|  Canonical Skill: skills/applyforge/SKILL.md (+ references/*.md)      |
+-----------------------------+-----------------------------------------+
                              | STDIO MCP / CLI
          +-------------------+-------------------+
          v                                       v
  +---------------+                       +---------------+
  |  applyforge   |  (thin adapters)      | applyforge-mcp|
  |   (cli.py)    |                       |(mcp_server.py)|
  +-------+-------+                       +-------+-------+
          +-------------------+-------------------+
                              v
+-----------------------------------------------------------------------+
|                ApplyForge Core (core/workflow.py)                     |
|  fit_gate · dedup · scam_detector · fact_bank · claim_provenance      |
|  verifier · ats_validation · researcher · form_schema · answer_memory |
|  policy · state_machine · approval · submission_controller · guard    |
+-------+-------------------------+-------------------------+-----------+
        |                         |                         |
        v                         v                         v
+---------------+         +---------------+         +-------------------+
| db/database.py|         | bot/browser.py|         |providers/ & llm/  |
| SQLite WAL    |         | Chromium /    |         | Manual handoff &  |
| local storage |         | Chrome /Brave |         | optional APIs     |
+---------------+         +---------------+         +-------------------+
```

**Application State Machine:**

```text
NEW -> ANALYZED -> FIT_APPROVED -> DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED
  -> HUMAN_REVIEW -> APPLICATION_READY -> HUMAN_SUBMISSION_APPROVAL
  -> SUBMISSION_ATTEMPTED -> CONFIRMED / UNKNOWN / FAILED
```

---

## Installation

### 1. CLI Installation (Linux, macOS, Windows)

Requires Python **3.11+** and [`uv`](https://docs.astral.sh/uv/) (recommended) or `venv` + `pip`.

```bash
git clone https://github.com/YEsh-DEV/applyforge-cli.git
cd applyforge-cli

# Minimal CLI + MCP runtime
uv venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
uv pip install -e .

# With Playwright browser inspection support
uv pip install -e ".[browser]"
python -m playwright install chromium

# Contributor setup (tests, ruff, mypy)
uv pip install -e ".[dev]"
```

Once installed, both `applyforge` / `applyforge-mcp` and legacy aliases `autoapply` / `autoapply-mcp` are available on your venv `PATH`. See [docs/DISTRIBUTION_GUIDE.md](docs/DISTRIBUTION_GUIDE.md) for OS-specific steps (Linux, macOS, Windows) and wheel/pipx/uv tool preparation.

### 2. First-Time User Setup

All personal data stays local and gitignored:

```bash
# Optional fallback LLM keys (.env is auto-loaded by the CLI without overriding shell vars)
cp .env.example .env

# Copy local candidate schemas (never commit populated personal files)
cp profile/profile.example.yaml profile/profile.yaml
cp profile/answer-memory.example.yaml profile/answer-memory.yaml
cp profile/facts/projects.example.yaml profile/facts/projects.yaml
cp profile/facts/experience.example.yaml profile/facts/experience.yaml
cp profile/facts/education.example.yaml profile/facts/education.yaml
cp profile/facts/skills.example.yaml profile/facts/skills.yaml
cp profile/facts/achievements.example.yaml profile/facts/achievements.yaml

# Initialize config and verify CLI, LaTeX/ReportLab, browser engines, and DB
applyforge init
applyforge doctor
```

### 3. MCP Server Integration (`applyforge-mcp`)

Run `applyforge-mcp` over **local STDIO** (17 scoped, typed tools; no network listener required). Detailed client snippets for **Claude Code**, **Codex CLI**, and **OpenCode** are documented in [docs/DISTRIBUTION_GUIDE.md](docs/DISTRIBUTION_GUIDE.md).

<details>
<summary>Example MCP configuration (STDIO)</summary>

```json
{
  "mcpServers": {
    "applyforge": {
      "command": "/path/to/applyforge-cli/.venv/bin/applyforge-mcp",
      "args": []
    }
  }
}
```

</details>

### 4. Agent Skills Installation

ApplyForge ships one canonical skill source under [skills/applyforge/SKILL.md](skills/applyforge/SKILL.md) with 13 progressive-disclosure references under `skills/applyforge/references/`, plus a Claude Code plugin manifest under [.claude-plugin/](.claude-plugin/plugin.json).

```bash
# Install canonical skill to project (.agents/, .claude/, .opencode/) or --scope user
applyforge install-skills --target all --scope project
```

See [docs/AGENT_SKILLS_GUIDE.md](docs/AGENT_SKILLS_GUIDE.md) for Codex CLI, Claude Code, and OpenCode integration details and non-interactive discovery notes.

---

## Browser Configuration

ApplyForge uses non-stealth Playwright contexts with isolated profiles under `~/.autoapply/browser_profile/` (or `APPLYFORGE_DATA_DIR/browser_profile/`):

```bash
APPLYFORGE_BROWSER=chromium              # chromium (default) | chrome | brave
APPLYFORGE_BROWSER_EXECUTABLE=           # optional explicit binary override
APPLYFORGE_BROWSER_HEADLESS=false        # visible by default for review/watch
APPLYFORGE_BROWSER_PROFILE=              # optional isolated ApplyForge directory
```

- Attempting to point `APPLYFORGE_BROWSER_PROFILE` at everyday user Chrome, Chromium, Brave, or Firefox profiles raises a `ValueError` safety error.
- Changing browser engine never relaxes `ApplicationPolicy` (`PREPARE_ONLY`, `NO_AUTOMATED_APPLY`, `MANUAL_HANDOFF`, `STOP`).
- Full engine options, cross-platform discovery, Brave Shields notes, and local benchmarks are in [docs/BROWSER_CONFIGURATION.md](docs/BROWSER_CONFIGURATION.md).

---

## Core CLI Pipeline

```bash
applyforge analyze --url "https://boards.greenhouse.io/company/jobs/123" --title "Backend Intern" --company "Company"
applyforge score --job-id 1
applyforge research --company "Company" --domain "company.com" --fetch-live
applyforge prepare --job-id 1 --resume-md tailored.md --cover-letter-file cover.txt
applyforge verify --job-id 1 --resume-md tailored.md
applyforge form --job-id 1 --fields-json fields.json
applyforge review --job-id 1 --answers-json approved_answers.json --approve
applyforge history
```

---

## Portal Limitations, Supported & Unsupported Workflows

| Portal / Action | Policy Enforcement | Behavior |
|---|---|---|
| **LinkedIn / Naukri** | `PREPARE_ONLY` | Job analysis, FactBank tailoring, LaTeX/PDF, and answer drafts; candidate applies manually |
| **Indeed** | `NO_AUTOMATED_APPLY` | Third-party automated Apply blocked; manual application only |
| **Company Career Pages** | `MANUAL_HANDOFF` until verified | Policy check + `site_terms_verified=True` + SHA-256 `review --approve` required |
| **CAPTCHA / MFA / OAuth** | `HUMAN_HANDOFF` | Pauses immediately for user completion in visible browser |
| **WAF / Cloudflare / HTTP 403** | `STOP` | Stops browser automation; no stealth or proxy bypass |

**Supported now:** local CLI (`applyforge`), local STDIO MCP (`applyforge-mcp`), portable Agent Skills, local SQLite WAL history, offline verification, LaTeX/ReportLab generation.  
**Not supported / out of scope:** unattended background mass auto-apply, CAPTCHA/anti-bot evasion, cloud storage, or multi-tenant remote hosting. (See [docs/DISTRIBUTION_GUIDE.md](docs/DISTRIBUTION_GUIDE.md) for the future local review dashboard architecture note and mandatory requirements before any remote MCP hosting.)

---

## Security & Privacy Model

- **Truth-in-claims:** FactBank claims require `verified: true` and non-empty provenance evidence; `core/verifier.py` blocks unverified technologies, invented metrics, or timeline mismatches offline.
- **Secret & PII hygiene:** Passwords, cookies, API keys, and government IDs (`ssn`, `aadhaar`, `pan`, `passport`, etc.) are rejected from YAML/DB schemas (`core/schemas.py`), masked in logs (`RedactingFilter`), and never bundled into wheels or sdists.
- **Prompt injection defense:** External JDs, HTML pages, and form labels are wrapped as untrusted data and filtered by `core/security_guard.py`.
- **Single-use submission snapshots:** `core/submission_controller.py` re-verifies persisted reports, checks exact `snapshot_sha256` over PDF/cover letter/answers, preserves uncertain crashes as `UNKNOWN`, and protects `BaseApplier.apply()` via `ContextVar` capability checks.

---

## Documentation

| Document | Scope |
|---|---|
| [Distribution Guide](docs/DISTRIBUTION_GUIDE.md) | Linux/macOS/Windows install, extras, clean wheel build, MCP clients, future dashboard/remote note |
| [Agent Skills Guide](docs/AGENT_SKILLS_GUIDE.md) | Canonical `skills/applyforge/`, installer, `.claude-plugin/`, Codex/Claude/OpenCode workflows |
| [Browser Configuration](docs/BROWSER_CONFIGURATION.md) | Chromium/Chrome/Brave engines, profile isolation, Brave Shields note, local benchmarks |
| [Architecture](docs/ARCHITECTURE.md) | Core/CLI/MCP boundaries, state machine, deterministic gates |
| [Rust Migration Report](docs/RUST_MIGRATION_REPORT.md) | 12-crate Cargo workspace (`applyforge`, `applyforge-mcp`), Playwright sidecar, parity & test reports |
| [Data Contract](DATA_CONTRACT.md) | System templates vs. gitignored candidate profile/facts/artifacts |
| [Public Release Readiness](docs/PUBLIC_RELEASE_READINESS.md) | Release sprint verification, test counts, benchmarks, tested CLIs, remaining limits |
| [Readiness Audit Report](docs/READINESS_AUDIT_REPORT.md) | Deep security boundary hardening & parent regression audit |

---

## Troubleshooting

- **Missing Playwright browser:** Run `applyforge doctor` to inspect detected engines, or install Playwright Chromium (`python -m playwright install chromium`) or switch `APPLYFORGE_BROWSER=chrome`.
- **No `pdflatex` binary:** `applyforge doctor` reports `FALLBACK`; `.tex` sources are still generated and compiled cleanly via ReportLab PDF.
- **HTTP 403 / CAPTCHA / login gate on portal:** ApplyForge intentionally stops or hands off to you—open the URL manually or paste the JD text instead of bypassing portal protections.
- **Skill missing in CLI agent:** Run `applyforge install-skills --target all --scope project` (or `--scope user`) and restart/reload your coding CLI session.

---

## Contributing

1. Clone `YEsh-DEV/applyforge-cli` and create a feature branch (`git checkout -b feat/my-change`).
2. Keep personal `profile/*.yaml`, `profile/facts/*.yaml`, `.env`, and `*.db` files untracked.
3. Run quality checks before opening a PR:
   ```bash
   .venv/bin/ruff check bot/ config/ core/ db/ providers/ cli.py mcp_server.py tests/
   .venv/bin/mypy config/settings.py bot/browser.py core/ db/ providers/ cli.py mcp_server.py
   .venv/bin/pytest -q
   ```

---

## License & Attribution

Released under the [MIT License](LICENSE).  
Upstream AutoApply inspiration and MIT attribution: `Copyright (c) 2026 Abhishek Mandapmalvi` (see [LICENSE](LICENSE)). ApplyForge (`applyforge-cli`) extends the project into a CLI-native, MCP-first, security-hardened toolkit (`YEsh-DEV/applyforge-cli`).
