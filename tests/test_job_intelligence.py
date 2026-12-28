"""Tests for Worker 1 Job Intelligence: fit_gate, dedup, and scam_detector."""

from __future__ import annotations

from core.contracts import JobIdentity, ScamClassification
from core.dedup import find_duplicate
from core.fit_gate import assess_fit
from core.scam_detector import classify_scam


class TestFitGate:
    def test_strong_match_and_weighted_breakdown(self):
        job = {
            "title": "Software Engineer",
            "skills": ["Python", "SQL", "Docker"],
            "description": "2+ years of experience with Python and SQL.",
            "location": "Bengaluru",
            "remote": False,
            "employment_type": "full_time",
            "visa_sponsorship": True,
        }
        cand = {
            "skills": ["Python", "SQL", "Docker"],
            "years_experience": 3,
            "target_titles": ["Software Engineer"],
            "locations": ["Bengaluru"],
            "work_types": ["full_time"],
            "needs_visa_sponsorship": False,
        }
        res = assess_fit(job, cand)
        assert res.eligible is True
        assert res.decision == "strong_match"
        assert res.total_score == 100
        assert set(res.breakdown) == {"K", "P", "E", "R", "L"}

    def test_confirmed_failure_vs_unknown_eligibility(self):
        # Confirmed failure: visa_sponsorship=False while candidate needs sponsorship
        job_fail = {
            "title": "Backend Engineer",
            "skills": ["Python"],
            "visa_sponsorship": False,
            "location": "Remote",
            "remote": True,
        }
        cand = {
            "skills": ["Python"],
            "target_titles": ["Backend Engineer"],
            "needs_visa_sponsorship": True,
            "remote_ok": True,
        }
        fail_res = assess_fit(job_fail, cand)
        assert fail_res.eligible is False
        assert fail_res.decision == "skip"
        assert fail_res.confirmed_failures

        # Unknown eligibility: visa_sponsorship not stated + weak score -> needs_confirmation
        job_unknown = {
            "title": "Platform Developer",
            "skills": ["Python", "Rust", "Go"],
            "visa_sponsorship": None,
            "location": "Austin",
        }
        unk_res = assess_fit(job_unknown, cand)
        assert unk_res.eligible is False
        assert unk_res.decision == "needs_confirmation"
        assert unk_res.unknown_requirements
        assert not unk_res.confirmed_failures

    def test_avoids_false_positive_from_unstated_skills_or_keyword_stuffing(self):
        job = {
            "title": "Backend Engineer",
            "skills": ["Python", "FastAPI"],
            "description": "Nice to have Kubernetes, Spark, Scala, Rust.",
            "location": "Remote",
            "remote": True,
        }
        cand = {
            "skills": ["Python", "FastAPI"],
            "years_experience": 3,
            "target_titles": ["Backend Engineer"],
            "remote_ok": True,
        }
        res = assess_fit(job, cand)
        assert res.breakdown["K"] == 100.0
        assert res.eligible is True


class TestDedup:
    def test_exact_requisition_id_match(self):
        a = JobIdentity(
            company_name="Acme Corp",
            job_title_normalized="software engineer",
            requisition_id="REQ-2026-42",
            canonical_url="https://boards.greenhouse.io/acme/jobs/1",
        )
        b = JobIdentity(
            company_name="Acme Corp",
            job_title_normalized="software engineer ii",
            requisition_id="REQ-2026-42",
            canonical_url="https://linkedin.com/jobs/view/999",
        )
        match = find_duplicate(b, [a], existing_app_ids=[11])
        assert match.is_duplicate is True
        assert match.stage == "exact"
        assert match.matched_application_id == 11

    def test_similar_titles_with_distinct_descriptions_not_duplicate(self):
        a = JobIdentity(
            company_name="Acme Corp",
            job_title_normalized="software engineer",
            location_normalized="bengaluru",
            employment_type="full_time",
            canonical_url="https://boards.greenhouse.io/acme/jobs/101",
            description="Build React TypeScript CSS accessibility frontend components design system",
        )
        b = JobIdentity(
            company_name="Acme Corp",
            job_title_normalized="software engineer",
            location_normalized="bengaluru",
            employment_type="full_time",
            canonical_url="https://boards.greenhouse.io/acme/jobs/102",
            description="Develop Rust kernel networking eBPF telemetry distributed storage consensus",
        )
        match = find_duplicate(b, [a], existing_app_ids=[5], threshold=0.82)
        assert match.is_duplicate is False
        assert match.stage == "none"


class TestScamDetector:
    def test_confirmed_scam_vs_non_fatal_warnings(self):
        scam = classify_scam({
            "title": "Remote Assistant",
            "description": "Processing fee required before training; wire transfer starter kit.",
        })
        assert scam.classification == ScamClassification.CONFIRMED_SCAM
        assert scam.auto_reject is True

        high_risk = classify_scam({
            "title": "Data Entry",
            "description": "Text interview via Telegram, no interview call, instant hire, $200/hr!",
            "email": "recruiter@gmail.com",
        })
        assert high_risk.classification == ScamClassification.HIGH_RISK
        assert high_risk.auto_reject is False

        review = classify_scam({
            "title": "Python Engineer",
            "description": "Apply now! Immediate start for fast-growing team.",
        })
        assert review.classification == ScamClassification.NEEDS_REVIEW
        assert review.auto_reject is False

        clean = classify_scam({
            "title": "Software Engineer",
            "company": "Stripe",
            "description": "Build payment APIs with Python and Go.",
            "email": "jobs@stripe.com",
        })
        assert clean.classification == ScamClassification.NO_OBVIOUS_WARNING
        assert clean.auto_reject is False
