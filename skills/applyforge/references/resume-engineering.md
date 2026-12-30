# Resume Engineering

## 1. Entry Points

- **Workflow step (preferred):** `job_prepare(application_id=..., resume_markdown=..., cover_letter_text=..., template="classic")` or `autoapply prepare --job-id <id> --resume-md <path> [--cover-letter-file <path>] [--template classic]`.
- **Standalone LaTeX render:** `job_render_latex_package` or `autoapply render-latex --company ... --title ... --resume-md ...`.
- **Bulk/batch API fallback only:** `job_tailor_with_api` (used only when explicitly running bulk tailoring with `NVIDIA_API_KEY` / `GEMINI_API_KEY`).

Supported templates (`core/latex_compiler.py:AVAILABLE_TEMPLATES`): `classic`, `modern`, `academic`, `minimal`.

## 2. Tailoring Rules

1. **Authorized FactBank only:** Every bullet, technology, date, role title, employer, and metric must trace to verified `profile/facts/*.yaml` entries and `profile/profile.yaml`. See [fact-provenance.md](fact-provenance.md).
2. **Preserve honest gaps:** Do not add unverified JD keywords into Skills or Experience bullets to game keyword matching.
3. **ATS-clean Markdown structure:** Use clean top-level headings:
   `# Full Name`, `## Summary`, `## Experience`, `## Skills`, `## Education`, `## Projects`, `## Certifications`.
4. **Concise 1–2 page target:** Keep bullets impact-focused and crisp; `core/ats_validation.py` warns if the compiled PDF exceeds 2 pages.

## 3. Provenance Bundle & Hashing

When `facts_dir` has populated facts, `core/workflow.py:prepare_application_package` calls `render_verified_package` (`core/claim_provenance.py`), writing:

- Tailored `.md`, `.tex`, and `.pdf` artifacts under `profile/resumes/`.
- Sibling `<slug>.bundle.json` containing `TailoredDocumentBundle` (`bullets`, `claim_refs_used`, `fact_ids_used`, `resume_sha256`, `cover_letter_sha256`).
- Workflow transition `FIT_APPROVED -> DOCUMENTS_GENERATED`.
