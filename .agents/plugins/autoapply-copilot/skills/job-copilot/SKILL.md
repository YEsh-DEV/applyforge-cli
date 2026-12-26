---
name: job-copilot
description: >-
  CLI-first job search, posting liveness check, LaTeX resume and cover letter
  tailoring, and human-in-the-loop application workflow driven by AGY as the main brain.
---

# Job Copilot Runbook (AGY Brain Mode)

Use this workflow whenever the user asks to search jobs, inspect a job link, tailor a LaTeX resume/cover letter, or apply to a role from the CLI.

## 1. Load Candidate Context
- Call `job_get_context` (or `.venv/bin/autoapply context`) to inspect the user's profile, screening answers, and experience notes.
- Never invent companies, metrics, dates, or credentials missing from the context.

## 2. Discover & Verify Posting Liveness
- **Public ATS boards (fastest, zero blocks):** Call `job_search_public_ats` for Greenhouse, Lever, and Ashby boards.
- **Single URL:** Call `job_check_liveness` first. If `closed`, record it via `job_track_application` (`status="closed"`) and stop.
- **Read JD cleanly:** Try `job_fetch_url` or `firecrawl_scrape`.
- **When a portal blocks access or requires login (LinkedIn, Naukri, Internshala, Cloudflare/CAPTCHA):**
  - Do **not** attempt to evade anti-bot checks or solve/bypass CAPTCHAs.
  - Open the URL with `playwright` (`browser_navigate`) in a visible browser window and ask the user to log in (e.g., with their secondary account) or solve the verification challenge, OR paste the JD text.

## 3. Tailor LaTeX Resume & Cover Letter (AGY Brain)
- Analyze the JD requirements against `experience_notes` from `job_get_context`.
- Write a crisp 1-page tailored Markdown resume (`# Name`, `## Summary`, `## Experience`, `## Skills`, `## Education`, `## Projects`, `## Certifications`) and a concise 3-paragraph cover letter body.
- Call `job_render_latex_package` (or `.venv/bin/autoapply render-latex`) to generate `.tex` and compiled `.pdf` files for both the resume and cover letter.
- For batch/bulk runs across many postings, use `job_tailor_with_api` (NVIDIA -> Gemini fallback).

## 4. Assist Application & Track
- Use `job_answer_question` (and `profile.screening_answers`) for form fields.
- If filling forms via `playwright` MCP, pause before final submission for user confirmation (or when login/CAPTCHA appears).
- Record the outcome (`applied`, `manual_required`, `login_required`, `closed`, `skipped`) via `job_track_application`.
