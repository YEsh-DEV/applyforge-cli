"""SHA-256 immutable approval snapshots binding reviewed artifacts to policy."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from core.security_guard import assert_no_forbidden_secrets


def sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Compute SHA-256 hex digest of normalized UTF-8 text."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def canonical_answers_hash(answers: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 digest of proposed form answers."""
    assert_no_forbidden_secrets(answers, context="proposed_answers")
    encoded = json.dumps(answers, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return sha256_text(encoded)


def _compute_snapshot_digest(
    *,
    application_id: int,
    employer: str,
    job_title: str,
    job_url: str,
    resume_sha256: str,
    cover_letter_sha256: str,
    proposed_answers_sha256: str,
    policy_version: str,
) -> str:
    payload = {
        "application_id": application_id,
        "employer": employer.strip(),
        "job_title": job_title.strip(),
        "job_url": job_url.strip(),
        "resume_sha256": resume_sha256,
        "cover_letter_sha256": cover_letter_sha256,
        "proposed_answers_sha256": proposed_answers_sha256,
        "policy_version": policy_version.strip(),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return sha256_text(encoded)


class ApprovalSnapshot(BaseModel):
    """Immutable hash-bound record of user approval for one application package."""

    application_id: int
    employer: str
    job_title: str
    job_url: str
    resume_sha256: str
    cover_letter_sha256: str
    proposed_answers_sha256: str
    policy_version: str
    snapshot_sha256: str
    approval_status: str = "approved"
    approved_at: str


def create_approval_snapshot(
    *,
    application_id: int,
    employer: str,
    job_title: str,
    job_url: str,
    resume_bytes: bytes,
    cover_letter_text: str,
    proposed_answers: dict[str, Any],
    policy_version: str,
    approved_at: str | None = None,
) -> ApprovalSnapshot:
    """Create a SHA-256-bound approval snapshot after secret-scanning inputs."""
    assert_no_forbidden_secrets(
        {
            "employer": employer,
            "job_title": job_title,
            "job_url": job_url,
            "proposed_answers": proposed_answers,
        },
        context="approval_snapshot",
    )
    resume_hash = sha256_bytes(resume_bytes)
    cl_hash = sha256_text(cover_letter_text)
    ans_hash = canonical_answers_hash(proposed_answers)
    snap_hash = _compute_snapshot_digest(
        application_id=application_id,
        employer=employer,
        job_title=job_title,
        job_url=job_url,
        resume_sha256=resume_hash,
        cover_letter_sha256=cl_hash,
        proposed_answers_sha256=ans_hash,
        policy_version=policy_version,
    )
    return ApprovalSnapshot(
        application_id=application_id,
        employer=employer.strip(),
        job_title=job_title.strip(),
        job_url=job_url.strip(),
        resume_sha256=resume_hash,
        cover_letter_sha256=cl_hash,
        proposed_answers_sha256=ans_hash,
        policy_version=policy_version.strip(),
        snapshot_sha256=snap_hash,
        approval_status="approved",
        approved_at=approved_at or datetime.now(timezone.utc).isoformat(),
    )


def verify_approval_snapshot(
    snapshot: ApprovalSnapshot,
    *,
    application_id: int,
    employer: str,
    job_title: str,
    job_url: str,
    resume_bytes: bytes,
    cover_letter_text: str,
    proposed_answers: dict[str, Any],
    policy_version: str,
) -> tuple[bool, str]:
    """Verify *snapshot* matches current artifacts, answers, identity, and policy."""
    if snapshot.approval_status != "approved":
        return False, f"Approval status is '{snapshot.approval_status}', expected 'approved'"
    if snapshot.application_id != application_id:
        return False, "Application ID mismatch"
    if snapshot.employer.strip() != employer.strip() or snapshot.job_title.strip() != job_title.strip():
        return False, "Employer or job title mismatch"
    if snapshot.job_url.strip() != job_url.strip():
        return False, "Job URL mismatch"
    if snapshot.policy_version.strip() != policy_version.strip():
        return False, "Policy version mismatch"
    if snapshot.resume_sha256 != sha256_bytes(resume_bytes):
        return False, "Resume PDF changed after approval (hash mismatch)"
    if snapshot.cover_letter_sha256 != sha256_text(cover_letter_text):
        return False, "Cover letter changed after approval (hash mismatch)"
    if snapshot.proposed_answers_sha256 != canonical_answers_hash(proposed_answers):
        return False, "Proposed form answers changed after approval (hash mismatch)"

    expected_digest = _compute_snapshot_digest(
        application_id=application_id,
        employer=employer,
        job_title=job_title,
        job_url=job_url,
        resume_sha256=snapshot.resume_sha256,
        cover_letter_sha256=snapshot.cover_letter_sha256,
        proposed_answers_sha256=snapshot.proposed_answers_sha256,
        policy_version=snapshot.policy_version,
    )
    if snapshot.snapshot_sha256 != expected_digest:
        return False, "Approval snapshot integrity digest mismatch"

    return True, "Approval snapshot verified"
