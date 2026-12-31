# ApplyForge Professional Writing Standard

**Scope:** Resumes, formal cover letters, canonical application-form answers, recruiter emails, and STAR interview prep inside `YEsh-DEV/applyforge-cli`.

---

## 1. Reference Audit Summary & MIT Attributions

ApplyForge's writing intelligence incorporates vetted practices from five **MIT-licensed** public repositories, selectively filtered through ApplyForge's FactBank, AnswerMemory, ProfileDocument, FormSchema, Policy, and SubmissionController invariants:

| Repository | License & Copyright | Adopted Into ApplyForge | Rejected & Why |
|---|---|---|---|
| `chezou/skills` (`resume-tailor`, `company-research`) | MIT (`Copyright (c) 2026 chezou`) | 3-input tailoring model, bounded research fetch caps (`<=12` / `<=30`), careers-index signal, use-the-product critique, `"not public"` gap marking, target-language matching | Unisolated web-aggregator scraping without `wrap_untrusted_content`, `SourceTier`, or `ApplicationPolicy` gates |
| `mzupan/tech-resume` | MIT (`Copyright (c) 2026 Mike Zupan`) | Advisory AI-cliché & trailing `-ing` human-voice linter (`lint_human_voice`), technical-term exemptions, rounded-trip JD keyword survival check, Skills-only must-have flagging, optional `profile/voice/` cadence matching | Hard `<40%` numeric-bullet pressure, rigid `475–750` word limits, `85%` coverage target, `"AI-detector"` framing, silent `rightIndent` margin hacking, multi-base conflicting employer timelines, casual cover-letter defaults |
| `karthikkumar27/ats-cv-tailoring` | MIT (`Copyright (c) 2026 karthikkumar27`) | `dont_claim` / `not_confirmed` provenance boundaries, mixed-date & Unicode symbol/ligature checks, widow & sparse trailing-page detection, optional honest gap sentence, LaTeX orphan/widow prevention | Unsupported ATS pass-rate stats (`10.6x`, `92%`, `2–3%`), universal `25–35` keyword warning target, `.docx`/LibreOffice primary pipeline replacing ApplyForge's LaTeX pipeline |
| `Paramchoudhary/ResumeSkills` | MIT (`Copyright (c) 2026 Resume Skills`) | Structured form-question taxonomy & length calibration, behavioral STAR separation (`"I"` vs `"we"`), 5 interview competency buckets, 3-length story variants | Forced metrics on every bullet (`"If 60%, say 50%"` / `~` guessing), multi-column/table contact layout exceptions, unguarded PII & form submission without `ApprovalSnapshot` |
| `amanattar/email-drafter` | MIT (`Copyright (c) 2026 Amanul Rahiman Shamshuddin Attar`) | 10-scenario recruiter communication library, `<60`-char subject discipline, 5-second test, single-CTA close, explicit timezone notation, 15-pattern cliché blacklist | Autonomous sending (ApplyForge enforces `auto_send=False` everywhere) |

---

## 2. Core Rules Across All Document Types

1. **Zero Fabrication & Zero Forced Metrics:** Use Google XYZ (`Accomplished [X] as measured by [Y], by doing [Z]`) *only* where verified metrics exist in `profile/facts/*.yaml`. When no verified metric exists, write a clear qualitative accomplishment and concrete technical scope—never invent, extrapolate, or approximate numbers.
2. **Preserve Titles, Dates & Ownership:** Never upgrade coursework or familiarity into professional experience, never drop verified hedges (`prototype`, `estimated`), and never alter official titles or employer dates across tailored versions.
3. **JD Honesty Over Keyword Padding:** Never add missing JD skills into Skills or bullets solely to boost match scores; report gaps plainly.
4. **Formal Business Cover Letters:** Include full letterhead, date, verified recipient/company (`Re: Application for [exact role]`), formal salutation (`Dear ...`), 250–350 words (3–4 paragraphs), `Sincerely,` + name, and no verbatim resume bullet dumps or fabricated recipient names.
5. **14-Class Form Taxonomy & Human Gates:** Enforce `max_length`, allowed `options`, format rules (`email`, `url`, `number`, `date`), non-repetition across boxes, personal `"I"` action separation in STAR answers, and explicit user confirmation on `work_authorization`, `sponsorship`, `salary_compensation`, `legal_declaration`, and `other_unknown`.
6. **Recruiter Communications (`auto_send=False`):** Draft concise, polite, natural messages across all 10 scenarios without false enthusiasm or unauthorized sending.

---

## 3. Code-Enforced vs. Agent-Instruction Matrix

| Control / Rule | Enforcement Type | Module / Location |
|---|---|---|
| Bullet provenance (`CLAIM_*`), metric/tech/GPA matching | **Code-enforced (error)** | `core/claim_provenance.py`, `core/verifier.py` |
| Unresolved placeholders (`[Company]`, `[X]`, `TBD`), empty resume | **Code-enforced (error)** | `core/ats_validation.py::validate_resume_format` |
| Casual cover-letter greeting (`Hey`, `Hi there`, `Yo`) | **Code-enforced (error)** | `core/ats_validation.py::validate_cover_letter_format` |
| Salutation/closing missing, `>500` words, `>280`-char bullets, `>2` pages | **Code-enforced (warning)** | `core/ats_validation.py` |
| Unicode ligatures, emojis/icons, zero-width chars, mixed date styles | **Code-enforced (warning)** | `core/ats_validation.py::validate_typography_and_dates` |
| Stock AI clichés, passive openers, resume pronouns, `, -ing` riders | **Code-enforced (advisory warning)** | `core/ats_validation.py::lint_human_voice` |
| Form `max_length`, allowed `options`, format (`email/url/number/date`), forbidden secrets | **Code-enforced (error / gate)** | `core/form_schema.py::validate_form_answer` |
| Sensitive form questions (`work_authorization`, `sponsorship`, `salary`, `legal_declaration`) & `unknown` | **Code-enforced (`requires_user_confirmation=True`)** | `core/form_schema.py::build_form_plan` |
| Portal policy (`PREPARE_ONLY` / `NO_AUTOMATED_APPLY`), SHA-256 single-use approval | **Code-enforced (blocking gate)** | `core/policy.py`, `core/approval.py`, `core/submission_controller.py` |
| Qualitative vs XYZ choice, non-repetition across form boxes, STAR `"I"` vs `"we"`, recruiter tone, visual review | **Agent instruction + script QA** | `skills/applyforge/SKILL.md`, `references/`, `workflows/`, `scripts/inspect_pdf.py` |
