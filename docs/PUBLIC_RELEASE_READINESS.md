# ApplyForge Public Release Readiness Report

**Branch:** `feat/public-distribution-skills-browser` (branched from `master` `a702c01`)  
**Scope:** Public packaging & distribution, browser engine abstraction, canonical Agent Skills + installers, local storage security hardening, professional writing intelligence & visual PDF QA, `Get-hired` architecture blueprint, and **Personal Dogfooding & Live ATS Validation Phase**.  
**Release boundaries:** Public distribution & Rust migration are **paused pending 10–20 real personal dogfooding applications**; no PyPI publish, no public hosting deployment, no frontend, and zero live job portal submissions performed.

---

## 1. Commits on `feat/public-distribution-skills-browser`

1. `dc12fe2` — `feat(config): define BrowserConfig contract and APPLYFORGE env overrides`
2. `1d95ccf` — `build(packaging): Package ApplyForge CLI and MCP distribution`
3. `0242d2a` — `feat(skills): Add ApplyForge canonical skill, references, and installer`
4. `422d897` — `docs(skills): strengthen formal cover letter, resume, and form-box guidelines`
5. `64479ba` — `feat(browser): abstract browser engines, isolate profiles, remove stealth flags`
6. `06190a3` — `feat(cli): integrate ApplyForge branding, install-skills, browser doctor, and public README`
7. `65c0572` — `fix(browser): log Playwright executable_path probe failures cleanly`
8. `cbca040` — `docs(release): add public release readiness and benchmark report`
9. `cea968b` — `chore(gitignore): exclude local candidate markdown dossiers in profile/`
10. `18ec735` — `feat(verifier): enforce formal document standards, non-fabricating XYZ guidance, and isolate app_state test`
11. `d829d51` — `feat(security): enforce POSIX 0700/0600 local storage permissions and skill-installer conflict protection`
12. `8937d46` — `feat(quality): add taxonomy validation, human-voice/typography lint, visual PDF QA, and LaTeX header/widow fixes`
13. `aa93a61` — `feat(skills): add writing intelligence standards, workflows, templates, inspect_pdf, and 12-scenario evals`
14. *(final docs commit adding `Get-hired` study/migration blueprints and updating this report)*

---

## 2. Key Deliverables & Documentation Index

| Domain | Key Files & Documentation |
|---|---|
| **Packaging & Distribution** | `pyproject.toml`, `MANIFEST.in`, `docs/DISTRIBUTION_GUIDE.md`, `tests/test_packaging_distribution.py` |
| **Browser Engine Abstraction** | `bot/browser.py`, `config/settings.py`, `docs/BROWSER_CONFIGURATION.md`, `tests/test_browser_engine_upgrade.py` |
| **Agent Skills & Installer** | `skills/applyforge/SKILL.md`, 15 `references/*.md`, 2 `workflows/*.md`, 3 `templates/*.md`, `skills/applyforge/scripts/inspect_pdf.py`, `core/skill_installer.py`, `.claude-plugin/{plugin.json,.mcp.json}`, `docs/AGENT_SKILLS_GUIDE.md` |
| **Local Storage & Conflict Guards** | `core/workflow.py` (`restrict_local_permissions`), `core/skill_installer.py` (`--force`), `DATA_CONTRACT.md`, `tests/test_local_storage_security.py` |
| **Writing Intelligence & Visual QA** | `core/form_schema.py` (14-category taxonomy), `core/ats_validation.py` (`validate_typography_and_dates`, `lint_human_voice`, `inspect_pdf_visual_layout`), `core/verifier.py`, `core/package_builder.py`, `core/latex_compiler.py`, `templates/latex/*.tex.j2`, `docs/PROFESSIONAL_WRITING_STANDARD.md`, `docs/DOCUMENT_QUALITY_STANDARD.md`, `tests/test_professional_writing_quality.py` |
| **`Get-hired` Architecture & Rust Blueprint** | [GET_HIRED_TECHNICAL_STUDY.md](./GET_HIRED_TECHNICAL_STUDY.md), [SECURITY_MODEL_COMPARISON.md](./SECURITY_MODEL_COMPARISON.md), [API_FIRST_DISCOVERY_ARCHITECTURE.md](./API_FIRST_DISCOVERY_ARCHITECTURE.md), [RUST_MIGRATION_BLUEPRINT.md](./RUST_MIGRATION_BLUEPRINT.md), [PERFORMANCE_BENCHMARK_PLAN.md](./PERFORMANCE_BENCHMARK_PLAN.md) |
| **Personal Dogfooding & Architecture** | [PERSONAL_DOGFOODING_REPORT.md](./PERSONAL_DOGFOODING_REPORT.md), [SYSTEM_ARCHITECTURE_GUIDE.md](./SYSTEM_ARCHITECTURE_GUIDE.md), `tests/test_personal_dogfooding_workflow.py` |

Local non-committed candidate workspace files reside strictly in gitignored `profile/` paths (`0700`/`0600` permissions) with zero passwords, tokens, or personal data in Git or build archives.

---

## 3. Post-`aa93a61` Verification Commands & Exact Results

| Check | Exact Command / Scope | Result |
|---|---|---|
| Static Lint (`ruff`) | `.venv/bin/ruff check bot/ config/ core/ db/ providers/ cli.py mcp_server.py tests/test_professional_writing_quality.py tests/test_verifier_quality.py tests/test_agent_skills_installer.py tests/test_document_standards_validation.py tests/test_local_storage_security.py tests/test_packaging_distribution.py tests/test_browser_engine_upgrade.py` | `All checks passed!` (exit 0) |
| Type Check (`mypy`) | `.venv/bin/mypy config/settings.py bot/browser.py core/ db/database.py db/models.py providers/ cli.py mcp_server.py` | `Success: no issues found in 51 source files` (exit 0) |
| Offline 12-Scenario Writing & Visual QA Evals | `NVIDIA_API_KEY="" GEMINI_API_KEY="" .venv/bin/pytest -q tests/test_professional_writing_quality.py` | `12 passed, 1 warning in 0.73s` (Scenarios A–L) |
| `gevent` API & Coverage Suites (isolated process) | `NVIDIA_API_KEY="" GEMINI_API_KEY="" .venv/bin/pytest -q tests/test_api.py` and `tests/test_coverage_boost.py` | `58 passed in 1.27s` and `32 passed in 0.24s` |
| Full Repository Run (68 non-gevent files of 70 total) | `NVIDIA_API_KEY="" GEMINI_API_KEY="" .venv/bin/pytest -q --ignore=tests/test_api.py --ignore=tests/test_coverage_boost.py` | **`1597 passed, 9 failed, 1 warning`** (after logging fix in `bot/browser.py`) — `TestAppState::test_default_values` passes inside the full suite; the only 9 failures are the exact pre-existing parent failures on `master` `a702c01` (`test_appliers_workday_ashby.py` x4, `test_intelligence.py` x1, `test_kb_config.py` x1, `test_kb_database.py` x1, `test_kb_integration.py` x1, `test_search_engines.py` x1) |
| Packaging, Wheel, Sdist & Clean Scratch Venv | `uv build --wheel --sdist` + archive content/purity assertion + clean `uv venv` outside repo (`applyforge --help`, `autoapply --help`, `applyforge doctor`, `applyforge-mcp` STDIO `initialize`) | **`applyforge-2.4.1-py3-none-any.whl` (`135` files), `applyforge-2.4.1.tar.gz` (`232` files), `ASSETS_AND_PURITY=OK`, `CLEAN_VENV_WHEEL_CLI_MCP=OK`** |
| Visual PDF Inspection (Synthetic Samples) | `skills/applyforge/scripts/inspect_pdf.py --render` + `read_file` on rendered PNG pages (synthetic resume & cover letter) | `passed: true, warnings: [], errors: []`, single-page clean layout, matching candidate header + spacing verified after cover-letter header fix |

*(Note: Pytest runs export `NVIDIA_API_KEY="" GEMINI_API_KEY=""` to isolate CLI dotenv tests from host `.env` credentials.)*

---

## 4. Browser Benchmarks (Measured on Reference Linux x86_64 Host)

Target: deterministic local HTTP 5-field ATS form (`127.0.0.1`), `timeout=30000 ms`, zero stealth args:

| Engine / Method | Binary / Source | Launch Time | Cold DOM + Extract | Warm Reload | Fields Extracted | Profile Retained After `close()` |
|---|---|---|---|---|---|---|
| HTTP-first GET | `requests.get` | — | **3.21 ms** avg | — | N/A | N/A |
| `chromium` (headless) | Playwright Chromium (`chromium-1259`) | 1,259.16 ms | 91.22 ms | 28.91 ms | 5 / 5 | Yes |
| `chrome` (headless) | `/usr/bin/google-chrome-stable` | 1,230.55 ms | 85.63 ms | 43.81 ms | 5 / 5 | Yes |
| `brave` | Not installed on host | Not benchmarked | Not benchmarked | Not benchmarked | Covered by mocked unit tests | Guarded via `validate_isolated_profile_dir` |

---

## 5. Agent CLIs & Live Skill + MCP Discovery Verified

- **Installed canonical skills (`22` files per target):** `applyforge install-skills --target all --scope project --force` synced `SKILL.md`, `15` references, `2` workflows, `3` templates, and `inspect_pdf.py` to `.agents/skills/applyforge/`, `.claude/skills/applyforge/`, and `.opencode/skills/applyforge/`.
- **Live End-to-End Synthetic Invocations (Zero Submissions):**
  - **OpenCode (`opencode v2.5.1`, `opencode/big-pickle`, isolated scratch workspace):** Exit `0`; loaded `SKILL.md` & references, connected to `applyforge-mcp`, executed `job_analyze` (`ANALYZED`) -> `job_score` (`FIT_APPROVED`, `100/100`) -> `job_prepare` (`DOCUMENTS_GENERATED`, `CLAIM_SYN_Q1`, SHA-256 `21b574be...`) -> `job_verify` (`DOCUMENTS_VERIFIED`, `passed=true`) -> `job_form` (`q1`/`q2` `verified`, `q3` Canada work authorization `sensitive`/`requires_user_confirmation=true`), halted cleanly and asked user `Yes`/`No` without submitting.
  - **Codex CLI (`codex-cli 0.166.0`, `gpt-6-luna`, isolated scratch workspace):** Exit `0`; loaded `.agents/skills/applyforge/SKILL.md` + references, ran MCP `job_analyze` -> `job_score` (`100/100`) -> `job_prepare` -> `job_verify` -> `job_form` (`CLAIM_SYN_Q1`), halted cleanly and asked user *"Are you legally authorized to work in Canada? The form only accepts Yes or No."* SQLite confirmed `ANALYZED -> FIT_APPROVED -> DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED` with `0` submission events.
  - **Claude Code (`claude`):** Binary not installed cleanly on host (`mise which claude` reports empty `~/.local/share/mise/installs/claude/2.1.358`); `.claude/skills/applyforge/SKILL.md` and `.claude-plugin/{plugin.json,.mcp.json}` validated statically on disk, while live interactive Claude Code execution remains unverified until installed.

---

## 6. Remaining Limitations & Verdict

1. **`pdflatex` & `claude` CLI absent on reference host:** `.tex` templates compile via ReportLab fallback (`page_count=1`, readable by `PyPDF2`); full TeX layout and live Claude Code runtime execution remain unverified locally.
2. **Brave runtime & Windows/macOS hosts:** Only Linux `x86_64` with `chromium` and `chrome` was live-tested; `brave` and Windows/macOS discovery rely on mocked unit tests.
3. **Pre-existing upstream failures:** The 9 legacy unit failures documented in §3 persist identically from parent `master` `a702c01`.
4. **Rust migration status:** The `Get-hired` analysis and `R1`–`R6` Rust migration blueprint (`docs/RUST_MIGRATION_BLUEPRINT.md`) are design specifications only; zero production Rust crates are implemented in this branch.

**Readiness Verdict:** **READY FOR PERSONAL DOGFOODING (SUPERVISED CLI/MCP; PUBLIC DISTRIBUTION & RUST REWRITE DEFERRED PENDING PILOT)**
