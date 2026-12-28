"""End-to-end Phases 1-5 integration tests via core.workflow, CLI, and MCP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

import cli
import mcp_server
from core.approval import ApprovalSnapshot, sha256_bytes
from core.policy import POLICY_VERSION
from core.state_machine import ApplicationState
from core.submission_controller import execute_controlled_submission
from db.database import Database


def test_full_end_to_end_cli_and_mcp_workflow(tmp_path, monkeypatch):
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("cli.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("mcp_server.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("core.package_builder.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("config.settings._check_keyring", lambda: False)

    runner = CliRunner()
    assert runner.invoke(
        cli.cli,
        ["init", "--first-name", "Ex", "--last-name", "Candidate", "--email", "ex@example.com", "--phone", "5550100"],
    ).exit_code == 0

    # Seed verified fact bank + profile YAML inside tmp_path/profile/
    prof_dir = tmp_path / "profile"
    facts_dir = prof_dir / "facts"
    facts_dir.mkdir(parents=True, exist_ok=True)
    (prof_dir / "profile.yaml").write_text(
        'personal:\n  full_name: "Ex Candidate"\n  email: "ex@example.com"\n  phone: "5550100"\npreferences:\n  locations: ["Remote"]\n  work_types: ["full_time"]\n',
        encoding="utf-8",
    )
    (facts_dir / "skills.yaml").write_text(
        'facts:\n  - id: "SKILL_001"\n    category: "skill"\n    title: "Backend Stack"\n    technologies: ["Python", "SQL"]\n    claims:\n      - id: "CLAIM_001"\n        text: "Built Python and SQL backend services"\n        evidence:\n          - type: "repo"\n            reference: "ex/backend"\n        verified: true\n',
        encoding="utf-8",
    )

    jd_file = tmp_path / "jd.txt"
    jd_file.write_text("Seeking Backend Engineer with Python and SQL experience.", encoding="utf-8")

    # 1. CLI analyze (NEW -> ANALYZED)
    with patch("core.liveness.check_job_liveness", return_value=type("L", (), {"status": "open", "vendor": "greenhouse", "reason": "ok"})()):
        res_an = runner.invoke(
            cli.cli,
            [
                "analyze",
                "--url", "https://boards.greenhouse.io/example/jobs/101",
                "--title", "Backend Engineer",
                "--company", "Example Corp",
                "--location", "Remote",
                "--jd-file", str(jd_file),
                "--requisition-id", "REQ-101",
            ],
        )
    assert res_an.exit_code == 0, res_an.output
    an_data = json.loads(res_an.output)
    app_id = an_data["application_id"]
    assert app_id >= 1
    assert an_data["workflow_state"] == "ANALYZED"

    # 2. MCP job_score (ANALYZED -> FIT_APPROVED)
    sc_data = json.loads(
        mcp_server.job_score(
            app_id,
            description="Backend Engineer Python SQL",
            skills=[],
            min_score=40,
        )
    )
    assert sc_data["workflow_state"] == "FIT_APPROVED"

    # 3. CLI research
    res_rs = runner.invoke(
        cli.cli,
        ["research", "--company", "Example Corp", "--domain", "example.com", "--role", "Backend Engineer"],
    )
    assert res_rs.exit_code == 0, res_rs.output
    assert "Example Corp" in res_rs.output

    # 4. CLI prepare (FIT_APPROVED -> DOCUMENTS_GENERATED)
    md_file = tmp_path / "resume.md"
    md_file.write_text(
        "# Ex Candidate\n\n## Summary\nBackend Engineer.\n\n"
        "## Experience\n### Example | Remote\n**Backend Engineer** | 2024 - 2025\n"
        "- Built Python and SQL backend services\n\n"
        "## Skills\nPython, SQL\n",
        encoding="utf-8",
    )
    cl_file = tmp_path / "cover.txt"
    cl_file.write_text("Excited to contribute Python and SQL systems engineering.", encoding="utf-8")
    with patch("core.latex_compiler.find_latex_compiler", return_value=None):
        res_prep = runner.invoke(
            cli.cli,
            ["prepare", "--job-id", str(app_id), "--resume-md", str(md_file), "--cover-letter-file", str(cl_file)],
        )
    assert res_prep.exit_code == 0, res_prep.output
    prep_data = json.loads(res_prep.output)
    assert prep_data["workflow_state"] == "DOCUMENTS_GENERATED"
    assert Path(prep_data["paths"]["resume_pdf_path"]).exists()

    # 5. MCP job_verify (DOCUMENTS_GENERATED -> DOCUMENTS_VERIFIED)
    ver_data = json.loads(
        mcp_server.job_verify(
            app_id,
            resume_markdown=md_file.read_text(encoding="utf-8"),
            cover_letter_text=cl_file.read_text(encoding="utf-8"),
        )
    )
    assert ver_data["report"]["passed"] is True
    assert ver_data["workflow_state"] == "DOCUMENTS_VERIFIED"

    # 6. CLI form + MCP job_form
    fields_file = tmp_path / "fields.json"
    fields_file.write_text(
        json.dumps([
            {"name": "email", "label": "Email", "type": "text"},
            {"name": "work_auth", "label": "Are you authorized to work?", "type": "radio", "required": True},
        ]),
        encoding="utf-8",
    )
    res_form = runner.invoke(cli.cli, ["form", "--job-id", str(app_id), "--fields-json", str(fields_file)])
    assert res_form.exit_code == 0, res_form.output
    form_data = json.loads(res_form.output)
    assert form_data["handoff"]["auto_submitted"] is False
    assert form_data["form_plan"]["unresolved_count"] >= 1

    # 7. CLI review --approve (DOCUMENTS_VERIFIED -> HUMAN_SUBMISSION_APPROVAL)
    res_rev = runner.invoke(cli.cli, ["review", "--job-id", str(app_id), "--approve"])
    assert res_rev.exit_code == 0, res_rev.output
    rev_data = json.loads(res_rev.output)
    assert rev_data["workflow_state"] == "HUMAN_SUBMISSION_APPROVAL"

    # 8. Controlled submission boundary -> CONFIRMED
    db = Database(tmp_path / "autoapply.db")
    snap = ApprovalSnapshot(**rev_data["approval_snapshot"])
    pdf_bytes = Path(prep_data["paths"]["resume_pdf_path"]).read_bytes()
    persisted_ver = db.get_latest_verification_report(app_id)
    assert persisted_ver is not None
    assert persisted_ver["passed"] is True
    assert persisted_ver["deterministic_passed"] is True
    assert persisted_ver["resume_sha256"] == sha256_bytes(pdf_bytes)
    sub = execute_controlled_submission(
        db=db,
        application_id=app_id,
        employer="Example Corp",
        job_title="Backend Engineer",
        job_url="https://boards.greenhouse.io/example/jobs/101",
        platform="greenhouse",
        resume_bytes=pdf_bytes,
        cover_letter_text=cl_file.read_text(encoding="utf-8"),
        proposed_answers={},
        snapshot=snap,
        human_approved=True,
        submit_fn=lambda: (True, "conf-gh-101"),
        site_terms_verified=True,
    )
    assert sub.submitted is True
    assert sub.final_state == ApplicationState.CONFIRMED
    assert snap.policy_version == POLICY_VERSION

    # 9. CLI history smoke test
    res_hist = runner.invoke(cli.cli, ["history"])
    assert res_hist.exit_code == 0
    assert "CONFIRMED" in res_hist.output


def test_mcp_tool_registry_smoke():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    expected = {
        "job_get_context",
        "job_check_policy",
        "job_search_public_ats",
        "job_fetch_url",
        "job_check_liveness",
        "job_render_latex_package",
        "job_tailor_with_api",
        "job_answer_question",
        "job_track_application",
        "job_list_applications",
        "job_analyze",
        "job_score",
        "job_research",
        "job_prepare",
        "job_verify",
        "job_form",
        "job_review",
    }
    assert expected.issubset(names)
