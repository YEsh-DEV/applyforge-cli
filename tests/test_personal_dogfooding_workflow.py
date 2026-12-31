"""Tests for personal dogfooding guided CLI session, failure logs, and ATS URL inspection."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

import cli
from bot.browser import inspect_url_form_fields
from bot.search.web_ats import fetch_job_from_url, fetch_public_ats_questions
from core.workflow import (
    classify_workflow_failure,
    get_application_review_bundle,
    get_profile_summary,
    run_guided_application_session,
)
from db.database import Database


def _write_synthetic_profile(root: Path) -> Path:
    prof_dir = root / "profile"
    facts_dir = prof_dir / "facts"
    facts_dir.mkdir(parents=True, exist_ok=True)
    (prof_dir / "profile.yaml").write_text(
        "\n".join([
            "personal:",
            "  full_name: Riley Synthetic",
            "  email: riley@example.com",
            "  phone: '+1-555-0100'",
            "  location: Remote",
            "  linkedin_url: https://linkedin.com/in/riley-synthetic",
            "education:",
            "  degree: B.Tech Computer Science",
            "  institution: Example Institute",
            "  graduation_year: '2026'",
            "preferences:",
            "  work_types: [Internship, Full-time]",
            "  locations: [Remote, Bengaluru]",
            "  minimum_fit_score: 50",
        ]),
        encoding="utf-8",
    )
    (facts_dir / "projects.yaml").write_text(
        "\n".join([
            "facts:",
            "  - id: PROJ_API",
            "    category: project",
            "    title: Distributed Task Queue",
            "    dates: Jan 2026 - Apr 2026",
            "    technologies: [Python, FastAPI, PostgreSQL]",
            "    claims:",
            "      - id: CLAIM_SYN_API",
            "        text: Built a Python FastAPI job scheduler backed by PostgreSQL workers.",
            "        verified: true",
            "        evidence:",
            "          - type: repository",
            "            reference: https://example.com/riley/task-queue",
        ]),
        encoding="utf-8",
    )
    (prof_dir / "answer-memory.yaml").write_text(
        "\n".join([
            "answers:",
            "  - question_id: github_url",
            "    question: GitHub URL",
            "    semantic_type: portfolio",
            "    answer: https://github.com/example-riley",
            "    status: approved",
            "    requires_user_confirmation: false",
            "  - question_id: work_auth_canada",
            "    question: Are you legally authorized to work in Canada?",
            "    semantic_type: work_authorization",
            "    answer: null",
            "    status: requires_confirmation",
            "    requires_user_confirmation: true",
        ]),
        encoding="utf-8",
    )
    return root


def test_fetch_ashby_and_greenhouse_questions() -> None:
    ashby_resp = MagicMock(ok=True)
    ashby_resp.json.return_value = {
        "jobs": [{
            "id": "abc-123",
            "title": "Software Engineering Intern",
            "location": "Remote",
            "descriptionHtml": "<p>Python and FastAPI internship</p>",
            "jobUrl": "https://jobs.ashbyhq.com/exampleco/abc-123",
            "publishedAt": "2026-12-01",
        }]
    }
    gh_q_resp = MagicMock(ok=True)
    gh_q_resp.json.return_value = {
        "questions": [{
            "label": "Are you authorized to work in the US?",
            "required": True,
            "fields": [{"name": "question_1", "type": "multi_value_single_select", "values": [{"label": "Yes"}, {"label": "No"}]}],
        }]
    }

    with patch("bot.search.web_ats.requests.get", return_value=ashby_resp):
        job = fetch_job_from_url("https://jobs.ashbyhq.com/exampleco/abc-123")
        assert job.platform == "ashby"
        assert job.title == "Software Engineering Intern"
        assert "FastAPI" in job.description

    with patch("bot.search.web_ats.requests.get", return_value=gh_q_resp):
        qs = fetch_public_ats_questions("https://job-boards.greenhouse.io/exampleco/jobs/999")
        assert len(qs) == 1
        assert qs[0]["options"] == ["Yes", "No"]


def test_database_migration_and_redacted_dogfooding_log(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            external_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            job_title TEXT NOT NULL,
            company TEXT NOT NULL,
            location TEXT,
            salary TEXT,
            apply_url TEXT NOT NULL,
            match_score INTEGER NOT NULL,
            resume_path TEXT,
            cover_letter_path TEXT,
            cover_letter_text TEXT,
            status TEXT NOT NULL DEFAULT 'discovered',
            error_message TEXT,
            applied_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            notes TEXT
        )
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    log_id = db.save_dogfooding_log(
        job_url="https://boards.greenhouse.io/acme/jobs/1",
        company="Acme",
        job_title="Backend Intern",
        portal="greenhouse",
        failure_stage="retrieval",
        failure_root_cause="HTTP 403 while passing nvapi-1234567890abcdef1234567890",
        retry_safe=False,
        user_intervention_required=True,
        recovery_action="Open URL in browser and pass --jd-file",
    )
    assert log_id > 0
    rows = db.get_dogfooding_logs()
    assert len(rows) == 1
    assert "nvapi-1234567890" not in (rows[0]["failure_root_cause"] or "")
    assert rows[0]["retry_safe"] is False
    assert rows[0]["user_intervention_required"] is True


def test_guided_session_and_cli_commands(tmp_path: Path, monkeypatch) -> None:
    data_dir = _write_synthetic_profile(tmp_path / "data")
    monkeypatch.setenv("APPLYFORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")

    jd_file = tmp_path / "jd.txt"
    jd_file.write_text(
        "Software Engineer Intern\nRequirements: Python, FastAPI, PostgreSQL backend APIs. Remote.\n",
        encoding="utf-8",
    )

    db = Database(data_dir / "autoapply.db")
    session = run_guided_application_session(
        db,
        job_url="https://boards.greenhouse.io/exampleco/jobs/42",
        jd_text=jd_file.read_text(encoding="utf-8"),
        company="ExampleCo",
        job_title="Software Engineer Intern",
        location="Remote",
        raw_fields=[
            {"name": "github", "label": "GitHub URL", "type": "url", "required": False},
            {"name": "canada_auth", "label": "Are you legally authorized to work in Canada?", "type": "select", "required": True, "options": ["Yes", "No"]},
        ],
        mode="dry-run",
        approve=True,  # dry-run must never finalize submission approval
        data_dir=data_dir,
    )

    assert session["application_id"] is not None
    assert session["workflow_state"] == "APPLICATION_READY"
    assert session["verification"]["report"]["passed"] is True
    assert session["review"]["approval_snapshot"] is None
    logs = db.get_dogfooding_logs(application_id=session["application_id"])
    assert len(logs) == 1
    assert "[REDACTED_SENSITIVE]" in (logs[0]["form_fields_json"] or "")

    summary = get_profile_summary(data_dir)
    assert summary["fact_bank"]["verified_claims"] == 1
    assert summary["answer_memory"]["total_entries"] == 2

    bundle = get_application_review_bundle(db, session["application_id"])
    assert bundle["verification"]["passed"] is True

    runner = CliRunner()
    res_status = runner.invoke(cli.cli, ["status"])
    assert res_status.exit_code == 0
    assert "Profile & FactBank" in res_status.output

    res_prof = runner.invoke(cli.cli, ["profile", "show"])
    assert res_prof.exit_code == 0
    assert "Riley Synthetic" in res_prof.output

    res_rev = runner.invoke(cli.cli, ["application", "review", str(session["application_id"]), "--json"])
    assert res_rev.exit_code == 0
    parsed = json.loads(res_rev.output)
    assert parsed["application"]["company"] == "ExampleCo"

    res_rep = runner.invoke(cli.cli, ["dogfood-report", "--format", "json"])
    assert res_rep.exit_code == 0
    assert "ExampleCo" in res_rep.output

    # Test guided CLI invocation with --jd-file
    res_cli = runner.invoke(
        cli.cli,
        [
            "apply",
            "https://linkedin.com/jobs/view/987654",
            "--jd-file",
            str(jd_file),
            "--company",
            "LinkedInTestCo",
            "--title",
            "Backend Intern",
            "--mode",
            "dry-run",
        ],
    )
    assert res_cli.exit_code == 0
    assert "ApplyForge · Application session" in res_cli.output
    assert "Not yet submitted" in res_cli.output


def test_failure_classification_and_browser_policy_block(tmp_path: Path) -> None:
    sub_fail = classify_workflow_failure("submit", "Submission timeout -> UNKNOWN")
    assert sub_fail["retry_safe"] is False
    assert sub_fail["invalidates_previous_approval"] is True

    # LinkedIn must block browser inspection cleanly via policy before launching Playwright
    blocked = inspect_url_form_fields("https://www.linkedin.com/jobs/view/12345")
    assert blocked["blocked"] is True
    assert blocked["action"] == "prepare_only"

    # Simulated 403 inspection on a permitted ATS portal must return STOP without raising
    fake_page = MagicMock()
    fake_page.goto.return_value = SimpleNamespace(status=403)
    with patch("bot.browser.BrowserManager.get_page", return_value=fake_page), patch("bot.browser.BrowserManager.close"):
        out = inspect_url_form_fields("https://boards.greenhouse.io/exampleco/jobs/1", site_terms_verified=True)
        assert out["blocked"] is True
        assert out["action"] == "stop"


def test_verifier_exchange_date_and_compound_tech_aliases() -> None:
    from core.contracts import DocumentBuildMetadata, TailoredBullet, TailoredDocumentBundle
    from core.schemas import CandidatePreferences, EducationSummary, PersonalInfo, ProfileDocument
    from core.verifier import verify_application_package

    profile = ProfileDocument(
        personal=PersonalInfo(full_name="Riley Synthetic", email="riley@example.com"),
        education=EducationSummary(degree="B.Tech Computer Science", institution="Example Institute", graduation_year="2028"),
        preferences=CandidatePreferences(),
    )
    facts = {
        "facts": [{
            "id": "PROJ_API",
            "category": "project",
            "title": "API Service",
            "technologies": ["REST APIs", "Python"],
            "claims": [{"id": "CLAIM_1", "text": "Built backend endpoints with Python.", "verified": True}],
        }]
    }
    resume_md = (
        "# Riley Synthetic\n"
        "riley@example.com\n\n"
        "## Summary\nBackend engineering candidate.\n\n"
        "## Skills\n- Technical Skills: REST APIs, Python\n\n"
        "## Projects\n### API Service\n- Built backend endpoints with Python.\n\n"
        "## Education\n- B.Tech Computer Science | Example Institute | 2028\n"
        "- Exchange Institute — Semester Exchange Program — Mar 2026 - Aug 2026\n"
    )
    bundle = TailoredDocumentBundle(
        resume_markdown=resume_md,
        cover_letter_text="Dear Hiring Team,\n\nI built backend services using Python.\n\nSincerely,\nRiley Synthetic\n",
        bullets=[
            TailoredBullet(
                text="Built backend endpoints with Python.",
                claim_refs=["CLAIM_1"],
                fact_ids=["PROJ_API"],
                technologies_used=["REST APIs", "Python"],
            )
        ],
        metadata=DocumentBuildMetadata(),
    )
    rep = verify_application_package(bundle, facts, profile=profile)
    assert rep.passed is True, rep.issues
