# ApplyForge Agent Skills & MCP Integration Guide

ApplyForge ships a single canonical skill bundle at `skills/applyforge/` (`SKILL.md`, 15 progressive-disclosure references, workflows, templates, and visual QA scripts) and a STDIO MCP server (`applyforge-mcp` / `autoapply-mcp`).

Instead of maintaining divergent copies across agent harnesses, use `core/skill_installer.py` to sync the canonical bundle cleanly to Codex CLI, Claude Code, and OpenCode.

---

## 1. Canonical Source Layout

```text
skills/applyforge/
├── SKILL.md
├── references/
│   ├── operating-principles.md
│   ├── job-analysis.md
│   ├── company-research.md
│   ├── resume-engineering.md
│   ├── fact-provenance.md
│   ├── ats-validation.md
│   ├── cover-letter-guidelines.md
│   ├── application-form-guidelines.md
│   ├── application-answer-taxonomy.md
│   ├── recruiter-communication.md
│   ├── portal-permissions.md
│   ├── security-boundaries.md
│   ├── approval-protocol.md
│   ├── interview-preparation.md
│   └── troubleshooting.md
├── workflows/
│   ├── answer-application-questions.md
│   └── recruiter-communication.md
├── templates/
│   ├── resume-profile-presets.md
│   ├── application-answer-template.md
│   └── recruiter-emails.md
└── scripts/
    └── inspect_pdf.py
```

---

## 2. Installing the Skill (`core/skill_installer.py`)

Target path mappings relative to `--project-dir` (`--scope project`, default) or `$HOME` (`--scope user`):

| Target | Relative Destination |
| --- | --- |
| `codex` | `.agents/skills/applyforge` |
| `claude` | `.claude/skills/applyforge` |
| `opencode` | `.opencode/skills/applyforge` |
| `all` | Installs `codex`, `claude`, and `opencode` |

### Common Commands

```bash
# Preview installation without writing files
python -m core.skill_installer --target all --scope project --dry-run

# Install into the current project for all supported CLIs
python -m core.skill_installer --target all --scope project

# Install into user-global directories (~/.agents/skills, ~/.claude/skills, ~/.opencode/skills)
python -m core.skill_installer --target all --scope user

# Install a single target with JSON output
python -m core.skill_installer --target codex --scope project --json
```

Each non-dry-run sync replaces the target `applyforge` directory deterministically so stale reference files never linger across upgrades.

---

## 3. Claude Code Plugin & MCP STDIO Setup

ApplyForge includes a ready-to-use Claude Code plugin manifest at the repository root:

- `.claude-plugin/plugin.json`: declares the `applyforge` plugin, references `./skills/applyforge`, and links `./.claude-plugin/.mcp.json`.
- `.claude-plugin/.mcp.json`: registers the `applyforge` STDIO MCP server using command `applyforge-mcp`.

### Claude Code

1. **Plugin mode (skill + MCP together):** Point Claude Code at this repository directory as a local plugin root (`--plugin-dir .`), or install the skill directly via:
   ```bash
   python -m core.skill_installer --target claude --scope project
   ```
2. **Standalone MCP STDIO config:** Add `.claude-plugin/.mcp.json`'s entry to your MCP client configuration:
   ```json
   {
     "mcpServers": {
       "applyforge": {
         "command": "applyforge-mcp",
         "args": []
       }
     }
   }
   ```
   *(If your environment installs only the legacy script name, use `autoapply-mcp` or `.venv/bin/autoapply-mcp`.)*

### Codex CLI

1. Sync the skill into `.agents/skills/applyforge`:
   ```bash
   python -m core.skill_installer --target codex --scope project
   ```
2. Register `applyforge-mcp` as a STDIO MCP server in Codex CLI config so `job_*` tools are available alongside the skill.

### OpenCode

1. Sync the skill into `.opencode/skills/applyforge`:
   ```bash
   python -m core.skill_installer --target opencode --scope project
   ```
2. Register `applyforge-mcp` (STDIO) in OpenCode's MCP configuration.

---

## 4. MCP Tools & CLI Fallback

Agents prefer `applyforge-mcp` STDIO tools (`job_get_context`, `job_analyze`, `job_score`, `job_research`, `job_prepare`, `job_verify`, `job_form`, `job_review`, `job_track_application`, `job_list_applications`, `job_check_policy`, `job_check_liveness`, `job_fetch_url`, `job_search_public_ats`, `job_render_latex_package`, `job_answer_question`) and fall back to the `applyforge` / `autoapply` CLI when MCP is unavailable.

---

## 5. Non-Overridable Safety Guarantees

- **Authorized context only:** Reads `profile/profile.yaml`, `profile/facts/*.yaml`, and `profile/answer-memory.yaml` (or `job_get_context`). Passwords, session cookies, API keys, and government IDs are rejected by `core/security_guard.py`.
- **FactBank provenance:** Resume claims and metrics require `verified: true` and evidence (`CLAIM_*`), verified offline by `core/verifier.py` + `core/ats_validation.py`.
- **Portal policy & anti-bot boundaries:** `linkedin` and `naukri` are `PREPARE_ONLY`; `indeed` is `NO_AUTOMATED_APPLY`; CAPTCHA, WAF/HTTP 403, MFA, and stealth/proxy evasion are strictly forbidden (`core/policy.py`).
- **Explicit human approval:** Submission requires displaying the full package, obtaining explicit approval, recording a SHA-256 `ApprovalSnapshot` (`job_review --approve`), and preserving `UNKNOWN` unless non-empty `confirmation_evidence` is observed (`core/submission_controller.py`).
