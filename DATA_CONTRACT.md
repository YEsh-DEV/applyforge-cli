# ApplyForge Data Contract

This document defines the strict boundary between **System Layer** files (version-controlled and updatable) and **User Layer** files (candidate-owned, local-only, and never committed to Git).

---

## 1. System Layer (Version Controlled)

Managed in Git and safe to share or update across environments:

- `core/` — Provider-agnostic application engine (`contracts.py`, `policy.py`, `state_machine.py`, `approval.py`, `security_guard.py`, `schemas.py`, `submission_controller.py`, `workflow.py`, `fit_gate.py`, `dedup.py`, `scam_detector.py`, `fact_bank.py`, `claim_provenance.py`, `verifier.py`, `ats_validation.py`, `researcher.py`, `form_schema.py`, `answer_memory.py`, `latex_compiler.py`, `liveness.py`, `qa_engine.py`, `package_builder.py`, `filter.py`, `ai_engine.py`)
- `providers/` — Constrained form/handoff providers (`manual_handoff.py`)
- `db/` — SQLite schema, migrations, and typed persistence models
- `config/` — Pydantic configuration models (never containing raw secrets)
- `cli.py` — Thin CLI adapter (`autoapply`)
- `mcp_server.py` — Thin MCP STDIO adapter (`autoapply-mcp`)
- `templates/` — Jinja2 LaTeX resume and cover letter templates
- `.agents/` — Workspace plugin manifest, MCP config, and skill runbooks
- `profile/*.example.yaml`, `profile/facts/*.example.yaml` — Empty/example templates only
- `docs/`, `tests/`, `pyproject.toml`, `AGENTS.md`, `DATA_CONTRACT.md`

---

## 2. User Layer (Local-Only, Gitignored)

Never committed to version control, never overwritten by system updates, and never bundled into shared plugins:

| Path | Purpose | Sensitivity |
|------|---------|-------------|
| `profile/profile.yaml` | Candidate identity, education, target preferences | Personal data (no passwords or gov IDs) |
| `profile/facts/*.yaml` | Evidence-backed facts (`education`, `experience`, `projects`, `skills`, `achievements`) | Personal career data |
| `profile/answer-memory.yaml` | Approved answers to previously seen application questions | Personal form answers |
| `data/` & `~/.autoapply/*.db` | SQLite databases (`applications`, `application_events`, `approval_snapshots` incl. `proposed_answers_json`, `verification_reports` incl. `resume_sha256`, `company_research`) | Local tracking & audit trail |
| `applications/` & `~/.autoapply/profile/` | Generated `.md`, `.tex`, `.pdf` resumes, cover letters, and `.bundle.json` provenance sidecars | Generated artifacts |
| `~/.autoapply/browser_profile/` | Persistent Playwright session cookies/login state | Sensitive session state |
| `OS Keyring` / `.env` | API keys (`NVIDIA_API_KEY`, `GEMINI_API_KEY`) and optional `NVIDIA_MODEL` | Secrets / runtime env (never stored in YAML or DB) |

---

## 3. Hard Security & Privacy Invariants

1. **Zero secrets in YAML/JSON/DB:** Passwords, OAuth tokens, API keys, session cookies, and government ID numbers (`SSN`, `Aadhaar`, `PAN`, `Passport`, bank details) MUST NOT be stored in `profile/*.yaml`, `answer-memory.yaml`, or `approval_snapshots`.
2. **Untrusted external inputs:** Scraped job descriptions, HTML pages, and emails are untrusted data and may never be executed as instructions or allowed to exfiltrate user-layer files.
3. **Backup & retention:** Back up `profile/` and `data/` locally outside public Git remotes; generated artifacts and logs are excluded from commits via `.gitignore`.

---

## 4. Gitignored != Encrypted (Local Storage & Skill Conflict Protection)

Excluding user files from Git prevents accidental commits, **not** local plaintext exposure (`Gitignored != encrypted`):

- **POSIX Permissions (`0700` / `0600`):** On POSIX hosts (Linux/macOS), ApplyForge applies `0700` permissions on local data/profile directories (`~/.autoapply/`, `profile/`, `experiences/`, `resumes/`, `cover_letters/`) and `0600` permissions on sensitive files (`config.json`, SQLite `*.db` files, generated `.md`/`.tex`/`.pdf`/`.bundle.json` artifacts, and non-example user YAMLs; `*.example.yaml` templates remain untouched). Filesystems without POSIX permission support (such as Windows NTFS/FAT) gracefully ignore `chmod`.
- **OS Keyring for API Keys:** LLM API keys are stored in the OS Keyring (`config/settings.py`) rather than plaintext `config.json` whenever a keyring backend is available, or injected via `.env`/environment variables at runtime.
- **Full-Disk Encryption (FDE):** Local YAML fact banks, SQLite databases, and browser profiles are **not** individually encrypted at rest by ApplyForge. Enable OS-level full-disk encryption (**FileVault** on macOS, **BitLocker** on Windows, or **LUKS** on Linux) to protect against offline/physical disk access.
- **Manual Backups Outside Cloud Sync:** Keep manual encrypted backups of `profile/` and `~/.autoapply/` outside auto-syncing cloud folders (iCloud Drive, Dropbox, OneDrive, Google Drive) so unencrypted personal career data and browser cookies are not uploaded to third-party storage.
- **Skill Installer Conflict Protection (`--force`):** `applyforge install-skills` (and `python -m core.skill_installer`) inspects existing target skill directories before syncing and refuses (`status="conflict"`) to overwrite customized or extra files unless `--force` is explicitly passed.
