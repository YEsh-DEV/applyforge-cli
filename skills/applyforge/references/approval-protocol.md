# Human Approval & Submission Protocol

## 1. Entry Points

- **Review & approve:** `job_review(application_id=..., proposed_answers={...}, approve=True)` or `autoapply review --job-id <id> [--answers-json <path>] [--approve]`
- **Controlled submit:** `autoapply apply --job-id <id> --site-terms-verified --answers-json <path>`

## 2. Pre-Approval Package Display

Before requesting `approve=True`, present the **complete** package to the user:
1. Employer, role title, target URL, and `evaluate_portal_policy` decision.
2. Resume PDF path, ATS readability summary, and `Claim-ID` provenance count.
3. Full cover letter text (if included).
4. Every proposed screening/form answer (`proposed_answers`) and any remaining unresolved/sensitive items.

## 3. SHA-256 `ApprovalSnapshot` (`core/approval.py`)

`review_and_approve_application(..., approve=True)` advances `DOCUMENTS_VERIFIED -> HUMAN_REVIEW -> APPLICATION_READY -> HUMAN_SUBMISSION_APPROVAL` and computes an immutable `ApprovalSnapshot` binding:
- `application_id`, `employer`, `job_title`, `job_url`, `policy_version`
- `resume_sha256` (PDF bytes)
- `cover_letter_sha256`
- `proposed_answers_sha256` (canonical sorted JSON after `assert_no_forbidden_secrets`)
- `snapshot_sha256`

Any post-approval modification to the PDF, cover letter, answers, or policy version invalidates `verify_approval_snapshot` and blocks submission.

## 4. Controlled Submission & Confirmation Evidence (`core/submission_controller.py`)

`execute_controlled_submission` runs `authorized_submission_context(job_url)` only after verifying:
1. `PortalAction.ASSISTED_FILL_ALLOWED` (never `PREPARE_ONLY` / `NO_AUTOMATED_APPLY` / `HUMAN_HANDOFF` / `STOP`).
2. Fresh passing verification report (`DOCUMENTS_VERIFIED` not older than `DOCUMENTS_GENERATED`).
3. `HUMAN_SUBMISSION_APPROVAL` state + `human_approved=True` + valid `ApprovalSnapshot`.

Post-submit state rules:
- Transition to `CONFIRMED` **only** with non-empty `confirmation_evidence` (receipt ID, confirmation banner text, or verified submission confirmation).
- If submission outcome is ambiguous or interrupted (e.g., network drop, login/CAPTCHA mid-flow), preserve `UNKNOWN` (or `FAILED`) — never assume success or spoof `CONFIRMED`.
