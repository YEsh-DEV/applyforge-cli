# Cover Letter Guidelines

## 1. Grounded Authoring Principles

- **Verified facts only:** Every claimed accomplishment, metric, project, or technology in the cover letter must map to approved `profile/facts/*.yaml` claims and `profile/profile.yaml`.
- **Source-tiered employer context:** Reference company products, mission, or engineering practices only from `SourceTier.OFFICIAL` or `SourceTier.INDEPENDENT` claims in `CompanyResearchReport` (`core/researcher.py`). Never cite `employee_opinion` or `unverified` claims as settled company facts.
- **No gap masking:** Do not claim required years or skills absent from the candidate FactBank.

## 2. Structure & Generation Paths

Keep the cover letter body concise (3 focused paragraphs):

1. **Opening:** Target role, company, and verified core domain alignment.
2. **Evidence:** 1–2 concrete verified accomplishments (`CLAIM_*`) tailored to the JD's top requirements.
3. **Closing:** Specific employer-aligned contribution and polite call to action.

Generation paths:

- **Agent brain + LaTeX (preferred):** Pass `cover_letter_text` into `job_prepare` (`autoapply prepare --cover-letter-file ...`) or `job_render_latex_package` (`autoapply render-latex --cover-letter-file ...`).
- **Offline KB template fallback (`core/cover_letter_assembler.py`):** `assemble_cover_letter` builds a 0-API-call draft from scored KB entries when offline assembly is requested.

## 3. Integrity & Approval Binding

- `core/verifier.py` checks cover letter claims, metrics, and consistency alongside the resume.
- `core/approval.py` hashes `cover_letter_text` (`cover_letter_sha256`) into the `ApprovalSnapshot`; any post-approval edit invalidates submission until re-reviewed.
