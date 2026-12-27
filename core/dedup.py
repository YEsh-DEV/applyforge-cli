"""Worker 1: Dedup — two-stage job deduplication.

Stage A: exact match on ``requisition_id`` / ``ats_job_id`` / ``canonical_url``.
Stage B: weighted similarity::

    D = 0.35*R + 0.25*T + 0.20*C + 0.10*L + 0.10*P

  R = Role / title similarity
  T = Text fingerprint similarity
  C = Company similarity
  L = Location similarity
  P = Posting (employment type) similarity

Each component is scored 0-1.0. A posting is a duplicate when Stage A matches
exactly, or when Stage B similarity meets the threshold (default 0.75).
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from core.contracts import DedupMatch, JobIdentity

DEDUP_WEIGHTS = {"R": 0.35, "T": 0.25, "C": 0.20, "L": 0.10, "P": 0.10}
DEFAULT_THRESHOLD = 0.75


def _norm(value: Any) -> str:
    """Lowercase and collapse whitespace; None -> ''."""
    return " ".join(str(value).lower().split()) if value is not None else ""


def _seq(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _word_overlap(a: str, b: str) -> float:
    """Jaccard overlap of word sets; 0.0 when either side is empty."""
    aw = set(_norm(a).split())
    bw = set(_norm(b).split())
    if not aw or not bw:
        return 0.0
    return len(aw & bw) / len(aw | bw)


def _stage_a_field(candidate: JobIdentity, existing: JobIdentity) -> str | None:
    """Return the exact-match identity field name, or None."""
    if candidate.requisition_id and candidate.requisition_id == existing.requisition_id:
        return "requisition_id"
    if candidate.ats_job_id and candidate.ats_job_id == existing.ats_job_id:
        return "ats_job_id"
    if candidate.canonical_url and candidate.canonical_url == existing.canonical_url:
        return "canonical_url"
    return None


def _title_similarity(a: JobIdentity, b: JobIdentity) -> float:
    return _word_overlap(a.job_title_normalized, b.job_title_normalized)


def _text_similarity(a: JobIdentity, b: JobIdentity) -> float:
    """Fingerprint similarity over description (when present) or title + company."""
    if a.description.strip() and b.description.strip():
        return _word_overlap(a.description, b.description)
    fa = f"{_norm(a.job_title_normalized)} | {_norm(a.company_name)}"
    fb = f"{_norm(b.job_title_normalized)} | {_norm(b.company_name)}"
    return _seq(fa, fb)


def _company_similarity(a: JobIdentity, b: JobIdentity) -> float:
    aname = _norm(a.company_name)
    bname = _norm(b.company_name)
    adomain = _norm(a.company_domain)
    bdomain = _norm(b.company_domain)
    if aname and aname == bname:
        return 1.0
    if adomain and adomain == bdomain:
        return 0.8
    if aname and bname:
        return _seq(aname, bname)
    return 0.0


def _location_similarity(a: JobIdentity, b: JobIdentity) -> float:
    aloc = _norm(a.location_normalized)
    bloc = _norm(b.location_normalized)
    if aloc and aloc == bloc:
        return 1.0
    if aloc and bloc:
        return _seq(aloc, bloc)
    # No location information on either side: neutral, not a mismatch.
    return 0.5


def _posting_similarity(a: JobIdentity, b: JobIdentity) -> float:
    aemp = _norm(a.employment_type)
    bemp = _norm(b.employment_type)
    if aemp and aemp == bemp:
        return 1.0
    if aemp and bemp:
        return _seq(aemp, bemp)
    # One side unknown: neutral.
    return 0.5


def _similarity(a: JobIdentity, b: JobIdentity) -> float:
    r = _title_similarity(a, b)
    t = _text_similarity(a, b)
    c = _company_similarity(a, b)
    loc_sim = _location_similarity(a, b)
    p = _posting_similarity(a, b)
    score = (
        DEDUP_WEIGHTS["R"] * r
        + DEDUP_WEIGHTS["T"] * t
        + DEDUP_WEIGHTS["C"] * c
        + DEDUP_WEIGHTS["L"] * loc_sim
        + DEDUP_WEIGHTS["P"] * p
    )
    if a.description.strip() and b.description.strip() and t < 0.2:
        return score * 0.75
    return score


def _app_id(existing_app_ids: list[int | None] | None, index: int) -> int | None:
    if existing_app_ids is None or index < 0 or index >= len(existing_app_ids):
        return None
    return existing_app_ids[index]


def find_duplicate(
    candidate: JobIdentity,
    existing: list[JobIdentity],
    existing_app_ids: list[int | None] | None = None,
    threshold: float = DEFAULT_THRESHOLD,
) -> DedupMatch:
    """Find whether *candidate* duplicates any job in *existing*.

    Stage A returns immediately on an exact requisition_id / ats_job_id /
    canonical_url match. Otherwise Stage B computes the weighted similarity
    against every existing job and keeps the best.

    Args:
        candidate: The job identity to check.
        existing: Previously seen job identities.
        existing_app_ids: Parallel list of application ids for *existing*.
        threshold: Stage B similarity threshold to declare a duplicate.

    Returns:
        DedupMatch with stage, similarity score and matched application id.
    """
    best_score = 0.0
    best_app_id: int | None = None
    best_reason = "No existing jobs to compare"

    for index, other in enumerate(existing):
        app_id = _app_id(existing_app_ids, index)
        exact_field = _stage_a_field(candidate, other)
        if exact_field:
            value = getattr(candidate, exact_field)
            return DedupMatch(
                is_duplicate=True,
                stage="exact",
                similarity_score=1.0,
                matched_application_id=app_id,
                reason=f"Exact {exact_field} match: {value!r}",
            )

        score = _similarity(candidate, other)
        if score > best_score:
            best_score = score
            best_app_id = app_id
            best_reason = f"Fuzzy similarity {score:.2f}"

    if not existing:
        return DedupMatch(
            is_duplicate=False,
            stage="none",
            similarity_score=0.0,
            reason="No existing jobs to compare",
        )

    if best_score >= threshold:
        return DedupMatch(
            is_duplicate=True,
            stage="fuzzy",
            similarity_score=best_score,
            matched_application_id=best_app_id,
            reason=f"Fuzzy duplicate (D={best_score:.2f} >= {threshold}): {best_reason}",
        )

    return DedupMatch(
        is_duplicate=False,
        stage="none",
        similarity_score=best_score,
        matched_application_id=None,
        reason=f"Not a duplicate (D={best_score:.2f} < {threshold}): {best_reason}",
    )
