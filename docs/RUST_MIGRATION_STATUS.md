# ApplyForge Rust Migration — Phase 0 Status Snapshot

**Branch:** `feat/rust-native-migration` (branched from local `master` `588e5d4`)  
**Snapshot Date:** `2026-12-31`

---

## 1. Local vs. Remote Git State

- **Verified local `master` HEAD (`588e5d4`):** Matches `origin/master` after PR #16 merge (`feat/public-distribution-skills-browser`, 28 feature commits + merge commit).
- **Working tree at branch creation:** Clean (`git status -s` empty).
- **Local gitignored candidate workspace (`profile/`):** Holds candidate profile (`profile/profile.yaml`, `profile/answer-memory.yaml`, `profile/facts/*.yaml` with 13 facts / 27 verified / 3 unverified guard entries, `CANDIDATE_PROJECT_DOSSIER.md`, `APPLICATION_QA_PLAYBOOK.md`) protected with `0700`/`0600` POSIX permissions. Confirmed excluded by `.gitignore`.
- **Backup verified:** Copied `/home/yesh/.autoapply/autoapply.db` (`1` tracked application row) to `/home/yesh/.autoapply/backups/autoapply.pre-rust-20261231.db` (`0600`), verified `PRAGMA integrity_check = ok`.

---

## 2. Host Toolchain & Prerequisite Verification

| Tool | Status | Version / Path |
|---|---|---|
| `rustc` | **Installed (`mise`)** | `rustc 1.101.0 (4fe83d837 2026-12-22)` |
| `cargo` | **Installed (`mise`)** | `cargo 1.101.0 (6b5fa4792 2026-12-16)` |
| `clippy` / `rustfmt` | **Installed (`mise`)** | `clippy 0.1.101` / `rustfmt 1.12.0-stable` |
| `node` / `npm` | **Installed** | `v26.12.0` / `11.20.0` (Playwright Playwright cache `/home/yesh/.cache/ms-playwright/`) |
| `pdftoppm` / `sqlite3` | **Installed** | `/usr/bin/pdftoppm`, `/usr/bin/sqlite3` |
| `pdflatex` / `tectonic` | **Not installed** | Native TeX binaries absent; Rust workspace must render `.tex` from `templates/latex/*.tex.j2` and provide pure-Rust fallback PDF compilation cleanly while logging compiler identity accurately |
| `rust-skills` (`leonardomso/rust-skills`) | **Installed** | `.agents/skills/rust-skills/`, `.claude/skills/rust-skills/`, `.opencode/skills/rust-skills/`, `~/.agents/skills/rust-skills/` |

---

## 3. Baseline Reference Oracle (Python)

The existing Python runtime (`cli.py`, `mcp_server.py`, `core/*.py`, `bot/*.py`, `db/database.py`) remains unmodified on `master` (`588e5d4`, 1,687 passing tests across 70 files; 9 legacy upstream failures documented in `PUBLIC_RELEASE_READINESS.md`) and serves as the behavioral parity oracle during Phases 1–9.
