"""Strict application lifecycle state machine with persisted audit events."""

from __future__ import annotations

import json
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from db.database import Database


class ApplicationState(str, Enum):
    NEW = "NEW"
    ANALYZED = "ANALYZED"
    FIT_APPROVED = "FIT_APPROVED"
    DOCUMENTS_GENERATED = "DOCUMENTS_GENERATED"
    DOCUMENTS_VERIFIED = "DOCUMENTS_VERIFIED"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    APPLICATION_READY = "APPLICATION_READY"
    HUMAN_SUBMISSION_APPROVAL = "HUMAN_SUBMISSION_APPROVAL"
    SUBMISSION_ATTEMPTED = "SUBMISSION_ATTEMPTED"
    CONFIRMED = "CONFIRMED"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"


LEGAL_TRANSITIONS: dict[ApplicationState, frozenset[ApplicationState]] = {
    ApplicationState.NEW: frozenset({ApplicationState.ANALYZED}),
    ApplicationState.ANALYZED: frozenset({ApplicationState.FIT_APPROVED}),
    ApplicationState.FIT_APPROVED: frozenset({ApplicationState.DOCUMENTS_GENERATED}),
    ApplicationState.DOCUMENTS_GENERATED: frozenset({ApplicationState.DOCUMENTS_VERIFIED}),
    ApplicationState.DOCUMENTS_VERIFIED: frozenset({ApplicationState.HUMAN_REVIEW}),
    ApplicationState.HUMAN_REVIEW: frozenset({ApplicationState.APPLICATION_READY}),
    ApplicationState.APPLICATION_READY: frozenset({ApplicationState.HUMAN_SUBMISSION_APPROVAL}),
    ApplicationState.HUMAN_SUBMISSION_APPROVAL: frozenset({ApplicationState.SUBMISSION_ATTEMPTED}),
    ApplicationState.SUBMISSION_ATTEMPTED: frozenset({
        ApplicationState.CONFIRMED,
        ApplicationState.UNKNOWN,
        ApplicationState.FAILED,
    }),
    ApplicationState.CONFIRMED: frozenset(),
    ApplicationState.UNKNOWN: frozenset(),
    ApplicationState.FAILED: frozenset(),
}


class IllegalStateTransitionError(ValueError):
    """Raised when attempting an illegal application state transition."""


def validate_transition(
    current_state: ApplicationState | str,
    target_state: ApplicationState | str,
    *,
    confirmation_evidence: str | None = None,
) -> tuple[ApplicationState, ApplicationState]:
    """Validate that *current_state -> target_state* is legal."""
    cur = ApplicationState(current_state)
    tgt = ApplicationState(target_state)
    allowed = LEGAL_TRANSITIONS.get(cur, frozenset())
    if tgt not in allowed:
        raise IllegalStateTransitionError(
            f"Illegal transition: {cur.value} -> {tgt.value}"
        )
    if tgt == ApplicationState.CONFIRMED and not (confirmation_evidence or "").strip():
        raise ValueError(
            "Cannot transition to CONFIRMED without non-empty confirmation_evidence"
        )
    return cur, tgt


def transition_application(
    db: Database,
    application_id: int,
    target_state: ApplicationState | str,
    *,
    actor: str = "system",
    reason: str = "",
    confirmation_evidence: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ApplicationState:
    """Validate and persist a state transition as an application_events row."""
    current_raw = db.get_workflow_state(application_id)
    if current_raw is None:
        raise KeyError(f"Application {application_id} not found")

    cur, tgt = validate_transition(
        current_raw,
        target_state,
        confirmation_evidence=confirmation_evidence,
    )
    meta_json = json.dumps(metadata, sort_keys=True) if metadata else None
    db.record_state_transition(
        application_id=application_id,
        from_state=cur.value,
        to_state=tgt.value,
        actor=actor,
        reason=reason,
        confirmation_evidence=confirmation_evidence,
        metadata_json=meta_json,
    )
    return tgt
