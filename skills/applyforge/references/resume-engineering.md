# Resume Engineering

## 1. Entry Points

- **Workflow step (preferred):** `job_prepare(application_id=..., resume_markdown=..., cover_letter_text=..., template="classic")` or `applyforge prepare --job-id <id> --resume-md <path> [--cover-letter-file <path>] [--template classic]`.
- **Standalone LaTeX render:** `job_render_latex_package` or `applyforge render-latex --company ... --title ... --resume-md ...`.
- **Bulk/batch API fallback only:** `job_tailor_with_api` (used only when explicitly running bulk tailoring with `NVIDIA_API_KEY` / `GEMINI_API_KEY`).

Supported templates (`core/latex_compiler.py:AVAILABLE_TEMPLATES`): `classic`, `modern`, `academic`, `minimal`.

---

## 2. Core Tailoring & Formatting Rules

1. **Authorized FactBank only:** Every bullet, technology, date, role title, employer, and metric must trace to verified `profile/facts/*.yaml` entries and `profile/profile.yaml`. See [fact-provenance.md](fact-provenance.md).
2. **Truthful matching without fabrication:**
   - Match the resume strictly to the actual job description.
   - Never upgrade familiarity/coursework/personal exploration into professional experience.
   - Never change ownership scope, official role titles, employer names, or dates.
   - Never add a JD keyword into Skills or bullets simply to boost keyword matching (`must`-haves absent from FactBank must be surfaced honestly as gaps).
   - Never use `don't claim` / `not_confirmed` material even if the JD demands it.
   - Never drop verified hedges (`estimated`, `personal project`, `prototype`, `[expected completion: Mon YYYY]`) to make a claim sound stronger.
3. **XYZ bullet discipline (non-fabricating):**
   - Prefer `"Accomplished [X] as measured by [Y], by doing [Z]"` when verified metrics exist in `profile/facts/*.yaml`.
   - **NEVER** force, invent, round upward, or estimate missing numbers (`~X%` guesses are prohibited). If no verified numeric metric exists in the FactBank, write a truthful qualitative accomplishment and concrete scope instead.
   - Front-load the action/outcome in the first 5–8 words; open with strong accurate verbs; avoid passive/bystander openers (`Assisted`, `Helped`, `Responsible for`, `Worked on`) and first-person pronouns (`I`, `me`, `my`, `we`, `our`).
   - Keep bullets concise (`<= 2` lines / `<= 280` chars) and avoid trailing `, -ing` filler clauses (`", ensuring..."`, `", showcasing..."`).
4. **Reverse-chronological ATS-clean single-column layout:**
   - Single-column reading order; **no tables, text boxes, sidebars, icons, photos, or decorative emojis**.
   - Use standard headings (`Education`, `Technical Skills`, `Experience`, `Projects`, `Certifications`, `Achievements`, `Summary`/`Profile`).
   - Maintain **consistent date formatting** across all sections (e.g., `Mon YYYY - Mon YYYY`), uniform typography, margins, and spacing (`validate_typography_and_dates` enforces this in code).
   - Pair long form + acronym at least once when the JD uses both (e.g., `Amazon Web Services (AWS)`).
   - Avoid separate `"Tech stack:"` sub-lines stacked inside Experience entries unless clean; place verifiable skills in context inside bullets and in the curated Skills section.

---

## 3. Supported Candidate Profiles

Select structure from `templates/resume-profile-presets.md` to fit career stage while honoring the candidate's standing preferences (`profile/profile.yaml`):

| Profile Type | Section Order | Length Target |
|---|---|---|
| **Student / Intern / New Grad** | Education (+ Relevant Coursework) -> Technical Skills -> Projects -> Experience -> Achievements/Certifications | 1 page |
| **Early-Career (1–5 yrs)** | Summary -> Experience -> Projects -> Technical Skills -> Education | 1 page |
| **Experienced (5+ yrs)** | Summary -> Experience -> Technical Skills -> Education / Certifications | 1–2 pages (max 2) |
| **Technical Specialist** | Summary -> Core Systems / Architecture Impact -> Experience -> Publications/Patents/OSS -> Technical Skills -> Education | 1–2 pages |
| **Management / Leadership** | Summary -> Leadership Scope & Org Outcomes -> Experience -> Technical Foundation -> Education | 1–2 pages |

---

## 4. Provenance Bundle & Verification Loop

When `facts_dir` has populated facts, `core/workflow.py:prepare_application_package` calls `render_verified_package` (`core/claim_provenance.py`), writing:

- Tailored `.md`, `.tex`, and `.pdf` artifacts under `profile/resumes/` (with POSIX `0600` permissions on POSIX hosts).
- Sibling `<slug>.bundle.json` containing `TailoredDocumentBundle` (`bullets`, `claim_refs`, `resume_sha256`, `cover_letter_sha256`).
- Always follow with `job_verify` (`verify_application_package`) and visual page inspection ([ats-validation.md](ats-validation.md)).

*(MIT practices selectively adapted without forced metrics or arbitrary percentage targets: `mzupan/tech-resume`, `karthikkumar27/ats-cv-tailoring`, `chezou/skills`.)*
