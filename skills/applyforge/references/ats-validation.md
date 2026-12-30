# ATS Validation & Offline Verification

## 1. Entry Points

- **MCP:** `job_verify(application_id=..., resume_markdown=..., cover_letter_text=...)`
- **CLI:** `autoapply verify --job-id <id> --resume-md <path>`

Runs `core/workflow.py:verify_application` -> `core/verifier.py:verify_application_package`.

## 2. Deterministic Verification Checks (`deterministic_passed`)

All deterministic checks run offline without external LLM calls and emit `VerificationIssue(severity, category, message, detail)`:

1. **Claim (`claim`):** Every bullet references approved FactBank `CLAIM_*` IDs; no unverified claims.
2. **Metric (`metric`):** Every percentage, currency figure, multiplier (`2x`), scale suffix (`100K+`), or unit metric (`ms`, `rps`, `users`) appears in the supporting FactBank claim/evidence.
3. **Technology (`technology`):** Normalized tech terms and aliases (`k8s` -> `kubernetes`, `postgres` -> `postgresql`) must appear in the FactBank.
4. **Education (`education`):** Degree level (`doctorate`, `master`, `bachelor`, `associate`), graduation year, and GPA/CGPA must match `ProfileDocument.education` and FactBank.
5. **Consistency (`consistency`):** Dates, employers, contact info, and proposed answers must align across resume, cover letter, profile, and answer memory.
6. **ATS PDF Readability (`ats_pdf`):** `core/ats_validation.py:validate_pdf_ats_readability` inspects the rendered PDF with `PyPDF2`:
   - Rejects empty, encrypted, 0-page, or image-only PDFs (`char_count == 0`).
   - Rejects excessive replacement/PUA/control characters (`> 5%`) or unmapped font glyphs (`(cid:N)`).
   - Warns if `page_count > 2` or `char_count < 30`.

## 3. Precedence & State Gate

- Optional `OptionalLLMVerifier` may flag additional issues, but **cannot override** a deterministic failure (`deterministic_passed=False` always yields `passed=False`).
- `DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED` only occurs when `report.passed` is `True`.
- Re-running `prepare` after verification marks verification stale until `job_verify` passes again (`core/submission_controller.py`).
