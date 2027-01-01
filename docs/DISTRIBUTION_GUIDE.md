# ApplyForge Distribution & Integration Guide

ApplyForge (`applyforge`) is a local-first CLI and MCP job application toolkit with evidence-backed LaTeX/PDF tailoring, deterministic verification, and human-supervised submission gates.

---

## 1. Package Extras & Console Scripts

| Install Target | Includes | Use Case |
|---|---|---|
| `applyforge` | Core CLI, STDIO MCP server, LaTeX/ReportLab PDF pipeline, SQLite WAL persistence, LLM client | Default CLI + AI coding agent workflows |
| `applyforge[browser]` | Core + `playwright==1.58.0` | Assisted portal inspection and visible-browser handoffs |
| `applyforge[desktop]` | Core + Flask, SocketIO, APScheduler, Gevent, PyWebView, pystray, Pillow | Legacy local desktop shell |
| `applyforge[all]` | Core + `[browser]` + `[desktop]` | Full feature set |
| `applyforge[dev]` | `[all]` + `pytest`, `pytest-cov`, `ruff`, `mypy`, `pip-audit`, `pre-commit`, `pyinstaller` | Contributors and CI |

Installed console scripts (both canonical and legacy aliases point to the same entrypoints):

- `applyforge` -> `cli:main` (alias: `autoapply`)
- `applyforge-mcp` -> `mcp_server:main` (alias: `autoapply-mcp`)

---

## 2. Prerequisites

- **Python 3.11+**
- **[uv](https://docs.astral.sh/uv/)** (recommended) or Python's built-in `venv` + `pip`
- **Optional LaTeX compiler** (`pdflatex`, TinyTeX, `xelatex`, `lualatex`, or `tectonic`) for native `.tex` -> `.pdf` compilation; ReportLab PDF generation works automatically as a fallback when no TeX binary is installed.
- **Optional Chromium** via Playwright if using `[browser]` commands (`apply` / `search` with browser portals).

---

## 3. Platform Installation Guides (Source / Editable)

### Linux

```bash
# 1. Clone the repository
git clone https://github.com/YEsh-DEV/applyforge-cli.git
cd applyforge-cli

# 2. Create a virtual environment and install with uv
uv venv .venv
source .venv/bin/activate
uv pip install -e ".[browser]"   # or "." for CLI/MCP only, or ".[dev]" for contributors

# Optional: install Chromium if using browser automation
.venv/bin/python -m playwright install chromium

# 3. Verify installation
.venv/bin/applyforge --help
.venv/bin/applyforge doctor
```

Standard `venv` + `pip` alternative:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[browser]"
```

### macOS

```bash
# 1. Install uv and optional TeX (if desired)
brew install uv
# Optional: brew install --cask mactex-no-gui

# 2. Clone and install
git clone https://github.com/YEsh-DEV/applyforge-cli.git
cd applyforge-cli
uv venv .venv
source .venv/bin/activate
uv pip install -e ".[browser]"

# Optional: Chromium for Playwright
.venv/bin/python -m playwright install chromium

# 3. Verify installation
.venv/bin/applyforge --help
.venv/bin/applyforge doctor
```

### Windows (PowerShell)

```powershell
# 1. Clone the repository
git clone https://github.com/YEsh-DEV/applyforge-cli.git
cd applyforge-cli

# 2. Create a virtual environment and install with uv
uv venv .venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[browser]"   # or "." for CLI/MCP only

# Optional: Chromium for Playwright
.venv\Scripts\python.exe -m playwright install chromium

# 3. Verify installation
.venv\Scripts\applyforge.exe --help
.venv\Scripts\applyforge.exe doctor
```

Standard `venv` + `pip` alternative on Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[browser]"
```

---

## 4. Future Standalone Tool Installation (`uv tool` / `pipx`)

Once tagged releases or wheels are published (or when installing directly from a Git release tag or local `.whl`):

### Using `uv tool install`

```bash
# Install from a built wheel or future PyPI release
uv tool install applyforge
# Or from a Git tag:
uv tool install "git+https://github.com/YEsh-DEV/applyforge-cli.git@v2.4.1"
# With browser support:
uv tool install "applyforge[browser]"
```

### Using `pipx`

```bash
pipx install applyforge
# Or with browser support:
pipx install "applyforge[browser]"
```

On macOS/Linux, `uv tool` and `pipx` place `applyforge` and `applyforge-mcp` directly on `~/.local/bin` (on Windows, `%USERPROFILE%\.local\bin`), letting MCP clients invoke `applyforge-mcp` without hardcoding a repository `.venv` path.

---

## 5. First-Run Local Profile & Secret Setup

Wheels and source distributions intentionally bundle **only sanitized `*.example.yaml` templates** and never include personal user data, `.env`, or SQLite databases.

```bash
# Copy example environment file (never commit .env)
cp .env.example .env

# Copy sanitized profile & fact-bank templates to your local profile directory
cp profile/profile.example.yaml profile/profile.yaml
cp profile/answer-memory.example.yaml profile/answer-memory.yaml
cp profile/facts/projects.example.yaml profile/facts/projects.yaml

# Initialize runtime config (~/.autoapply/) and inspect diagnostics
applyforge init
applyforge doctor
```

On Windows PowerShell, use `Copy-Item` instead of `cp`.

### Local Storage Security (`Gitignored != Encrypted`)

Local user files (YAMLs, SQLite databases, generated resumes/bundles, and Playwright browser profiles) are excluded from Git **and** hardened locally, but they are **not** individually encrypted at rest:

- **Restrictive POSIX Permissions:** On Linux and macOS, ApplyForge enforces `0700` permissions on local data/profile directories (`~/.autoapply/`, `profile/`, `resumes/`, `cover_letters/`, `experiences/`) and `0600` permissions on sensitive files (`config.json`, `autoapply.db`, `.bundle.json`, generated documents, and user YAMLs — never touching `*.example.yaml` templates). On filesystems without POSIX `chmod` semantics, permission updates fail open safely.
- **OS Keyring for Secrets:** API keys are stored via the OS Keyring rather than plaintext config files wherever supported.
- **Full-Disk Encryption:** Enable **FileVault** (macOS), **BitLocker** (Windows), or **LUKS** (Linux) to protect local SQLite databases, YAML profiles, and browser session profiles at rest.
- **Manual Backups Outside Cloud Sync:** Store manual backups of `profile/` and `~/.autoapply/` on encrypted local media rather than inside cloud-synced folders (Dropbox, iCloud Drive, OneDrive, Google Drive).

### Installing Agent Skills & Conflict Protection

Install the canonical skill bundle (`skills/applyforge/`) into Codex CLI, Claude Code, and OpenCode without overwriting local customizations:

```bash
# Safe default: aborts with status="conflict" if destination files were customized
applyforge install-skills --target all --scope project

# Explicitly overwrite modified or extra destination files
applyforge install-skills --target all --scope project --force
```

Equivalent standalone module invocation: `python -m core.skill_installer --target all --scope project [--force]`.

---

## 6. Local STDIO MCP Configurations

`applyforge-mcp` is a thin STDIO adapter (`mcp_server.py`) backed directly by `core/workflow.py` and `core/` policy/verification/state-machine modules. No local HTTP server or public port is required.

Replace `/ABS/PATH/TO/applyforge-cli/.venv/bin/applyforge-mcp` with the absolute path to your environment's binary (on Windows: `C:\\path\\to\\applyforge-cli\\.venv\\Scripts\\applyforge-mcp.exe`, or simply `"applyforge-mcp"` if installed globally via `uv tool` / `pipx`).

### Claude Code

Project-scoped `.mcp.json` (or via `claude mcp add applyforge -- /ABS/PATH/TO/.venv/bin/applyforge-mcp`):

```json
{
  "mcpServers": {
    "applyforge": {
      "command": "/ABS/PATH/TO/applyforge-cli/.venv/bin/applyforge-mcp",
      "args": []
    }
  }
}
```

### Codex CLI

Add to `~/.codex/config.toml`:

```toml
[mcp_servers.applyforge]
command = "/ABS/PATH/TO/applyforge-cli/.venv/bin/applyforge-mcp"
args = []
```

### OpenCode

Add to `~/.config/opencode/opencode.json`:

```json
{
  "mcp": {
    "applyforge": {
      "type": "local",
      "command": ["/ABS/PATH/TO/applyforge-cli/.venv/bin/applyforge-mcp"],
      "enabled": true
    }
  }
}
```

### Thin Adapter Contract (`core/workflow.py`)

- `mcp_server.py` and `cli.py` share the same deterministic orchestrator in `core/workflow.py`.
- All portal policy rules (`core/policy.py`), strict state transitions (`core/state_machine.py`), offline claim/ATS verification (`core/verifier.py`), SHA-256 immutable approval snapshots (`core/approval.py`), and submission authorization (`core/submission_controller.py`) execute inside `core/` regardless of whether a user invokes `applyforge` or `applyforge-mcp`.
- Secrets are never returned by `job_get_context`; external web content is wrapped with untrusted-input isolation markers (`core/security_guard.py`).

---

### Rust Native Runtime (`feat/rust-native-migration`)

When building the dependency-free Rust CLI and STDIO MCP binaries alongside the Playwright sidecar:

```bash
cargo build --release
cd sidecar/playwright && npm ci && cd ../..

# Point Claude Code / Codex / OpenCode MCP at the compiled Rust server:
# target/release/applyforge-mcp
./target/release/applyforge doctor
```

---

## 7. Architecture Roadmap Notes

### Optional Local Review Dashboard (Planned)

A lightweight, strictly localhost review UI can be layered on top of `core/workflow.py` and `db/database.py` (or evolved from `applyforge[desktop]`) to inspect tailored PDFs, claim provenance mappings, and canonical form answers before approving submission. Any future dashboard must remain a thin presentation layer that:

- Binds strictly to `127.0.0.1` with explicit CSRF/origin validation.
- Delegates all state transitions and SHA-256 approval snapshot creation to `core/workflow.py` and `core/submission_controller.py`.
- Never bypasses `HUMAN_REVIEW -> HUMAN_SUBMISSION_APPROVAL` human confirmation.

### Remote MCP Hosting Requirements (Future Streamable HTTP)

Local STDIO is the supported deployment model today. If `applyforge-mcp` is ever hosted remotely (e.g., via Streamable HTTP), all of the following security and compliance controls are mandatory before deployment:

1. **Authentication & Authorization:** OAuth 2.1 / signed bearer tokens with explicit per-tool scopes and short token lifetimes; never expose an unauthenticated MCP HTTP endpoint.
2. **Per-User Tenant Isolation:** Strictly isolated database schemas/files, profile/fact-bank storage, and LaTeX/PDF scratch directories keyed by verified principal ID (eliminating shared `Path("profile")` or single-user `~/.autoapply/` state).
3. **Encrypted Secret Handling:** Encrypt stored LLM/portal credentials at rest via KMS or per-tenant envelope encryption; never inject one tenant's environment variables or OS keyring entries into another tenant's worker context.
4. **Retention & Deletion Policies:** Enforce configurable TTLs and user-triggered deletion for job descriptions, generated resumes/cover letters, approval snapshots, and form answers.
5. **Immutable Audit Logging:** Emit tamper-evident audit logs capturing principal ID, tool name, application ID, policy decision, verification status, and SHA-256 approval snapshot digest (with secrets redacted).
