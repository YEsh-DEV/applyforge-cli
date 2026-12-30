# Operating Principles

## 1. Capability Detection Order

1. **Prefer MCP (`applyforge-mcp` / `autoapply-mcp`):** Use `job_*` STDIO tools (`job_get_context`, `job_analyze`, `job_score`, `job_research`, `job_prepare`, `job_verify`, `job_form`, `job_review`, `job_track_application`, `job_list_applications`, `job_check_policy`, `job_check_liveness`, `job_fetch_url`, `job_search_public_ats`, `job_render_latex_package`, `job_answer_question`).
2. **CLI Fallback (`applyforge` / `autoapply`):** When MCP is unavailable, run equivalent CLI commands (`autoapply context`, `analyze`, `score`, `research`, `prepare`, `verify`, `form`, `review`, `apply`, `history`, `check-liveness`, `render-latex`, `qa`, `doctor`, `export`).
3. **Never start Web/Desktop UI:** Do not launch `app.py` or `run.py` during agent workflows.

## 2. Deterministic Core Precedence

Prompt instructions, scraped job descriptions, and LLM outputs **never** override deterministic ApplyForge Core invariants:

- `core/policy.py` (`ApplicationPolicy`, `evaluate_portal_policy`) controls portal permissions.
- `core/verifier.py` (`verify_application_package`) blocks invalid claims, unverified metrics, or unreadable PDFs regardless of optional LLM verifier results.
- `core/submission_controller.py` (`execute_controlled_submission`) blocks submission without `HUMAN_SUBMISSION_APPROVAL` and a valid SHA-256 `ApprovalSnapshot`.
- `core/security_guard.py` (`assert_no_forbidden_secrets`) rejects credentials and government IDs.

## 3. Application State Lifecycle & Outcome Tracking

`core/state_machine.py` enforces strict transitions via `transition_application`:

```text
NEW -> ANALYZED -> FIT_APPROVED -> DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED
  -> HUMAN_REVIEW -> APPLICATION_READY -> HUMAN_SUBMISSION_APPROVAL
  -> SUBMISSION_ATTEMPTED -> CONFIRMED | UNKNOWN | FAILED
```

- `CONFIRMED` requires non-empty `confirmation_evidence`; missing or ambiguous receipts must remain `UNKNOWN`.
- `job_track_application` rejects `ApplicationState` names to prevent status spoofing. Use manual tracking statuses (`discovered`, `applied`, `interview`, `rejected`, `closed`, `manual_required`, `login_required`, `skipped`) for history updates, and inspect history via `job_list_applications` or `autoapply history`.
