# Cover Letter Guidelines

## 1. Grounded Authoring Principles

- **Verified facts only:** Every claimed accomplishment, metric, project, or technology in the cover letter must map to approved `profile/facts/*.yaml` claims and `profile/profile.yaml`.
- **Source-tiered employer context:** Reference company products, mission, or engineering practices only from `SourceTier.OFFICIAL` or `SourceTier.INDEPENDENT` claims in `CompanyResearchReport` (`core/researcher.py`). Never cite `employee_opinion` or `unverified` claims as settled company facts.
- **No gap masking:** Do not claim required years or skills absent from the candidate FactBank.

## 2. Formal Business Structure & Generation Paths

Keep every formal cover letter **<= 1 page** (~250–350 words across 3–4 tight paragraphs):

1. **Formal Letterhead & Header Block** (handled cleanly by `templates/latex/cover_letter_*.tex.j2`): Candidate full name, verified email, phone, location, and public profile/GitHub links.
2. **Date & Recipient Block:** Submission date, recipient name/title (when verified — otherwise `"Hiring Team"` / `"Hiring Manager"`), exact company name, and clear `Re: Application for <Role Title>` subject line.
3. **Formal Salutation:** `"Dear Hiring Manager,"` (or `"Dear <Verified Name>,"` — avoid casual greetings or `"To Whom It May Concern"` when a role/team is known).
4. **Body Paragraphs:**
   - **Opening:** Target role, company, verified academic/career standing, and core alignment.
   - **Evidence (1–2 paragraphs):** 2–3 concrete verified accomplishments (`CLAIM_*`) connecting measurable outcomes (`[X]` via `[Y]` using `[Z]`) directly to the JD's top requirements.
   - **Closing:** Specific employer-aligned contribution grounded in official research, availability/readiness, and a polite call to action.
5. **Formal Sign-Off:** `"Sincerely,"` followed by the candidate's full legal name matching the resume and form.

Generation paths:

- **Agent brain + LaTeX (preferred):** Pass `cover_letter_text` into `job_prepare` (`autoapply prepare --cover-letter-file ...`) or `job_render_latex_package` (`autoapply render-latex --cover-letter-file ...`).
- **Offline KB template fallback (`core/cover_letter_assembler.py`):** `assemble_cover_letter` builds a 0-API-call draft from scored KB entries when offline assembly is requested.

## 3. Integrity & Approval Binding

- `core/verifier.py` checks cover letter claims, metrics, and consistency alongside the resume.
- `core/approval.py` hashes `cover_letter_text` (`cover_letter_sha256`) into the `ApprovalSnapshot`; any post-approval edit invalidates submission until re-reviewed.
