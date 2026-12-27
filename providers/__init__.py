"""ATS provider protocol and first-class manual handoff adapter."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from core.contracts import CanonicalFormPlan


class HandoffPayload(BaseModel):
    """Structured manual-handoff package returned to CLI/user for review."""

    status: Literal["manual_handoff"] = "manual_handoff"
    provider: str = "manual_handoff"
    portal: str = "unknown"
    url: str
    prepared_docs: dict[str, str] = Field(default_factory=dict)
    unresolved_questions: list[dict[str, Any]] = Field(default_factory=list)
    reason: str = ""
    policy_action: str = "manual_handoff"
    auto_submitted: bool = False
    instructions: list[str] = Field(default_factory=list)


@runtime_checkable
class ATSProvider(Protocol):
    """Lightweight protocol for policy-compliant ATS preparation adapters."""

    name: str

    def supports(self, url: str, portal: str = "") -> bool:
        """Return True if this provider handles the given job URL or portal."""
        ...

    def prepare(
        self,
        url: str,
        *,
        portal: str = "",
        prepared_docs: Mapping[str, str] | None = None,
        form_plan: CanonicalFormPlan | None = None,
        unresolved_questions: Sequence[Mapping[str, Any]] | None = None,
        reason: str = "",
    ) -> HandoffPayload:
        """Prepare documents and form drafts without bypassing security or auto-submitting."""
        ...


from providers.manual_handoff import ManualHandoffProvider  # noqa: E402

__all__ = ["ATSProvider", "HandoffPayload", "ManualHandoffProvider"]
