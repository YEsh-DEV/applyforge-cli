"""Central application submission boundary enforcing policy, state, and approvals."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from core.approval import ApprovalSnapshot
from core.contracts import VerificationReport
from core.policy import (
    ApplicationPolicy,
    PortalAction,
    evaluate_portal_policy,
    validate_submission_permission,
)
from core.state_machine import ApplicationState, transition_application

if TYPE_CHECKING:
    from db.database import Database


class SubmissionAttemptResult(BaseModel):
    """Outcome of a policy-gated application submission attempt."""

    permitted: bool
    submitted: bool
    final_state: ApplicationState
    policy_action: PortalAction
    reason: str
    confirmation_evidence: str | None = None


def execute_controlled_submission(
    *,
    db: Database,
    application_id: int,
    employer: str,
    job_title: str,
    job_url: str,
    platform: str | None,
    resume_bytes: bytes,
    cover_letter_text: str,
    proposed_answers: dict[str, Any],
    snapshot: ApprovalSnapshot | None,
    human_approved: bool,
    submit_fn: Callable[[], tuple[bool, str]],
    verification_report: VerificationReport | None = None,
    site_terms_verified: bool = False,
    captcha_detected: bool = False,
    mfa_or_oauth_required: bool = False,
    waf_or_http403: bool = False,
    policy: ApplicationPolicy | None = None,
    actor: str = "user",
) -> SubmissionAttemptResult:
    """Enforce portal policy, state, package verification, and SHA-256 approval before submit."""
    current_raw = db.get_workflow_state(application_id)
    if current_raw is None:
        raise KeyError(f"Application {application_id} not found")
    current_state = ApplicationState(current_raw)

    # 1. Portal permission check
    decision = evaluate_portal_policy(
        job_url,
        platform,
        captcha_detected=captcha_detected,
        mfa_or_oauth_required=mfa_or_oauth_required,
        waf_or_http403=waf_or_http403,
        site_terms_verified=site_terms_verified,
        policy=policy,
    )
    if decision.action != PortalAction.ASSISTED_FILL_ALLOWED:
        return SubmissionAttemptResult(
            permitted=False,
            submitted=False,
            final_state=current_state,
            policy_action=decision.action,
            reason=decision.reason,
        )

    # 2. Application-specific human authorization check
    if not human_approved:
        return SubmissionAttemptResult(
            permitted=False,
            submitted=False,
            final_state=current_state,
            policy_action=decision.action,
            reason="Explicit application-specific human authorization is required",
        )

    # 3. State-machine readiness check
    if current_state != ApplicationState.HUMAN_SUBMISSION_APPROVAL:
        return SubmissionAttemptResult(
            permitted=False,
            submitted=False,
            final_state=current_state,
            policy_action=decision.action,
            reason=(
                f"Invalid workflow state '{current_state.value}'; "
                f"expected '{ApplicationState.HUMAN_SUBMISSION_APPROVAL.value}'"
            ),
        )

    # 4. Document verification package check
    if verification_report is not None and not verification_report.passed:
        return SubmissionAttemptResult(
            permitted=False,
            submitted=False,
            final_state=current_state,
            policy_action=decision.action,
            reason=f"Verification failed: {verification_report.summary or 'unverified package'}",
        )

    # 5. SHA-256 approval snapshot check + single-use replay guard
    snap_ok, snap_reason = validate_submission_permission(
        decision,
        snapshot,
        application_id=application_id,
        employer=employer,
        job_title=job_title,
        job_url=job_url,
        resume_bytes=resume_bytes,
        cover_letter_text=cover_letter_text,
        proposed_answers=proposed_answers,
        policy=policy,
    )
    if not snap_ok:
        return SubmissionAttemptResult(
            permitted=False,
            submitted=False,
            final_state=current_state,
            policy_action=decision.action,
            reason=snap_reason,
        )

    assert snapshot is not None
    replayed, replay_reason = db.is_snapshot_consumed_or_revoked(snapshot.snapshot_sha256)
    if replayed:
        return SubmissionAttemptResult(
            permitted=False,
            submitted=False,
            final_state=current_state,
            policy_action=decision.action,
            reason=replay_reason,
        )

    # 6. Mark single-use snapshot consumed & record SUBMISSION_ATTEMPTED before external callback
    db.mark_approval_snapshot_consumed(snapshot.snapshot_sha256)
    transition_application(
        db,
        application_id,
        ApplicationState.SUBMISSION_ATTEMPTED,
        actor=actor,
        reason="Portal policy, state, and SHA-256 approval verified",
        metadata={"snapshot_sha256": snapshot.snapshot_sha256},
    )

    # 7. Execute callback and record CONFIRMED / UNKNOWN / FAILED
    try:
        ok, detail = submit_fn()
    except Exception as exc:
        transition_application(
            db,
            application_id,
            ApplicationState.UNKNOWN,
            actor=actor,
            reason=f"Submission outcome uncertain due to error: {exc}",
        )
        return SubmissionAttemptResult(
            permitted=True,
            submitted=False,
            final_state=ApplicationState.UNKNOWN,
            policy_action=decision.action,
            reason=f"Submission outcome uncertain: {exc}",
        )

    if ok and (detail or "").strip():
        transition_application(
            db,
            application_id,
            ApplicationState.CONFIRMED,
            actor=actor,
            reason="Submission confirmed with evidence",
            confirmation_evidence=detail.strip(),
        )
        return SubmissionAttemptResult(
            permitted=True,
            submitted=True,
            final_state=ApplicationState.CONFIRMED,
            policy_action=decision.action,
            reason="Application confirmed",
            confirmation_evidence=detail.strip(),
        )

    if ok:
        transition_application(
            db,
            application_id,
            ApplicationState.UNKNOWN,
            actor=actor,
            reason="Submit returned without confirmation evidence",
        )
        return SubmissionAttemptResult(
            permitted=True,
            submitted=False,
            final_state=ApplicationState.UNKNOWN,
            policy_action=decision.action,
            reason="Submit completed without confirmation evidence; verify manually",
        )

    transition_application(
        db,
        application_id,
        ApplicationState.FAILED,
        actor=actor,
        reason=detail or "Submission failed",
    )
    return SubmissionAttemptResult(
        permitted=True,
        submitted=False,
        final_state=ApplicationState.FAILED,
        policy_action=decision.action,
        reason=detail or "Submission failed",
    )
