# Resume Engineering

## 1. Entry Points

- **Workflow step (preferred):** `job_prepare(application_id=..., resume_markdown=..., cover_letter_text=..., template="classic")` or `autoapply prepare --job-id <id> --resume-md <path> [--cover-letter-file <path>] [--template classic]`.
- **Standalone LaTeX render:** `job_render_latex_package` or `autoapply render-latex --company ... --title ... --resume-md ...`.
- **Bulk/batch API fallback only:** `job_tailor_with_api` (used only when explicitly running bulk tailoring with `NVIDIA_API_KEY` / `GEMINI_API_KEY`).

Supported templates (`core/latex_compiler.py:AVAILABLE_TEMPLATES`): `classic`, `modern`, `academic`, `minimal`.

## 2. Tailoring & Formatting Standards

1. **Authorized FactBank only:** Every bullet, technology, date, role title, employer, and metric must trace to verified `profile/facts/*.yaml` entries and `profile/profile.yaml`. See [fact-provenance.md](fact-provenance.md).
2. **XYZ bullet discipline:** Write bullets in concrete `"Accomplished [X] as measured by [Y], by doing [Z]"` form (lead with verified impact or concrete scope, keep each bullet to **<= 2 lines**, bold key metrics sparingly, never invent numbers for unmeasured work).
3. **Preserve honest gaps:** Do not add unverified JD keywords or uncalibrated claims into Skills or Experience bullets to game keyword matching.
4. **Section order & ATS-clean LaTeX layout:**
   - Single-column layout, **1 page target** for students/early-career candidates (hard warning above 2 pages in `core/ats_validation.py`).
   - Standard headings: `# Full Name`, `## Summary`, `## Education`, `## Technical Skills`, `## Projects`, `## Experience`, `## Achievements` / `## Certifications`. (For early-career / university SWE roles, place **Education** and strongest matching **Projects** near the top.)
   - Include only verified CS coursework and skills the candidate can defend technically; verify rendered links and spacing (e.g., avoid run-together badge/link text like `DockerGitHub`) before export.

## 3. Provenance Bundle & Hashing

When `facts_dir` has populated facts, `core/workflow.py:prepare_application_package` calls `render_verified_package` (`core/claim_provenance.py`), writing:

- Tailored `.md`, `.tex`, and `.pdf` artifacts under `profile/resumes/`.
- Sibling `<slug>.bundle.json` containing `TailoredDocumentBundle` (`bullets`, `claim_refs_used`, `fact_ids_used`, `resume_sha256`, `cover_letter_sha256`).
- Workflow transition `FIT_APPROVED -> DOCUMENTS_GENERATED`.
