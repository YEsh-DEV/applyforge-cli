# ApplyForge Copilot (CLI & Agent Skills First)

## Role & Mode
- Operate strictly from the CLI / MCP (`applyforge`, `applyforge-mcp`, legacy aliases `autoapply` / `autoapply-mcp`, `playwright` MCP, `firecrawl` MCP). Never start the Flask/desktop UI (`app.py`, `run.py`).
- Follow the canonical skill at [skills/applyforge/SKILL.md](skills/applyforge/SKILL.md) and its progressive-disclosure references under `skills/applyforge/references/`.
- AGY / the AI CLI agent is the primary reasoning brain: read user context via `job_get_context`, tailor resumes and cover letters in Markdown/LaTeX directly using verified `profile/facts/*.yaml` entries, and render `.tex` + `.pdf` via `job_render_latex_package` (or `applyforge render-latex`). Use external APIs (`NVIDIA_API_KEY` -> `GEMINI_API_KEY`) only for bulk/batch commands.

## Package Manager & Commands
Use **uv** with `.venv/bin/python`:

| Task | Command |
|------|---------|
| Diagnostics | `.venv/bin/applyforge doctor` |
| Install Agent Skills | `.venv/bin/applyforge install-skills --target all --scope project` |
| Render LaTeX | `.venv/bin/applyforge render-latex --company X --title Y --resume-md file.md` |
| Lint | `.venv/bin/ruff check <files>` |
| Typecheck | `.venv/bin/mypy <files>` |
| Test | `.venv/bin/pytest -q tests/test_enhancements.py` |

## Security & Portal Rules
- **Never** bypass CAPTCHAs, Cloudflare/Turnstile, anti-bot gates, stealth checks, or login walls. When blocked, pause and ask the user to log in or verify in the visible browser window or provide the JD text.
- LinkedIn and Naukri remain `PREPARE_ONLY`; Indeed remains `NO_AUTOMATED_APPLY`; unknown portals remain `MANUAL_HANDOFF`.
- **Never** commit, print, or store API keys, passwords, cookies, or government IDs in project files; keep personal `profile/*.yaml` and `profile/facts/*.yaml` local and gitignored.
- Always check posting liveness (`job_check_liveness`) before tailoring or opening a browser.
