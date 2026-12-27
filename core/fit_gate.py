"""Worker 1: Fit Gate — weighted job/candidate fit scoring.

Implements the fit score::

    S = 0.30*K + 0.25*P + 0.20*E + 0.15*R + 0.10*L

  K = Keywords / skills match
  P = Professional title match
  E = Experience match
  R = Hard requirements (visa, work authorization, employment type, degree)
  L = Location / remote match

Each component is scored 0-100. ``confirmed_failures`` (hard requirements the
candidate demonstrably does not meet) are tracked separately from
``unknown_requirements`` (requirements that could not be verified). A confirmed
failure always rejects the job; unknown requirements only block eligibility when
the score is not already strong enough that they could not change the outcome.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any, Literal, Mapping

from core.contracts import FitGateResult

FIT_WEIGHTS = {"K": 0.30, "P": 0.25, "E": 0.20, "R": 0.15, "L": 0.10}

# Decision bands (total score out of 100).
_STRONG = 80
_WORTH_CONSIDERING = 60
_WEAK = 40

# Default minimum score required to be eligible (absent confirmed failures).
DEFAULT_MIN_SCORE = 50

# With unknown requirements, eligibility cannot be confirmed unless the score is
# already strong enough that the unknowns could not change the outcome.
_UNKNOWN_CUTOFF = _STRONG


def _norm(value: Any) -> str:
    """Lowercase and collapse whitespace; None -> ''."""
    return " ".join(str(value).lower().split()) if value is not None else ""


def _seq_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _extract_years(text: str) -> int | None:
    """Return the first ``N years`` mention found in *text*, else None."""
    import re

    for match in re.finditer(r"(\d+)\s*\+?\s*years?", text.lower()):
        try:
            return int(match.group(1))
        except ValueError:
            continue
    return None


def assess_fit(
    job: Mapping[str, Any],
    candidate: Mapping[str, Any],
    min_score: int | None = None,
) -> FitGateResult:
    """Assess fit between a job posting and a candidate.

    Args:
        job: Job posting fields (title, description, requirements, skills,
            location, remote, visa_sponsorship, employment_type, ...).
        candidate: Candidate fields (skills, years_experience, target_titles,
            locations, remote_ok, needs_visa_sponsorship, work_types,
            minimum_fit_score, ...). A ``ProfileDocument.model_dump()`` works.
        min_score: Minimum total score to be eligible. Defaults to the
            candidate's ``minimum_fit_score`` when provided, else 50.

    Returns:
        FitGateResult with weighted total, per-component breakdown, confirmed
        failures, unknown requirements, decision and eligibility.
    """
    if min_score is None:
        min_score = int(candidate.get("minimum_fit_score", DEFAULT_MIN_SCORE))

    jtitle = _norm(job.get("title") or "")
    jdesc = _norm(job.get("description") or "")
    jreqs = [str(r) for r in (job.get("requirements") or [])]
    jlocation = _norm(job.get("location") or "")
    jremote = bool(job.get("remote") or job.get("remote_ok"))
    jvisa = job.get("visa_sponsorship")
    jemployment = _norm(job.get("employment_type") or "")
    jdegree = _norm(job.get("degree_requirement") or "")

    cskills = [_norm(s) for s in (candidate.get("skills") or [])]
    cyears = candidate.get("years_experience")
    ctitles = [_norm(t) for t in (candidate.get("target_titles") or [])]
    clocations = [_norm(loc) for loc in (candidate.get("locations") or [])]
    cremote = bool(candidate.get("remote_ok") or candidate.get("remote"))
    cneeds_visa = bool(candidate.get("needs_visa_sponsorship"))
    cwork_types = [_norm(w) for w in (candidate.get("work_types") or [])]

    confirmed_failures: list[str] = []
    unknown_requirements: list[str] = []

    # --- K: Keywords / skills (30%) -------------------------------------
    # Only count skills the posting explicitly requires; an unstated keyword
    # requirement is not a barrier (avoids false positives from keyword
    # stuffing in the description).
    job_skills = [_norm(s) for s in (job.get("skills") or job.get("required_skills") or [])]
    if job_skills:
        matched = [s for s in job_skills if s in cskills]
        k = round(100 * len(matched) / len(job_skills))
    else:
        k = 100

    # --- P: Professional title (25%) ------------------------------------
    if ctitles:
        best_title = max((_seq_ratio(jtitle, t) for t in ctitles), default=0.0)
        if best_title >= 0.8:
            p = 100
        elif best_title >= 0.5:
            p = 60
        elif any(_norm(t).split() and set(_norm(t).split()) & set(jtitle.split())
                 and len(set(_norm(t).split()) & set(jtitle.split()))
                 >= len(set(_norm(t).split())) * 0.5 for t in ctitles):
            p = 40
        else:
            p = 0
    else:
        p = 50  # no target titles to compare against

    # --- E: Experience (20%) --------------------------------------------
    jyears = _extract_years(jdesc + " " + " ".join(jreqs))
    if jyears is None:
        e = 100
        unknown_requirements.append("Years of experience not stated in posting")
    elif cyears is None:
        e = 50
        unknown_requirements.append("Candidate years of experience not provided")
    elif cyears >= jyears:
        e = 100
    elif cyears >= jyears - 1:
        e = 70
    elif cyears >= jyears * 0.75:
        e = 40
    else:
        e = 0

    # --- R: Hard requirements (15%) -------------------------------------
    r = 100
    # Visa / work authorization.
    if jvisa is False and cneeds_visa:
        confirmed_failures.append(
            "Job does not offer visa sponsorship; candidate requires sponsorship",
        )
        r = 0
    elif jvisa is None and cneeds_visa:
        unknown_requirements.append(
            "Visa sponsorship policy not stated; candidate requires sponsorship",
        )
        r = 50
    # Employment type.
    if jemployment and cwork_types and jemployment not in cwork_types:
        confirmed_failures.append(
            f"Employment type '{jemployment}' not in candidate work types {cwork_types}",
        )
        r = 0
    elif jemployment and not cwork_types:
        unknown_requirements.append(
            f"Employment type '{jemployment}' required; candidate work types not provided",
        )
        r = 50
    # Degree (cannot confirm without candidate education info).
    if jdegree and cyears is None:
        unknown_requirements.append(
            f"Degree requirement '{jdegree}' present; candidate education not verified",
        )

    # --- L: Location / remote (10%) -------------------------------------
    if jremote and cremote:
        loc_score = 100
    elif clocations and jlocation and jlocation in clocations:
        loc_score = 100
    elif jremote and not cremote:
        loc_score = 0
        confirmed_failures.append("Job is remote-only; candidate is not remote-eligible")
    elif jlocation and not clocations:
        loc_score = 50
        unknown_requirements.append(f"Job location '{jlocation}'; candidate locations not provided")
    else:
        loc_score = 50  # no location information on either side

    total = round(
        FIT_WEIGHTS["K"] * k
        + FIT_WEIGHTS["P"] * p
        + FIT_WEIGHTS["E"] * e
        + FIT_WEIGHTS["R"] * r
        + FIT_WEIGHTS["L"] * loc_score,
    )

    breakdown = {"K": float(k), "P": float(p), "E": float(e), "R": float(r), "L": float(loc_score)}

    # --- Decision -------------------------------------------------------
    decision: Literal["strong_match", "worth_considering", "weak_match", "skip", "needs_confirmation"]
    if confirmed_failures:
        eligible = False
        decision = "skip"
    elif unknown_requirements and total < _UNKNOWN_CUTOFF:
        eligible = False
        decision = "needs_confirmation"
    elif total >= _STRONG:
        eligible = True
        decision = "strong_match"
    elif total >= _WORTH_CONSIDERING:
        eligible = True
        decision = "worth_considering"
    elif total >= _WEAK:
        eligible = total >= min_score
        decision = "weak_match"
    else:
        eligible = False
        decision = "skip"

    if confirmed_failures:
        explanation = "Rejected: " + "; ".join(confirmed_failures)
    elif decision == "needs_confirmation":
        explanation = "Cannot confirm eligibility: " + "; ".join(unknown_requirements)
    else:
        explanation = f"Fit score {total}/100 ({decision})."

    return FitGateResult(
        eligible=eligible,
        decision=decision,
        total_score=max(0, min(100, total)),
        breakdown=breakdown,
        confirmed_failures=confirmed_failures,
        unknown_requirements=unknown_requirements,
        explanation=explanation,
    )
