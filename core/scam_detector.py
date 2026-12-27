"""Worker 1: Scam / ghost-job detection.

Classifies a job posting into one of:

* ``CONFIRMED_SCAM`` — a critical scam signal was found (auto-reject).
* ``HIGH_RISK`` — multiple/high-severity indicators, no confirmed scam.
* ``NEEDS_REVIEW`` — some indicators, not enough for high risk.
* ``NO_OBVIOUS_WARNING`` — no indicators found.

Only ``CONFIRMED_SCAM`` sets ``auto_reject=True``.
"""

from __future__ import annotations

import re
from typing import Any, Literal, Mapping, cast

from core.contracts import ScamClassification, ScamReport, ScamSignal

# (severity, detail, keywords). Keywords are matched case-insensitively against
# the job text blob. An empty keyword list means the signal is detected by a
# special checker in _signal_present.
_SIGNALS: dict[str, tuple[str, str, list[str]]] = {
    # --- Critical: alone confirms a scam ---------------------------------
    "upfront_payment": (
        "critical",
        "Upfront payment or fee required to start",
        ["pay to start", "payment required", "fee to join", "pay before", "processing fee"],
    ),
    "check_cashing": (
        "critical",
        "Asked to cash a check or money order",
        ["cash a check", "money order", "check cashing"],
    ),
    "buy_equipment": (
        "critical",
        "Asked to buy equipment or supplies before hiring",
        ["buy equipment", "purchase equipment", "equipment fee", "starter kit"],
    ),
    "wire_transfer": (
        "critical",
        "Asked to wire or transfer money",
        ["wire transfer", "wire money", "send money", "western union"],
    ),
    "pay_for_training": (
        "critical",
        "Payment required for training or onboarding",
        ["pay for training", "training fee", "onboarding fee"],
    ),
    # --- High -------------------------------------------------------------
    "unrealistic_salary": (
        "high",
        "Salary far above market for the role",
        [],
    ),
    "text_only_interview": (
        "high",
        "Interview conducted only by text or chat",
        ["text interview", "chat interview", "interview via text", "hired over text"],
    ),
    "informal_hiring_channel": (
        "high",
        "Hiring conducted only via Telegram/WhatsApp/Signal",
        ["telegram", "whatsapp", "signal"],
    ),
    "no_interview": (
        "high",
        "Offer made with no interview",
        ["no interview", "without an interview", "instant hire", "hire immediately"],
    ),
    # --- Medium -----------------------------------------------------------
    "vague_requirements": (
        "medium",
        "Vague or missing job requirements",
        ["no experience needed", "no experience required", "no qualifications"],
    ),
    "no_company_info": (
        "medium",
        "No verifiable company name or website",
        ["confidential company", "company name withheld"],
    ),
    "suspicious_email": (
        "medium",
        "Hiring email from a free webmail provider",
        [],
    ),
    "urgency": (
        "medium",
        "High-pressure urgency language",
        ["apply now", "immediate start", "urgent", "hiring now", "act fast"],
    ),
    "generic_title": (
        "medium",
        "Generic job title with no details",
        ["data entry clerk", "virtual assistant", "package handler"],
    ),
    # --- Low --------------------------------------------------------------
    "immediate_start": (
        "low",
        "Immediate start with no process",
        ["start immediately", "start today"],
    ),
    "many_openings": (
        "low",
        "Unusually large number of openings",
        ["many openings", "bulk hiring", "mass hiring"],
    ),
}

_FREE_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "yahoo.co.uk", "outlook.com", "hotmail.com",
    "aol.com", "protonmail.com", "icloud.com", "live.com",
}

# Salary thresholds that, alone, mark a posting unrealistically high.
_HOURLY_CEILING = 150
_WEEKLY_CEILING = 2000
_ANNUAL_CEILING = 400000


def _blob(job: Mapping[str, Any]) -> str:
    """Concatenate searchable text fields from *job*."""
    parts = [
        str(job.get("title") or ""),
        str(job.get("description") or ""),
        str(job.get("company") or ""),
        str(job.get("email") or ""),
        str(job.get("apply_url") or ""),
        str(job.get("requirements") or ""),
    ]
    return " ".join(parts).lower()


def _salary_unrealistic(job: Mapping[str, Any]) -> bool:
    text = _blob(job)
    for number in re.findall(r"[\d,]+", text):
        try:
            value = int(number.replace(",", ""))
        except ValueError:
            continue
        if ("hr" in text or "/hour" in text or "hourly" in text) and value >= _HOURLY_CEILING:
            return True
        if "/week" in text and value >= _WEEKLY_CEILING:
            return True
        if ("year" in text or "/yr" in text or "annual" in text) and value >= _ANNUAL_CEILING:
            return True
    return False


def _free_email(job: Mapping[str, Any], blob: str) -> bool:
    email = str(job.get("email") or "")
    m = re.search(r"[\w.+-]+@([\w.-]+)", blob)
    domain = (m.group(1) if m else email.rsplit("@", 1)[-1] if "@" in email else "").lower()
    return domain in _FREE_EMAIL_DOMAINS if domain else False


def _signal_present(code: str, job: Mapping[str, Any], blob: str) -> bool:
    severity, detail, keywords = _SIGNALS[code]
    if keywords:
        return any(kw in blob for kw in keywords)
    if code == "unrealistic_salary":
        return _salary_unrealistic(job)
    if code == "suspicious_email":
        return _free_email(job, blob)
    return False


def _classify(signals: list[ScamSignal]) -> ScamClassification:
    if any(s.severity == "critical" for s in signals):
        return ScamClassification.CONFIRMED_SCAM
    score = sum({"high": 40, "medium": 20, "low": 10}[s.severity] for s in signals)
    if score >= 50:
        return ScamClassification.HIGH_RISK
    if score >= 20:
        return ScamClassification.NEEDS_REVIEW
    return ScamClassification.NO_OBVIOUS_WARNING


def classify_scam(
    job: Mapping[str, Any],
    company_research: Mapping[str, Any] | None = None,
) -> ScamReport:
    """Classify *job* for scam / ghost-job indicators.

    Args:
        job: Job posting fields (title, description, company, email,
            apply_url, requirements, salary, ...).
        company_research: Optional company research output; used to add a
            medium signal when no verifiable company information exists.

    Returns:
        ScamReport. ``auto_reject`` is True only for ``CONFIRMED_SCAM``.
    """
    blob = _blob(job)
    signals: list[ScamSignal] = []

    for code in _SIGNALS:
        if _signal_present(code, job, blob):
            severity, detail, _ = _SIGNALS[code]
            sev = cast(Literal["critical", "high", "medium", "low"], severity)
            signals.append(ScamSignal(code=code, severity=sev, detail=detail))

    # Company research: no verifiable company information is a medium signal.
    if company_research:
        has_domain = bool(company_research.get("official_domain"))
        has_claims = bool(company_research.get("claims"))
        if not has_domain and not has_claims:
            signals.append(
                ScamSignal(
                    code="no_company_info",
                    severity="medium",
                    detail="No verifiable company information found in research",
                ),
            )

    # A critical signal confirms a scam immediately (auto-reject).
    if any(s.severity == "critical" for s in signals):
        return ScamReport(
            classification=ScamClassification.CONFIRMED_SCAM,
            signals=signals,
            auto_reject=True,
        )

    classification = _classify(signals)
    return ScamReport(
        classification=classification,
        signals=signals,
        auto_reject=(classification == ScamClassification.CONFIRMED_SCAM),
    )
