# Application Answer Taxonomy & Grounding Rules

Canonical 14-class classification and answering rules aligned with `core/form_schema.py` (`ANSWER_TAXONOMY_CATEGORIES`, `validate_form_answer`, `build_form_plan`) and `skills/applyforge/workflows/answer-application-questions.md`.

---

## 1. The 14 Question Classes (`taxonomy_category`)

| # | Category (`taxonomy_category`) | Typical Portal Labels | Default Grounding Source & Gate |
| --- | --- | --- | --- |
| 1 | `personal_identity` | Full/first/last name, email, phone, address | `ProfileDocument.personal` (`verified`) |
| 2 | `education` | University, degree, branch, CGPA/GPA, grad year, backlogs | `ProfileDocument.education` + `education.yaml` (`backlogs` / exact grad date confirm per cycle) |
| 3 | `experience` | Current/past employers, years of exp, notice period | `experience.yaml` (`never` enter supervisor personal names; distinguish internship vs full-time) |
| 4 | `technical_skills` | Primary/secondary skills, preferred language, ratings | `skills.yaml` (`verified` only; compact/full formatting per char limit) |
| 5 | `project_description` | Describe a project, technical challenge | `projects.yaml` (`CLAIM_*` provenance; never repeat exact same story across adjacent boxes) |
| 6 | `why_this_company` | Why join us / why `[Company]`? | `CompanyResearchReport` (`OFFICIAL`/`INDEPENDENT`) + aligned `FACT_*` |
| 7 | `why_this_role` | Why this internship / role? | JD core responsibilities + matching `FACT_*` outcomes |
| 8 | `behavioral_situational` | Tell me about a time / conflict / ownership | STAR (`Situation`, `Task`, `Action`, `Result`) separating personal `"I"` from team `"we"` |
| 9 | `portfolio` | GitHub, LinkedIn, website, work samples | `ProfileDocument.personal` URLs (list/URL format, no prose padding) |
| 10 | `work_authorization` | Authorized to work in `[Country]`? | **SENSITIVE** — `requires_user_confirmation=True` always |
| 11 | `sponsorship` | Need visa/immigration sponsorship now/future? | **SENSITIVE** — `requires_user_confirmation=True` always |
| 12 | `salary_compensation` | Expected CTC, desired salary, stipend | **SENSITIVE** — `requires_user_confirmation=True` always |
| 13 | `legal_declaration` | Non-compete, sanctions, govt employee, EEO, ack | **SENSITIVE** — `requires_user_confirmation=True` always |
| 14 | `other_unknown` | Novel or ambiguous custom questions | `UNKNOWN` — never guess; ask user explicitly |

---

## 2. Eight Mandatory Answer Rules

Every drafted answer must:
1. **Answer the exact question asked** (do not pivot off-topic or dodge dropdown options).
2. **Use verified `ProfileDocument` / `FactBank` / `AnswerMemoryDocument` evidence** with zero invented metrics, titles, years, or eligibility.
3. **Obey `max_length` and allowed enum `options`** (enforced in code by `validate_form_answer`).
4. **Stay role-specific without parroting JD wording.**
5. **Match natural length calibration:** single-line (`1` sentence), short input (`2–4` sentences), long essay (`100–250` words), behavioral STAR (`150–250` words condensed without shouting labels), portfolio (`URL/list`).
6. **Vary examples across sibling fields** (do not paste the same PayCore paragraph into 3 consecutive boxes).
7. **Preserve the candidate's own direct, factual voice** (no generic `"I am passionate team player"` fluff).
8. **Record internal `evidence_refs` (`CLAIM_*` / `profile` / `answer_memory`), `confidence`, and `state`.**

---

## 3. Code-Enforced vs. Agent-Level Checks

- **Enforced in code (`core/form_schema.py`):**
  - Sanitization & prompt-injection quarantine (`detect_prompt_injection`)
  - Forbidden fields & secret rejection (`FORBIDDEN_FIELD_NAMES`, `assert_no_forbidden_secrets`)
  - `max_length`, allowed `options`, and `expected_format` (`email`, `url`, `number`, `date`) validation (`validate_form_answer`)
  - Mandatory `requires_user_confirmation=True` on `work_authorization`, `sponsorship`, `salary_compensation`, `legal_declaration`, low-confidence, and `unknown` fields.
- **Agent judgment:** Non-repetition across boxes, STAR personal-action separation, voice tone, and concise wording.
