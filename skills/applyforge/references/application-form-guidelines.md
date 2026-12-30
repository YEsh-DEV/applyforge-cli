# Application Form Guidelines

## 1. Entry Points

- **MCP:** `job_form(application_id=..., raw_fields=[...], site_terms_verified=False)` and `job_answer_question(question=..., job_title=..., company=...)`
- **CLI:** `autoapply form --job-id <id> --fields-json <path> [--site-terms-verified]` and `autoapply qa -q "..." --title ... --company ...`

Handled deterministically by `core/workflow.py:inspect_application_form` and `core/form_schema.py:build_form_plan`.

## 2. Sanitization & Forbidden Fields

Before drafting any answer, `core/form_schema.py` strips HTML tags and control characters, checks `detect_prompt_injection`, and rejects `FORBIDDEN_FIELD_NAMES` / `_FORBIDDEN_LABEL_PATTERNS` (`ssn`, `aadhaar`, `pan`, `passport`, `national_id`, `bank_account`, `credit_card`, `cvv`, `password`, `api_key`, `access_token`).

## 3. Semantic Classification & `AnswerState`

Fields are classified into canonical `SEMANTIC_TYPES` (`full_name`, `first_name`, `last_name`, `email`, `phone`, `linkedin_url`, `graduation_year`, `professional_experience`, `work_authorization`, `visa_sponsorship`, `salary_expectation`, `notice_period`, `resume_upload`, `cover_letter`, `unknown`) with `CONFIDENCE_THRESHOLD = 0.85`.

| `AnswerState` | Meaning & Required Agent Action |
| --- | --- |
| `verified` | Matched `ProfileDocument` or approved `AnswerMemoryDocument` entry above confidence threshold |
| `sensitive` | `work_authorization`, `visa_sponsorship`, `salary_expectation` — **always** `requires_user_confirmation=True` |
| `needs_context` | Partially matched or role/employer-dependent — ask user for confirmation |
| `ambiguous` | Low confidence or select/radio option mismatch — ask user to pick exact option |
| `unknown` | No verified source in profile or answer memory — **never guess**, ask user |
| `prohibited` | Forbidden credential or government ID — refuse to answer or store |

## 4. Answer Memory Persistence (`core/answer_memory.py`)

Only after explicit user confirmation, non-secret answers may be stored in `profile/answer-memory.yaml`. Sensitive or prohibited fields must never be auto-approved without user input.
