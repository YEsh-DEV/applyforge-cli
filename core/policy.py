"""Deterministic ApplicationPolicy controller enforcing portal and safety rules."""

from __future__ import annotations

from enum import Enum
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict

from core.approval import ApprovalSnapshot, verify_approval_snapshot
from core.filter import detect_ats

POLICY_VERSION = "1.0.0"


class PortalAction(str, Enum):
    PREPARE_ONLY = "prepare_only"
    NO_AUTOMATED_APPLY = "no_automated_apply"
    MANUAL_HANDOFF = "manual_handoff"
    ASSISTED_FILL_ALLOWED = "assisted_fill_allowed"
    HUMAN_HANDOFF = "human_handoff"
    STOP = "stop"


class ApplicationPolicy(BaseModel):
    """Immutable deterministic policy rules (non-overridable by prompts)."""

    model_config = ConfigDict(frozen=True)

    policy_version: str = POLICY_VERSION
    can_solve_captcha: bool = False
    can_use_stealth: bool = False
    can_spoof_fingerprint: bool = False
    can_rotate_proxy: bool = False
    can_bypass_security: bool = False
    prepare_only_portals: frozenset[str] = frozenset({"linkedin", "naukri"})
    prohibited_apply_portals: frozenset[str] = frozenset({"indeed"})
    company_career_portals: frozenset[str] = frozenset({
        "greenhouse",
        "lever",
        "ashby",
        "workday",
        "workable",
        "bamboohr",
        "paylocity",
        "generic_career_page",
    })


class PolicyDecision(BaseModel):
    portal: str
    action: PortalAction
    can_auto_fill: bool
    can_submit_with_approval: bool
    requires_human_handoff: bool
    reason: str
    policy_version: str = POLICY_VERSION


DEFAULT_POLICY = ApplicationPolicy()


def _resolve_portal_name(url: str, platform: str | None = None) -> str:
    url_str = url if isinstance(url, str) else ""
    detected = detect_ats(url_str) if url_str else None
    if detected:
        return detected
    if isinstance(platform, str) and platform.strip():
        return platform.strip().lower()
    host = (urlparse(url_str).hostname or "").lower()
    if "linkedin." in host:
        return "linkedin"
    if "naukri." in host:
        return "naukri"
    if "indeed." in host:
        return "indeed"
    return "unknown"


def evaluate_portal_policy(
    url: str,
    platform: str | None = None,
    *,
    captcha_detected: bool = False,
    mfa_or_oauth_required: bool = False,
    waf_or_http403: bool = False,
    site_terms_verified: bool = False,
    policy: ApplicationPolicy | None = None,
) -> PolicyDecision:
    """Evaluate what automation action (if any) is permitted for a target portal."""
    pol = policy or DEFAULT_POLICY
    portal = _resolve_portal_name(url, platform)

    if waf_or_http403:
        return PolicyDecision(
            portal=portal,
            action=PortalAction.STOP,
            can_auto_fill=False,
            can_submit_with_approval=False,
            requires_human_handoff=True,
            reason="WAF, security challenge, or HTTP 403 encountered — stopping without bypass",
            policy_version=pol.policy_version,
        )

    if captcha_detected:
        return PolicyDecision(
            portal=portal,
            action=PortalAction.HUMAN_HANDOFF,
            can_auto_fill=False,
            can_submit_with_approval=False,
            requires_human_handoff=True,
            reason="CAPTCHA detected — human handoff required (never automated)",
            policy_version=pol.policy_version,
        )

    if mfa_or_oauth_required:
        return PolicyDecision(
            portal=portal,
            action=PortalAction.HUMAN_HANDOFF,
            can_auto_fill=False,
            can_submit_with_approval=False,
            requires_human_handoff=True,
            reason="MFA or Google authentication required — user must sign in manually",
            policy_version=pol.policy_version,
        )

    if portal in pol.prepare_only_portals:
        return PolicyDecision(
            portal=portal,
            action=PortalAction.PREPARE_ONLY,
            can_auto_fill=False,
            can_submit_with_approval=False,
            requires_human_handoff=True,
            reason=f"{portal.title()} is prepare-only — generate documents locally; user applies manually",
            policy_version=pol.policy_version,
        )

    if portal in pol.prohibited_apply_portals:
        return PolicyDecision(
            portal=portal,
            action=PortalAction.NO_AUTOMATED_APPLY,
            can_auto_fill=False,
            can_submit_with_approval=False,
            requires_human_handoff=True,
            reason=f"{portal.title()} prohibits third-party automated Apply",
            policy_version=pol.policy_version,
        )

    if portal in pol.company_career_portals:
        if not site_terms_verified:
            return PolicyDecision(
                portal=portal,
                action=PortalAction.MANUAL_HANDOFF,
                can_auto_fill=False,
                can_submit_with_approval=False,
                requires_human_handoff=True,
                reason=f"{portal} requires policy/terms verification before assisted interaction",
                policy_version=pol.policy_version,
            )
        return PolicyDecision(
            portal=portal,
            action=PortalAction.ASSISTED_FILL_ALLOWED,
            can_auto_fill=True,
            can_submit_with_approval=True,
            requires_human_handoff=False,
            reason=f"Policy verified for {portal}; explicit approval snapshot still required to submit",
            policy_version=pol.policy_version,
        )

    return PolicyDecision(
        portal=portal,
        action=PortalAction.MANUAL_HANDOFF,
        can_auto_fill=False,
        can_submit_with_approval=False,
        requires_human_handoff=True,
        reason="Unknown portal — defaulting to manual handoff",
        policy_version=pol.policy_version,
    )


def validate_submission_permission(
    decision: PolicyDecision,
    snapshot: ApprovalSnapshot | None,
    *,
    application_id: int,
    employer: str,
    job_title: str,
    job_url: str,
    resume_bytes: bytes,
    cover_letter_text: str,
    proposed_answers: dict[str, Any],
    policy: ApplicationPolicy | None = None,
) -> tuple[bool, str]:
    """Deterministic pre-submission gate requiring portal permission AND valid approval."""
    pol = policy or DEFAULT_POLICY
    if not decision.can_submit_with_approval or decision.action != PortalAction.ASSISTED_FILL_ALLOWED:
        return False, f"Submission rejected by policy ({decision.action.value}): {decision.reason}"

    if snapshot is None:
        return False, "Submission rejected: missing SHA-256 approval snapshot"

    return verify_approval_snapshot(
        snapshot,
        application_id=application_id,
        employer=employer,
        job_title=job_title,
        job_url=job_url,
        resume_bytes=resume_bytes,
        cover_letter_text=cover_letter_text,
        proposed_answers=proposed_answers,
        policy_version=pol.policy_version,
    )
