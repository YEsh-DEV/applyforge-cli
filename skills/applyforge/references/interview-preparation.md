# Interview Preparation

## 1. Authorized Inputs

Ground every interview preparation brief in verified local records:
- **Candidate FactBank & Profile:** `job_get_context` (`autoapply context`), `profile/profile.yaml`, and approved claims (`verified: true`) in `profile/facts/*.yaml`.
- **Employer Intelligence:** Stored `CompanyResearchReport` from `job_research` (`autoapply research`).
- **Role Analysis:** Required vs preferred skills and Fit Gate breakdown (`job_score` / `autoapply score`).

## 2. Building the Prep Brief

1. **Company & Domain Context:** Summarize products, tech stack, and engineering culture citing only `SourceTier.OFFICIAL` and `SourceTier.INDEPENDENT` claims with URLs and dates. Clearly mark any `employee_opinion` context (e.g., Glassdoor/Blind interview-format notes) as unverified anecdotal signal.
2. **Claim-Backed STAR Stories:** Map the JD's top 3–5 required competencies to concrete `CLAIM_*` accomplishments (`Situation`, `Task`, `Action`, `Result`) using only verified metrics, dates, and technologies from `profile/facts/*.yaml`.
3. **Honest Gap Mitigation:** For every item in `confirmed_failures` or missing required/preferred skills identified during Fit Gate, prepare truthful framing (adjacent verified projects, ramp-up plan, or explicit scope boundaries) without exaggerating production experience.
4. **Technical & Role Questions:** Generate architecture, debugging, and domain questions anchored to the company's official stack and the candidate's verified projects, plus 3 thoughtful questions for the interviewer grounded in `official`/`independent` company research.

## 3. Tracking Interview Stages

Record stage progression via `job_track_application(application_id=..., status="interview", notes="...")` and review active pipelines with `job_list_applications` or `autoapply history --status interview`.
