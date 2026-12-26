# JobApplying Copilot (CLI-First)

## Role & Mode
- Operate strictly from the CLI (`autoapply`, `autoapply-mcp`, `playwright` MCP, `firecrawl` MCP). Never start the Flask/Electron UI (`app.py`, `run.py`).
- AGY is the primary reasoning brain: read user context via `job_get_context`, tailor resumes and cover letters in Markdown/LaTeX directly, and render `.tex` + `.pdf` via `job_render_latex_package` (or `autoapply render-latex`). Use external APIs (`NVIDIA_API_KEY` -> `GEMINI_API_KEY`) only for bulk/batch commands.

## Package Manager & Commands
Use **uv** with `.venv/bin/python`:

| Task | Command |
|------|---------|
| Diagnostics | `.venv/bin/autoapply doctor` |
| Render LaTeX | `.venv/bin/autoapply render-latex --company X --title Y --resume-md file.md` |
| Lint | `.venv/bin/ruff check <files>` |
| Typecheck | `.venv/bin/mypy <files>` |
| Test | `.venv/bin/pytest -q tests/test_enhancements.py` |

## Security & Portal Rules
- **Never** bypass CAPTCHAs, Cloudflare/Turnstile, anti-bot gates, or login walls. When blocked, pause and ask the user to log in or verify in the visible browser window (e.g. using their secondary account) or provide the JD text.
- **Never** commit, print, or store API keys in project files; use env vars or OS keyring.
- Always check posting liveness (`job_check_liveness`) before tailoring or opening a browser.
