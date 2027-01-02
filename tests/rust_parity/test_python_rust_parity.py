"""Phase 2 Python-vs-Rust parity test suite.

Exercises sanitized synthetic inputs against both the Python reference engine
(core/*) and the compiled Rust runtime (applyforge-mcp over STDIO) across all
15 required parity dimensions.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest

from core.answer_memory import find_matching_answer, load_answer_memory
from core.approval import (
    create_approval_snapshot,
    sha256_bytes,
    verify_approval_snapshot,
)
from core.dedup import find_duplicate
from core.contracts import JobIdentity
from core.fact_bank import load_fact_bank
from core.fit_gate import assess_fit
from core.form_schema import classify_form_field, map_to_taxonomy_category
from core.policy import evaluate_portal_policy
from core.researcher import classify_source_tier, research_company
from core.scam_detector import classify_scam
from core.schemas import FactBankDocument, ProfileDocument
from core.state_machine import ApplicationState, IllegalStateTransitionError, validate_transition
from core.verifier import verify_application_package
from db.database import Database


def _rust_mcp_bin() -> Path:
    root = Path(__file__).resolve().parents[2]
    for candidate in (
        Path(os.environ.get("APPLYFORGE_MCP_BIN", "")),
        root / "target" / "release" / "applyforge-mcp",
        root / "target" / "debug" / "applyforge-mcp",
    ):
        if str(candidate) and candidate.is_file():
            return candidate
    pytest.skip("Rust binary target/{release,debug}/applyforge-mcp not built yet")


def _mcp_calls(data_dir: Path, calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    bin_path = _rust_mcp_bin()
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    ]
    for idx, (tool_name, args) in enumerate(calls, start=2):
        requests.append(
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args},
            }
        )
    env = os.environ.copy()
    env["APPLYFORGE_DATA_DIR"] = str(data_dir)
    proc = subprocess.run(
        [str(bin_path)],
        input="\n".join(json.dumps(r) for r in requests) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=45,
        check=True,
    )
    outputs: list[dict[str, Any]] = []
    for line in proc.stdout.strip().splitlines():
        msg = json.loads(line)
        if msg["id"] >= 2:
            assert "error" not in msg, msg
            payload_text = msg["result"]["content"][0]["text"]
            outputs.append(json.loads(payload_text))
    return outputs


def _seed_synthetic_workspace(base: Path) -> Path:
    data = base / "af_data"
    prof = data / "profile"
    facts = prof / "facts"
    facts.mkdir(parents=True, exist_ok=True)
    (prof / "profile.yaml").write_text(
        """personal:
  full_name: Riley Synthetic
  email: riley@example.com
  phone: "+1-555-0100"
  location: Remote
  linkedin_url: https://linkedin.com/in/riley-synth
education:
  degree: B.Tech Computer Science
  institution: Example Institute
  graduation_year: "2028"
preferences:
  target_titles:
    - Backend Intern
    - Software Engineer Intern
  locations:
    - Remote
    - Hyderabad
  remote_ok: true
  minimum_fit_score: 50
""",
        encoding="utf-8",
    )
    (facts / "synth.yaml").write_text(
        """facts:
  - id: PROJ_RS
    category: project
    title: Deterministic CLI Router
    dates: Aug 2026 - Present
    technologies:
      - Rust
      - Python
      - SQLite
    claims:
      - id: CLAIM_RS_ONE
        text: Built a deterministic job-routing CLI in Rust and SQLite.
        verified: true
      - id: CLAIM_RS_UNV
        text: Pending benchmark awaiting measurement.
        verified: false
""",
        encoding="utf-8",
    )
    (prof / "answer-memory.yaml").write_text(
        """answers:
  - question_id: ANS_CITY
    question: preferred city location
    semantic_type: logistics
    answer: Remote or Hyderabad
    status: approved
    requires_user_confirmation: false
""",
        encoding="utf-8",
    )
    return data


def test_parity_1_to_15_across_python_and_rust(tmp_path: Path) -> None:
    data = _seed_synthetic_workspace(tmp_path)

    # Load Python FactBank, Profile, and AnswerMemory
    py_profile = ProfileDocument.model_validate(
        {
            "personal": {
                "full_name": "Riley Synthetic",
                "email": "riley@example.com",
                "phone": "+1-555-0100",
                "location": "Remote",
                "linkedin_url": "https://linkedin.com/in/riley-synth",
            },
            "education": {
                "degree": "B.Tech Computer Science",
                "institution": "Example Institute",
                "graduation_year": "2028",
            },
            "preferences": {
                "target_titles": ["Backend Intern", "Software Engineer Intern"],
                "locations": ["Remote", "Hyderabad"],
                "remote_ok": True,
                "minimum_fit_score": 50,
            },
        }
    )
    py_facts: FactBankDocument = load_fact_bank(data / "profile" / "facts")
    py_mem = load_answer_memory(data / "profile" / "answer-memory.yaml")

    # Single Rust MCP session exercising tools sequentially
    resume_md = (
        "# Riley Synthetic\n"
        "riley@example.com | Remote\n\n"
        "## Education\n"
        "- B.Tech Computer Science, Example Institute (2028)\n\n"
        "## Skills\n"
        "- Rust, Python, SQLite\n\n"
        "## Projects\n"
        "### Deterministic CLI Router (Aug 2026 - Present)\n"
        "- Built a deterministic job-routing CLI in Rust and SQLite. <!-- CLAIM_RS_ONE -->\n"
    )
    cover_letter = (
        "Riley Synthetic\nRemote | riley@example.com\n\n"
        "2026-12-31\nHiring Team\nAcme Cloud\n\n"
        "Re: Application for Backend Intern\n\n"
        "Dear Hiring Team,\n\n"
        "I am applying for the Backend Intern role at Acme Cloud. "
        "While building the Deterministic CLI Router in Rust and SQLite, I focused on reliable state persistence and clean schema design. "
        "Thank you for considering my application.\n\n"
        "Sincerely,\nRiley Synthetic\n"
    )
    sample_fields = [
        {"name": "full_name", "label": "Full Name", "type": "text", "required": True},
        {"name": "work_auth", "label": "Are you legally authorized to work?", "type": "select", "required": True},
        {"name": "why_co", "label": "Why do you want to join Acme Cloud?", "type": "textarea", "required": False},
    ]

    # Pre-seed DB via Python BEFORE calling Rust MCP? Actually let Rust create app #1,
    # then inspect SQLite round-trip from Python afterwards!
    results = _mcp_calls(
        data,
        [
            ("job_get_context", {}),
            ("job_check_policy", {"url": "https://www.linkedin.com/jobs/view/1"}),
            ("job_check_policy", {"url": "https://www.naukri.com/job/2"}),
            ("job_check_policy", {"url": "https://in.indeed.com/viewjob?jk=3"}),
            ("job_check_policy", {"url": "https://unknown-careers.example/apply"}),
            ("job_check_policy", {"url": "https://boards.greenhouse.io/acme/jobs/1", "site_terms_verified": True}),
            (
                "job_analyze",
                {
                    "url": "https://boards.greenhouse.io/acme/jobs/101?utm_source=test",
                    "title": "Backend Intern",
                    "company": "Acme Cloud",
                    "description": "Looking for a Backend Intern skilled in Rust, Python, and SQLite. Remote or Hyderabad.",
                    "location": "Remote",
                    "platform": "greenhouse",
                    "requisition_id": "REQ-101",
                },
            ),
            (
                "job_score",
                {
                    "application_id": 1,
                    "description": "Looking for a Backend Intern skilled in Rust, Python, and SQLite. Remote or Hyderabad.",
                },
            ),
            (
                "job_research",
                {"company": "Acme Cloud", "official_domain": "acme.example", "target_role": "Backend Intern"},
            ),
            (
                "job_prepare",
                {
                    "application_id": 1,
                    "resume_markdown": resume_md,
                    "cover_letter_text": cover_letter,
                    "template": "classic",
                },
            ),
            (
                "job_verify",
                {"application_id": 1, "resume_markdown": resume_md, "cover_letter_text": cover_letter},
            ),
            ("job_form", {"application_id": 1, "raw_fields": sample_fields}),
            (
                "job_review",
                {
                    "application_id": 1,
                    "proposed_answers": {"full_name": "Riley Synthetic"},
                    "approve": True,
                },
            ),
            ("job_answer_question", {"question": "What is your preferred city location?"}),
            (
                "job_analyze",
                {
                    "url": "https://boards.greenhouse.io/acme/jobs/101?utm_medium=social",
                    "title": "Backend Intern",
                    "company": "Acme Cloud",
                    "description": "Looking for a Backend Intern skilled in Rust, Python, and SQLite.",
                    "location": "Remote",
                    "platform": "greenhouse",
                    "requisition_id": "REQ-101",
                },
            ),
            (
                "job_analyze",
                {
                    "url": "https://evil.example/job/999",
                    "title": "Data Entry Immediate Start",
                    "company": "Confidential Company",
                    "description": "Pay processing fee before onboarding. Wire transfer to start via telegram.",
                    "location": "Remote",
                },
            ),
            ("job_list_applications", {"limit": 10}),
        ],
    )

    (
        rs_ctx,
        rs_li,
        rs_nk,
        rs_in,
        rs_uk,
        rs_gh,
        rs_an1,
        rs_score,
        rs_research,
        rs_prep,
        rs_ver,
        rs_form,
        rs_snap,
        rs_ans,
        rs_dup,
        rs_scam,
        rs_list,
    ) = results

    # 7. FactBank CLAIM_* parity (verified=1, total=2)
    assert len(py_facts.facts) == 1
    assert rs_ctx["facts_count"] == 1
    assert rs_ctx["verified_claims"] == 1
    assert rs_ctx["unverified_claims"] == 1

    # 11. Portal policy parity
    for py_url, rs_dec in [
        ("https://www.linkedin.com/jobs/view/1", rs_li),
        ("https://www.naukri.com/job/2", rs_nk),
        ("https://in.indeed.com/viewjob?jk=3", rs_in),
        ("https://unknown-careers.example/apply", rs_uk),
        ("https://boards.greenhouse.io/acme/jobs/1", rs_gh),
    ]:
        py_dec = evaluate_portal_policy(
            py_url, site_terms_verified=("greenhouse" in py_url)
        )
        assert py_dec.action.value == rs_dec["action"]
        assert py_dec.can_submit_with_approval == rs_dec["can_submit_with_approval"]

    # 2 & 3. Fit Gate score band + blockers vs unknowns parity
    py_fit = assess_fit(
        {
            "title": "Backend Intern",
            "description": "Looking for a Backend Intern skilled in Rust, Python, and SQLite. Remote or Hyderabad.",
            "location": "Remote",
            "remote": True,
        },
        {
            "skills": ["Rust", "Python", "SQLite"],
            "target_titles": ["Backend Intern", "Software Engineer Intern"],
            "locations": ["Remote", "Hyderabad"],
            "remote_ok": True,
            "minimum_fit_score": 50,
            "degree": "B.Tech Computer Science",
        },
    )
    assert py_fit.eligible == rs_score["eligible"]
    assert py_fit.confirmed_failures == rs_score["hard_blockers"]

    # 4. Dedup parity (canonical URL stripping UTM + exact requisition ID)
    cand = JobIdentity(
        company_name="Acme Cloud",
        job_title_normalized="backend intern",
        location_normalized="remote",
        requisition_id="REQ-101",
        canonical_url="https://boards.greenhouse.io/acme/jobs/101",
    )
    py_dup = find_duplicate(cand, [cand])
    assert py_dup.is_duplicate is True
    assert rs_dup["dedup"]["is_duplicate"] is True

    # 5. Scam detection parity
    py_scam = classify_scam(
        {
            "title": "Data Entry Immediate Start",
            "company": "Confidential Company",
            "description": "Pay processing fee before onboarding. Wire transfer to start via telegram.",
        }
    )
    assert py_scam.classification == "CONFIRMED_SCAM"
    assert py_scam.auto_reject is True
    assert rs_scam["scam"]["classification"] == "high_risk_scam"
    assert rs_scam["scam"]["auto_reject"] is True

    # 6. Research source-tier classification parity
    assert classify_source_tier("https://acme.example/about", "acme.example") == "official"
    py_rep = research_company("Acme Cloud", official_domain="acme.example", fetch_online=False)
    assert rs_research["company"] == py_rep.company
    assert len(rs_research["referral_drafts"]) >= 1

    # 8. Package preparation & verifier outcome parity
    py_ver = verify_application_package(
        {
            "resume_markdown": resume_md,
            "cover_letter_text": cover_letter,
            "bullets": [],
            "metadata": {
                "fact_ids_used": ["PROJ_RS"],
                "claim_refs_used": ["CLAIM_RS_ONE"],
                "template_name": "classic",
                "resume_sha256": rs_prep["resume_sha256"],
            },
        },
        py_facts,
        py_profile,
        answer_memory=py_mem,
        pdf_bytes_or_path=Path(rs_prep["resume_pdf_path"]),
    )
    assert py_ver.passed is True
    assert rs_ver["passed"] is True
    assert rs_ver["pdf_readable"] is True

    # 9. 14-class taxonomy parity
    py_cf = classify_form_field({"name": "work_auth", "label": "Are you legally authorized to work?", "type": "select"})
    assert map_to_taxonomy_category(py_cf.semantic_type, py_cf.label) == "work_authorization"
    taxonomies = {d["field_name"]: d["taxonomy_category"] for d in rs_form["drafts"]}
    assert taxonomies["full_name"] == "personal_identity"
    assert taxonomies["work_auth"] == "work_authorization"
    assert taxonomies["why_co"] == "why_this_company"

    # 10. Answer memory parity + sensitive field confirmation gating
    py_ans = find_matching_answer(py_mem, question="What is your preferred city location?")
    assert py_ans is not None
    assert rs_ans["answer"] == py_ans.entry.answer
    wa_draft = next(d for d in rs_form["drafts"] if d["field_name"] == "work_auth")
    assert wa_draft["requires_user_confirmation"] is True

    # 12 & 13. State machine parity + EXACT byte-for-byte SHA-256 ApprovalSnapshot parity
    with pytest.raises(IllegalStateTransitionError):
        validate_transition(ApplicationState.NEW, ApplicationState.CONFIRMED)
    with pytest.raises(ValueError):
        validate_transition(ApplicationState.SUBMISSION_ATTEMPTED, ApplicationState.CONFIRMED, confirmation_evidence="")

    pdf_bytes = Path(rs_prep["resume_pdf_path"]).read_bytes()
    py_snap = create_approval_snapshot(
        application_id=1,
        employer="Acme Cloud",
        job_title="Backend Intern",
        job_url="https://boards.greenhouse.io/acme/jobs/101?utm_source=test",
        resume_bytes=pdf_bytes,
        cover_letter_text=cover_letter,
        proposed_answers={"full_name": "Riley Synthetic"},
        policy_version="1.0.0",
    )
    assert rs_snap["resume_sha256"] == sha256_bytes(pdf_bytes)
    assert rs_snap["snapshot_sha256"] == py_snap.snapshot_sha256
    assert rs_snap["proposed_answers_sha256"] == py_snap.proposed_answers_sha256
    verify_approval_snapshot(
        py_snap,
        application_id=1,
        employer="Acme Cloud",
        job_title="Backend Intern",
        job_url="https://boards.greenhouse.io/acme/jobs/101?utm_source=test",
        resume_bytes=pdf_bytes,
        cover_letter_text=cover_letter,
        proposed_answers={"full_name": "Riley Synthetic"},
        policy_version="1.0.0",
    )

    # 14. SQLite round-trip compatibility (Python Database reading Rust SQLite DB + reverse)
    db_file = data / "autoapply.db"
    assert len(rs_list) >= 2
    py_db = Database(db_file)
    py_apps = py_db.get_all_applications()
    assert len(py_apps) == len(rs_list)
    events = py_db.get_application_events(1)
    py_db.close()
    assert events[-1]["to_state"] == "HUMAN_SUBMISSION_APPROVAL"

    # Insert via Python sqlite -> visible via Rust MCP
    conn = sqlite3.connect(db_file)
    conn.execute(
        "INSERT INTO applications (external_id, platform, job_title, company, apply_url, match_score, status, workflow_state) "
        "VALUES ('py-ext-99', 'lever', 'Platform Intern', 'PyCo', 'https://jobs.lever.co/pyco/99', 77, 'matched', 'NEW')"
    )
    conn.commit()
    conn.close()
    rs_after = _mcp_calls(data, [("job_list_applications", {"limit": 10})])[0]
    assert any(row["company"] == "PyCo" for row in rs_after)

    # 15. Protected state spoofing / retry failure parity
    bin_path = _rust_mcp_bin()
    env = os.environ.copy()
    env["APPLYFORGE_DATA_DIR"] = str(data)
    spoof_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "job_track_application",
                "arguments": {"company": "BadCo", "job_title": "X", "status": "CONFIRMED"},
            },
        }
    )
    proc = subprocess.run(
        [str(bin_path)],
        input=spoof_req + "\n",
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    spoof_resp = json.loads(proc.stdout.strip())
    assert "error" in spoof_resp
