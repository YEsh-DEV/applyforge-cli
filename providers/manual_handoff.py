"""First-class ManualHandoffProvider for prepare-only, gated, or unknown portals."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.contracts import AnswerState, CanonicalFormPlan
from core.policy import evaluate_portal_policy
from providers import HandoffPayload


class ManualHandoffProvider:
    """First-class ATS adapter that prepares artifacts and hands off to a human.

    Never solves CAPTCHAs, spoofs fingerprints, uses stealth, rotates proxies,
    or submits applications automatically.
    """

    name: str = "manual_handoff"

    def supports(self, url: str, portal: str = "") -> bool:
        """Manual handoff is supported as a safe adapter for every portal."""
        return bool(url or portal)

    def prepare(
        self,
        url: str,
        *,
        portal: str = "",
        prepared_docs: Mapping[str, str] | None = None,
        form_plan: CanonicalFormPlan | None = None,
        unresolved_questions: Sequence[Mapping[str, Any]] | None = None,
        reason: str = "",
        captcha_detected: bool = False,
        mfa_or_oauth_required: bool = False,
        waf_or_http403: bool = False,
    ) -> HandoffPayload:
        """Return a structured manual handoff payload for human completion."""
        decision = evaluate_portal_policy(
            url,
            platform=portal or None,
            captcha_detected=captcha_detected,
            mfa_or_oauth_required=mfa_or_oauth_required,
            waf_or_http403=waf_or_http403,
        )

        docs = {
            str(key): str(val).strip()
            for key, val in (prepared_docs or {}).items()
            if str(val or "").strip()
        }

        unresolved: list[dict[str, Any]] = []
        if form_plan is not None:
            for draft in form_plan.drafts:
                if (
                    draft.state != AnswerState.VERIFIED
                    or draft.requires_user_confirmation
                    or draft.proposed_value in (None, "")
                ):
                    unresolved.append({
                        "field_id": draft.field_id,
                        "label": draft.label,
                        "semantic_type": draft.semantic_type,
                        "state": draft.state.value,
                        "proposed_value": draft.proposed_value,
                        "requires_user_confirmation": draft.requires_user_confirmation,
                        "source": draft.source,
                    })

        if unresolved_questions:
            for item in unresolved_questions:
                unresolved.append(dict(item))

        handoff_reason = (
            reason.strip()
            or (form_plan.handoff_reason if form_plan and form_plan.handoff_reason else "")
            or decision.reason
        )

        instructions = [
            f"Open the posting manually in your browser: {url}",
            "Attach the prepared resume/cover letter documents listed in prepared_docs.",
        ]
        if unresolved:
            instructions.append(
                f"Review and answer {len(unresolved)} unresolved/sensitive question(s) before submitting."
            )
        instructions.append("Submit the application yourself after final review.")

        return HandoffPayload(
            status="manual_handoff",
            provider=self.name,
            portal=decision.portal if decision.portal != "unknown" else (portal or "unknown"),
            url=url,
            prepared_docs=docs,
            unresolved_questions=unresolved,
            reason=handoff_reason,
            policy_action=decision.action.value,
            auto_submitted=False,
            instructions=instructions,
        )
