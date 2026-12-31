# Cover Letter Guidelines

## 1. Grounded Authoring Principles

- **Verified facts only:** Every claimed accomplishment, metric, project, degree, or technology in the cover letter must trace cleanly to approved `profile/facts/*.yaml` claims and `profile/profile.yaml`.
- **Source-tiered employer research first:** Before writing company-specific motivation, run `job_research` (`core/researcher.py`) and cite only `SourceTier.OFFICIAL` or `SourceTier.INDEPENDENT` claims with real dates/URLs. Never invent recipient names, team details, or company milestones.
- **No verbatim resume duplication:** Translate your strongest matching FactBank accomplishments into brief narrative problem/decision/outcome proof—do not copy resume bullet strings word-for-word.
- **No gap masking:** Never claim required years, credentials, or tools absent from `FactBank`. If there is a minor gap with strong adjacent work, address it concisely and honestly in one sentence.

---

## 2. Formal Business-Letter Standard (Default)

Preserve ApplyForge's formal business-letter layout (`templates/latex/cover_letter_{classic,modern,academic,minimal}.tex.j2`), matching typography and contact header with the companion resume.

Required elements:
1. **Candidate contact header:** Full name, verified email, phone, location, and public profile/GitHub links.
2. **Date:** Current formatted date.
3. **Recipient & company block (when known):** Verified recipient name/title (never invent a name), company name, address if available, and **`Re: Application for [exact role]`**.
4. **Formal salutation:** `Dear [Verified Name],` or `Dear Hiring Manager,`. (Never start with casual greetings like `Hey`, `Hi there`, or `Yo` — rejected by `validate_cover_letter_format`.)
5. **Opening paragraph:** State the exact target role and a concrete company/problem observation backed by `OFFICIAL` / `INDEPENDENT` research. Ban cliché openers (`"I am writing to apply for..."`, `"I am thrilled/excited to apply"`).
6. **Evidence body (1–2 paragraphs):** Connect 1–2 verified `CLAIM_*` outcomes (plus concrete problem -> decision -> result narrative) directly to the JD's top technical priorities. Avoid copying bullets verbatim.
7. **Closing paragraph & formal sign-off:** Brief statement of readiness/value, single polite next-step close (ban `"Please find my resume attached"` / `"at your convenience"`), `Sincerely,` (or `Best regards,`), and candidate full name.

Defaults:
- **1 page maximum** (~**250–350 words** target across **3–4 coherent paragraphs**; `core/ats_validation.py` warns above 500 words).
- Match candidate standing preferences (`profile/voice/` tone when provided) without copying unrelated private sample text.

---

## 3. Generation Paths & Approval Binding

- **Agent brain + LaTeX (preferred):** Pass `cover_letter_text` into `job_prepare` (`applyforge prepare --cover-letter-file ...`) or `job_render_latex_package` (`applyforge render-latex --cover-letter-file ...`). Note the Jinja2 templates render `date`, `recipient_name`, `company`, `job_title` (`Re: Application for ...`), `paragraphs`, and `closing`.
- **Integrity & approval binding:** `core/verifier.py` runs `validate_cover_letter_format`, `validate_typography_and_dates`, `lint_human_voice`, and claim/tech/consistency checks. `core/approval.py` binds `cover_letter_sha256` into the single-use `ApprovalSnapshot`.
