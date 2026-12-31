"""Stage A/B dogfooding edge cases and security boundaries with synthetic fixtures only."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from bot.browser import _form_target_url, inspect_url_form_fields
from bot.search.web_ats import fetch_job_from_url, fetch_public_ats_questions
from config.settings import (
    AppConfig,
    BotConfig,
    LLMConfig,
    SearchCriteria,
    UserProfile,
    _save_config_raw,
)
from core.package_builder import get_default_config
from core.workflow import (
    _load_optional_answer_memory,
    _load_optional_fact_bank,
    _load_optional_profile,
    classify_workflow_failure,
    review_and_approve_application,
    run_guided_application_session,
)
from db.database import Database

POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason="POSIX permissions only apply on POSIX OSes")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode) & 0o777


def _write_synthetic_profile(data_dir: Path) -> Path:
    prof = data_dir / "profile"
    facts = prof / "facts"
    facts.mkdir(parents=True, exist_ok=True)
    (prof / "profile.yaml").write_text(
        "\n".join([
            "personal:",
            "  full_name: Avery Synthetic",
            "  email: avery@example.com",
            "  phone: '+1-555-0100'",
            "  location: Remote",
            "  linkedin_url: https://linkedin.com/in/avery-synthetic",
            "education:",
            "  degree: B.Tech Computer Science",
            "  institution: Example Institute",
            "  graduation_year: '2026'",
            "preferences:",
            "  work_types: [Internship, Full-time]",
            "  locations: [Remote]",
            "  minimum_fit_score: 50",
        ]),
        encoding="utf-8",
    )
    (facts / "projects.yaml").write_text(
        "\n".join([
            "facts:",
            "  - id: PROJ_SYNTH",
            "    category: project",
            "    title: Synthetic Task Queue",
            "    dates: Jan 2026 - Apr 2026",
            "    technologies: [Python, FastAPI, PostgreSQL]",
            "    claims:",
            "      - id: CLAIM_SYNTH",
            "        text: Built a Python FastAPI job scheduler backed by PostgreSQL workers.",
            "        verified: true",
            "        evidence:",
            "          - type: repository",
            "            reference: https://example.com/avery/task-queue",
        ]),
        encoding="utf-8",
    )
    (prof / "answer-memory.yaml").write_text("answers: []\n", encoding="utf-8")
    return data_dir


def _synthetic_session_kwargs(data_dir: Path) -> dict:
    return {
        "job_url": "https://careers.example.com/openings/backend-intern",
        "jd_text": "Software Engineer Intern\nRequirements: Python, FastAPI, PostgreSQL backend APIs. Remote.\n",
        "company": "ExampleCo",
        "job_title": "Software Engineer Intern",
        "location": "Remote",
        "resume_markdown": (
            "# Avery Synthetic\n"
            "avery@example.com\n\n"
            "## Summary\nBackend engineering candidate.\n\n"
            "## Skills\n- Technical Skills: Python, FastAPI, PostgreSQL\n\n"
            "## Projects\n### Synthetic Task Queue\n"
            "- Built a Python FastAPI job scheduler backed by PostgreSQL workers.\n\n"
            "## Education\n- B.Tech Computer Science | Example Institute | 2026\n"
        ),
        "cover_letter_text": (
            "Dear Hiring Team,\n\n"
            "I built backend services using Python, FastAPI and PostgreSQL.\n\n"
            "Sincerely,\nAvery Synthetic\n"
        ),
        "raw_fields": [
            {"name": "github", "label": "GitHub URL", "type": "url", "required": False},
        ],
        "mode": "dry-run",
        "data_dir": data_dir,
    }


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://jobs.lever.co/acme/abc-123", "https://jobs.lever.co/acme/abc-123/apply"),
        ("https://jobs.lever.co/acme/abc-123/", "https://jobs.lever.co/acme/abc-123/apply"),
        (
            "https://jobs.lever.co/acme/abc-123?utm_source=newsletter",
            "https://jobs.lever.co/acme/abc-123/apply?utm_source=newsletter",
        ),
        ("https://jobs.lever.co/acme/abc-123/apply", "https://jobs.lever.co/acme/abc-123/apply"),
        ("https://jobs.lever.co/acme", "https://jobs.lever.co/acme"),
        ("https://jobs.ashbyhq.com/acme/abc-123", "https://jobs.ashbyhq.com/acme/abc-123/application"),
        ("https://jobs.ashbyhq.com/acme/abc-123/application", "https://jobs.ashbyhq.com/acme/abc-123/application"),
        ("https://careers.example.com/apply/1", "https://careers.example.com/apply/1"),
    ],
)
def test_form_target_url_routes_ats_postings_idempotently(url: str, expected: str) -> None:
    assert _form_target_url(url) == expected


@pytest.mark.parametrize(
    "marker",
    [
        "cf-browser-verification",
        "Just a moment...",
        "Verify you are human",
        "g-recaptcha",
        "hcaptcha",
        "turnstile",
    ],
)
def test_inspect_url_form_fields_pauses_for_human_handoff_on_challenges(marker: str) -> None:
    fake_page = MagicMock()
    fake_page.goto.return_value = SimpleNamespace(status=200)
    fake_page.inner_text.return_value = f"Security check: {marker}"

    with patch("bot.browser.BrowserManager") as manager_cls:
        manager_cls.return_value.get_page.return_value = fake_page
        out = inspect_url_form_fields(
            "https://jobs.lever.co/acme/abc-123",
            config=get_default_config(),
            site_terms_verified=True,
        )

    assert out["blocked"] is True
    assert out["action"] == "human_handoff"
    assert out["fields"] == []
    assert "human handoff" in out["reason"]
    fake_page.goto.assert_called_once_with(
        "https://jobs.lever.co/acme/abc-123/apply", wait_until="domcontentloaded"
    )
    fake_page.evaluate.assert_not_called()


@pytest.mark.parametrize("status", [401, 403, 429])
def test_inspect_url_form_fields_stops_on_gate_status(status: int) -> None:
    fake_page = MagicMock()
    fake_page.goto.return_value = SimpleNamespace(status=status)

    with patch("bot.browser.BrowserManager") as manager_cls:
        manager_cls.return_value.get_page.return_value = fake_page
        out = inspect_url_form_fields(
            "https://boards.greenhouse.io/acme/jobs/1",
            config=get_default_config(),
            site_terms_verified=True,
        )

    assert out["blocked"] is True
    assert out["action"] == "stop"
    assert f"HTTP {status}" in out["reason"]
    assert out["fields"] == []
    fake_page.inner_text.assert_not_called()
    fake_page.evaluate.assert_not_called()


@pytest.mark.parametrize(
    ("url", "expected_action"),
    [
        ("https://www.linkedin.com/jobs/view/12345", "prepare_only"),
        ("https://www.naukri.com/job-listings-12345", "prepare_only"),
        ("https://www.indeed.com/viewjob?jk=12345", "no_automated_apply"),
        ("https://unknown.example.com/jobs/12345", "manual_handoff"),
    ],
)
def test_inspect_url_form_fields_enforces_policy_before_browser_launch(
    url: str, expected_action: str
) -> None:
    with patch("bot.browser.BrowserManager") as manager_cls:
        out = inspect_url_form_fields(url, config=get_default_config(), site_terms_verified=True)

    assert out["blocked"] is True
    assert out["action"] == expected_action
    assert out["fields"] == []
    manager_cls.assert_not_called()


def _fake_ats_response(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(
        ok=True,
        status_code=200,
        text="",
        raise_for_status=lambda: None,
        json=lambda: payload,
    )


def test_custom_gh_jid_job_and_questions_parsing() -> None:
    calls: list[str] = []
    job_payload = {
        "title": "Backend Engineer",
        "company_name": "Databricks Synthetic",
        "location": {"name": "Remote"},
        "content": "<p>Build <b>data</b> systems.</p>",
        "absolute_url": "https://careers.databricks.com/en/jobs/openings?gh_jid=98765",
        "updated_at": "2026-12-01",
    }
    questions_payload = {
        "questions": [{
            "label": "Are you authorized to work in the US?",
            "required": True,
            "fields": [{
                "name": "question_1",
                "type": "multi_value_single_select",
                "values": [{"label": "Yes"}, {"label": "No"}],
            }],
        }]
    }

    def _get(url: str, **kwargs) -> SimpleNamespace:
        calls.append(url)
        payload = questions_payload if "questions=true" in url else job_payload
        return _fake_ats_response(payload)

    url = "https://careers.databricks.com/en/jobs/openings?gh_jid=98765&utm_source=newsletter"
    with patch("bot.search.web_ats.requests.get", side_effect=_get):
        job = fetch_job_from_url(url)
        questions = fetch_public_ats_questions(url)

    assert calls == [
        "https://boards-api.greenhouse.io/v1/boards/databricks/jobs/98765",
        "https://boards-api.greenhouse.io/v1/boards/databricks/jobs/98765?questions=true",
    ]
    assert job.platform == "greenhouse"
    assert job.external_id == "gh-databricks-98765"
    assert job.title == "Backend Engineer"
    assert job.location == "Remote"
    assert "Build data systems." in job.description
    assert "<p>" not in job.description
    assert questions == [{
        "name": "question_1",
        "label": "Are you authorized to work in the US?",
        "type": "select",
        "required": True,
        "options": ["Yes", "No"],
    }]


def test_lever_lists_sections_are_included_in_description() -> None:
    calls: list[str] = []
    payload = {
        "text": "Backend Engineer",
        "description": "<p>Design APIs.</p>",
        "categories": {"location": "Remote"},
        "hostedUrl": "https://jobs.lever.co/acme/backend-123",
        "createdAt": 1767225600000,
        "lists": [
            {"text": "Requirements", "content": "<ul><li>Python</li><li>PostgreSQL</li></ul>"},
            "ignore non-dict list entry",
            {"text": "", "content": ""},
        ],
    }

    def _get(url: str, **kwargs) -> SimpleNamespace:
        calls.append(url)
        return _fake_ats_response(payload)

    with patch("bot.search.web_ats.requests.get", side_effect=_get):
        job = fetch_job_from_url("https://jobs.lever.co/acme/backend-123")

    assert calls == ["https://api.lever.co/v0/postings/acme/backend-123"]
    assert job.platform == "lever"
    assert job.external_id == "lever-acme-backend-123"
    assert job.location == "Remote"
    assert "Design APIs." in job.description
    assert "Requirements" in job.description
    assert "Python" in job.description
    assert "PostgreSQL" in job.description
    assert "<li>" not in job.description


def test_retrieval_403_records_safe_dogfooding_failure(tmp_path: Path) -> None:
    data_dir = _write_synthetic_profile(tmp_path / "data")
    db = Database(data_dir / "autoapply.db")
    gated_url = "https://careers.example.com/gated/403-role"

    with patch(
        "bot.search.web_ats.requests.get",
        return_value=SimpleNamespace(status_code=403, ok=False, text=""),
    ):
        out = run_guided_application_session(db, job_url=gated_url, data_dir=data_dir)

    assert out["stage"] == "retrieval"
    assert out["application_id"] is None
    assert out["workflow_state"] == "NEW"
    failure = out["failure"]
    assert failure == classify_workflow_failure("retrieval", failure["failure_root_cause"])
    assert "403" in failure["failure_root_cause"]
    assert failure["retry_safe"] is False
    assert failure["user_intervention_required"] is True
    assert failure["invalidates_previous_approval"] is False
    assert "--jd-file" in failure["recovery_action"]

    logs = db.get_dogfooding_logs()
    assert len(logs) == 1
    log = logs[0]
    assert log["stage"] == "retrieval"
    assert log["failure_stage"] == "retrieval"
    assert "403" in (log["failure_root_cause"] or "")
    assert log["retry_safe"] is False
    assert log["user_intervention_required"] is True
    assert log["invalidates_previous_approval"] is False
    assert log["verification_passed"] is None
    assert log["workflow_state"] == "NEW"


def test_failed_verification_invalidates_existing_approval_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = _write_synthetic_profile(tmp_path / "data")
    monkeypatch.setenv("APPLYFORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    db = Database(data_dir / "autoapply.db")
    kwargs = _synthetic_session_kwargs(data_dir)

    first = run_guided_application_session(db, **kwargs)
    app_id = first["application_id"]
    assert app_id is not None
    assert first["verification"]["report"]["passed"] is True

    approved = review_and_approve_application(db, app_id, approve=True)
    snap = approved["approval_snapshot"]
    assert snap is not None
    assert db.get_latest_approval_snapshot(app_id).approval_status == "approved"

    failed_report = {
        "report": {"passed": False, "summary": "FactBank mismatch: synthetic provenance check"},
    }
    with patch("core.workflow.verify_application", return_value=failed_report):
        second = run_guided_application_session(db, **kwargs)

    assert second["application_id"] == app_id
    assert second["verification"]["report"]["passed"] is False
    assert db.get_latest_approval_snapshot(app_id).approval_status == "invalidated"
    assert db.is_snapshot_consumed_or_revoked(snap["snapshot_sha256"]) == (
        True,
        "Approval snapshot replay blocked: status is 'invalidated'",
    )

    latest = db.get_latest_dogfooding_log(app_id)
    assert latest is not None
    assert latest["verification_passed"] is False
    assert latest["failure_stage"] == "verify"
    assert latest["invalidates_previous_approval"] is True
    assert latest["retry_safe"] is True


@POSIX_ONLY
def test_dogfooding_artifacts_enforce_0600_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "private_data"
    data_dir.mkdir(mode=0o755)
    monkeypatch.setenv("APPLYFORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setattr("config.settings.get_data_dir", lambda: data_dir)

    db_path = data_dir / "autoapply.db"
    db = Database(db_path)
    assert _mode(data_dir) == 0o700
    assert _mode(db_path) == 0o600

    cfg = AppConfig(
        profile=UserProfile(
            first_name="Avery",
            last_name="Synthetic",
            email="avery@example.com",
            phone="5550100",
            city="Remote",
            state="",
            bio="Backend engineer.",
        ),
        search_criteria=SearchCriteria(job_titles=["Backend Engineer"], locations=["Remote"]),
        bot=BotConfig(),
        llm=LLMConfig(),
    )
    _save_config_raw(cfg, strip_api_key=True)
    assert _mode(data_dir / "config.json") == 0o600

    _write_synthetic_profile(data_dir)
    example_yaml = data_dir / "profile" / "profile.example.yaml"
    example_yaml.write_text("personal: {}\n", encoding="utf-8")
    for path in (
        data_dir / "profile" / "profile.yaml",
        data_dir / "profile" / "facts" / "projects.yaml",
        data_dir / "profile" / "answer-memory.yaml",
        example_yaml,
    ):
        path.chmod(0o644)

    assert _load_optional_profile(data_dir / "profile" / "profile.yaml") is not None
    assert _load_optional_fact_bank(data_dir / "profile" / "facts") is not None
    assert _load_optional_answer_memory(data_dir / "profile" / "answer-memory.yaml") is not None

    assert _mode(data_dir / "profile") == 0o700
    assert _mode(data_dir / "profile" / "facts") == 0o700
    assert _mode(data_dir / "profile" / "profile.yaml") == 0o600
    assert _mode(data_dir / "profile" / "facts" / "projects.yaml") == 0o600
    assert _mode(data_dir / "profile" / "answer-memory.yaml") == 0o600
    assert _mode(example_yaml) == 0o644

    out = run_guided_application_session(db, **_synthetic_session_kwargs(data_dir))
    assert out["verification"]["report"]["passed"] is True
    paths = out["package"]["paths"]
    for key in (
        "resume_md_path",
        "resume_tex_path",
        "resume_pdf_path",
        "cover_letter_txt_path",
        "cover_letter_tex_path",
        "cover_letter_pdf_path",
    ):
        assert _mode(Path(paths[key])) == 0o600
    assert _mode(Path(paths["resume_pdf_path"]).with_suffix(".bundle.json")) == 0o600
    assert _mode(db_path) == 0o600
