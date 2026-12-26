"""Screening Q&A and semantic job-fit scoring engine.

Combines saved profile screening answers, deterministic field defaults,
and LLM reasoning (NVIDIA -> Gemini fallback) grounded in the user's
experience files.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING

from core.ai_engine import check_ai_available, invoke_llm, read_all_experience_files

if TYPE_CHECKING:
    from config.settings import LLMConfig, UserProfile

logger = logging.getLogger(__name__)

_QA_PROMPT = """You are helping an applicant answer a job application screening question accurately and concisely.
Use ONLY facts from the applicant profile and experience notes below. Do not invent metrics or credentials.
Return ONLY the direct answer string (no preamble, no quotes).

APPLICANT PROFILE:
Name: {full_name}
Location: {location}
Bio: {bio}
Saved Answers: {saved_answers}

EXPERIENCE SUMMARY:
{experience_excerpt}

JOB CONTEXT:
{job_title} at {company}

SCREENING QUESTION:
{question}
"""

_FIT_PROMPT = """Evaluate how well this candidate fits the job posting.
Return ONLY valid JSON with keys: "score" (integer 0-100), "strengths" (list of up to 3 short strings), "gaps" (list of up to 3 short strings), "summary" (1 concise sentence).

CANDIDATE BIO: {bio}
EXPERIENCE:
{experience_excerpt}

JOB: {job_title} at {company}
DESCRIPTION:
{jd_excerpt}
"""


def _match_saved_or_heuristic(question: str, profile: UserProfile) -> str | None:
    """Resolve common screening questions deterministically from profile data."""
    q = (question or "").strip().lower()
    if not q:
        return None

    saved = getattr(profile, "screening_answers", {}) or {}
    for key, val in saved.items():
        if key and key.lower() in q and str(val).strip():
            return str(val).strip()

    if any(w in q for w in ("full name", "your name")):
        return profile.full_name
    if "email" in q:
        return profile.email
    if any(w in q for w in ("phone", "mobile", "contact number")):
        return profile.phone_full
    if "linkedin" in q and profile.linkedin_url:
        return profile.linkedin_url
    if any(w in q for w in ("portfolio", "github", "website")) and profile.portfolio_url:
        return profile.portfolio_url
    if any(w in q for w in ("city", "current location", "location")) and profile.location:
        return profile.location
    return None


def answer_screening_question(
    question: str,
    profile: UserProfile,
    experience_dir: Path | None = None,
    llm_config: LLMConfig | None = None,
    job_title: str = "",
    company: str = "",
) -> str:
    """Answer an application screening question using profile rules + optional LLM."""
    direct = _match_saved_or_heuristic(question, profile)
    if direct:
        return direct

    if check_ai_available(llm_config):
        exp_text = (
            read_all_experience_files(experience_dir)[:4000]
            if experience_dir and experience_dir.exists()
            else ""
        )
        prompt = _QA_PROMPT.format(
            full_name=profile.full_name,
            location=profile.location,
            bio=profile.bio,
            saved_answers=json.dumps(getattr(profile, "screening_answers", {}) or {}),
            experience_excerpt=exp_text or "Not provided",
            job_title=job_title or "Target Role",
            company=company or "Target Company",
            question=question,
        )
        try:
            return invoke_llm(prompt, llm_config).strip()
        except Exception as exc:
            logger.warning("LLM screening Q&A fallback failed: %s", exc)

    # Conservative deterministic fallbacks
    q = question.lower()
    if any(w in q for w in ("notice", "join", "availability", "start")):
        return str((profile.screening_answers or {}).get("notice_period", "Immediately"))
    if any(w in q for w in ("salary", "ctc", "compensation", "expected")):
        return str((profile.screening_answers or {}).get("expected_ctc", "Negotiable"))
    if any(w in q for w in ("years", "experience")):
        return str((profile.screening_answers or {}).get("years_experience", "2"))
    return ""


def semantic_fit_score(
    job_title: str,
    company: str,
    jd_text: str,
    profile: UserProfile,
    experience_dir: Path,
    llm_config: LLMConfig | None,
) -> dict:
    """Score semantic job fit (0-100) via LLM with strengths & gaps breakdown."""
    if not check_ai_available(llm_config):
        raise RuntimeError("No LLM configured for semantic fit scoring.")

    exp_text = read_all_experience_files(experience_dir)[:5000]
    prompt = _FIT_PROMPT.format(
        bio=profile.bio,
        experience_excerpt=exp_text or "No experience text provided",
        job_title=job_title,
        company=company,
        jd_excerpt=(jd_text or "")[:6000],
    )
    raw = invoke_llm(prompt, llm_config)
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return {"score": 0, "strengths": [], "gaps": [], "summary": raw.strip()[:300]}
    try:
        parsed = json.loads(m.group(0))
        score_val = max(0, min(100, int(parsed.get("score", 0))))
        return {
            "score": score_val,
            "strengths": list(parsed.get("strengths", []))[:3],
            "gaps": list(parsed.get("gaps", []))[:3],
            "summary": str(parsed.get("summary", "")).strip(),
        }
    except Exception:
        return {"score": 0, "strengths": [], "gaps": [], "summary": raw.strip()[:300]}
