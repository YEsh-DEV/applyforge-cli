# Troubleshooting

## 1. Quick Diagnostics

Run `autoapply doctor` (or `autoapply doctor --verify-keys` when testing bulk LLM keys) and inspect state with `autoapply context` and `autoapply history`.

## 2. Common Issues & Exact Fixes

| Symptom | Cause | Resolution |
| --- | --- | --- |
| `applyforge-mcp` / `autoapply-mcp` not found | Package entry point not on `PATH` or wrong venv | Reinstall in `.venv` (`uv sync` / `pip install -e .`) or point MCP config to the exact binary; fall back to `applyforge` / `autoapply` CLI |
| `render_latex_package` falls back or fails PDF | `pdflatex` / TeX Live missing or malformed Markdown headings | Check `autoapply doctor`; ensure `# Name` and `## Section` headings; fallback ReportLab renderer runs automatically when configured |
| `verify` fails with `claim` or `metric` error | Tailored bullet references unverified fact or invented number/tech | Verify `profile/facts/*.yaml` has `verified: true` + non-empty `evidence`, or remove ungrounded metric/tech from resume Markdown |
| `verify` fails `ats_pdf` (`char_count == 0` or `CID` glyphs) | Encrypted, image-only, or broken-font PDF | Re-render via `job_prepare` / `job_render_latex_package` using built-in templates (`classic`, `modern`, `academic`, `minimal`) |
| `Verification stale` during `apply` | `prepare` regenerated PDF after last `verify` | Run `job_verify` (`autoapply verify`) again, then re-run `job_review --approve` |
| `Approval snapshot mismatch` | PDF, cover letter, or answers edited after `job_review --approve` | Present updated package to user and re-run `job_review --approve` |
| Portal blocked (`PREPARE_ONLY`, `NO_AUTOMATED_APPLY`, `HUMAN_HANDOFF`, `STOP`) | LinkedIn/Naukri/Indeed policy, missing `site_terms_verified`, CAPTCHA, MFA, or HTTP 403 | Never bypass; hand off PDF + `CanonicalFormPlan` to the user in a visible browser |
| Submission ends in `UNKNOWN` | Timeout, mid-submit redirect, or missing confirmation banner | Check email/portal manually; update manual history via `job_track_application` only after verifying real receipt |
