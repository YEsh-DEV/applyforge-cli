"""Thin MCP server adapter exposing ApplyForge Core tools via STDIO.

Business logic, LaTeX rendering, policy checks, and security validation live
in ApplyForge Core (`core/`). This module provides strictly typed, narrowly
scoped MCP tools with no secret leakage.
"""

from __future__ import annotations

import json
import uuid

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from bot.search.base import RawJob
from bot.search.web_ats import WebATSSearcher, fetch_job_from_url
from config.settings import get_data_dir
from core.ai_engine import check_ai_available, generate_documents
from core.filter import ScoredJob, score_job
from core.liveness import check_job_liveness
from core.package_builder import (
    get_default_config,
    get_non_secret_context,
    get_profile_dirs,
    render_latex_package,
)
from core.policy import evaluate_portal_policy
from core.qa_engine import answer_screening_question
from core.security_guard import wrap_untrusted_content
from core.state_machine import ApplicationState
from db.database import Database

# Workflow lifecycle states (core.state_machine.ApplicationState) are advanced
# exclusively by the state machine / workflow layer with proper confirmation
# evidence and legal transitions. They must never be spoofed as a manual
# ``status`` through this tracking tool.
_WORKFLOW_LIFECYCLE_STATES: frozenset[str] = frozenset(
    state.value for state in ApplicationState
)

mcp = MCPServer(
    name="autoapply_mcp",
    title="ApplyForge Job Copilot",
    description=(
        "Thin MCP adapter over ApplyForge Core: context lookup, public ATS "
        "search, liveness, policy evaluation, LaTeX rendering, Q&A, and SQLite tracking."
    ),
)


def _get_db() -> Database:
    return Database(get_data_dir() / "autoapply.db")


@mcp.tool(
    name="job_get_context",
    annotations=ToolAnnotations(
        title="Get Profile and Experience Context",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def job_get_context() -> str:
    """Return non-secret user profile, search criteria, and experience notes."""
    return json.dumps(get_non_secret_context(get_data_dir()), indent=2)


@mcp.tool(
    name="job_check_policy",
    annotations=ToolAnnotations(
        title="Check Portal Automation Policy",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def job_check_policy(
    url: str,
    platform: str = "",
    site_terms_verified: bool = False,
) -> str:
    """Evaluate deterministic ApplicationPolicy rules for a target portal URL."""
    decision = evaluate_portal_policy(
        url,
        platform or None,
        site_terms_verified=site_terms_verified,
    )
    return json.dumps(decision.model_dump(mode="json"), indent=2)


@mcp.tool(
    name="job_search_public_ats",
    annotations=ToolAnnotations(
        title="Search Public ATS Job Boards",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def job_search_public_ats(
    boards: list[str],
    titles: list[str] | None = None,
    locations: list[str] | None = None,
    remote_only: bool = False,
    max_results: int = 20,
    save_to_db: bool = True,
) -> str:
    """Search public Greenhouse, Lever, and Ashby boards via official JSON APIs."""
    cfg = get_default_config()
    db = _get_db()
    criteria = cfg.search_criteria.model_copy()
    criteria.ats_boards = boards
    if titles is not None:
        criteria.job_titles = titles
    if locations is not None:
        criteria.locations = locations
    criteria.remote_only = remote_only
    criteria.max_results_per_search = max_results

    cfg_copy = cfg.model_copy(update={"search_criteria": criteria})
    results: list[dict] = []
    for raw in WebATSSearcher().search(criteria):
        scored = score_job(raw, cfg_copy, db)
        db_id = None
        if save_to_db and scored.pass_filter and not db.exists(raw.external_id, raw.platform):
            db_id = db.save_application(
                external_id=raw.external_id,
                platform=raw.platform,
                job_title=raw.title,
                company=raw.company,
                location=raw.location,
                salary=raw.salary,
                apply_url=raw.apply_url,
                match_score=scored.score,
                resume_path=None,
                cover_letter_path=None,
                cover_letter_text=None,
                status="discovered",
                error_message=None,
            )
        results.append({
            "db_id": db_id,
            "external_id": raw.external_id,
            "platform": raw.platform,
            "score": scored.score,
            "pass_filter": scored.pass_filter,
            "skip_reason": scored.skip_reason,
            "title": raw.title,
            "company": raw.company,
            "location": raw.location,
            "apply_url": raw.apply_url,
            "description_preview": (raw.description or "")[:600],
        })
    return json.dumps({"count": len(results), "jobs": results}, indent=2)


@mcp.tool(
    name="job_fetch_url",
    annotations=ToolAnnotations(
        title="Fetch Job Posting from URL",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def job_fetch_url(url: str) -> str:
    """Fetch a public posting and isolate external text as untrusted data."""
    try:
        raw = fetch_job_from_url(url)
        isolated = wrap_untrusted_content(url, raw.description)
        return json.dumps({
            "blocked": False,
            "title": raw.title,
            "company": raw.company,
            "location": raw.location,
            "platform": raw.platform,
            "external_id": raw.external_id,
            "apply_url": raw.apply_url,
            "injection_detected": isolated.injection_detected,
            "description": isolated.wrapped_text,
        }, indent=2)
    except Exception as exc:
        return json.dumps({
            "blocked": True,
            "url": url,
            "reason": str(exc),
            "next_step": (
                "Open the URL in a visible browser for manual login/verification "
                "or paste the job description text."
            ),
        }, indent=2)


@mcp.tool(
    name="job_check_liveness",
    annotations=ToolAnnotations(
        title="Check Job Posting Liveness",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def job_check_liveness(url: str) -> str:
    """Check whether a job URL is open, closed, or unclear before applying."""
    res = check_job_liveness(url)
    return json.dumps({
        "url": url,
        "status": res.status,
        "vendor": res.vendor,
        "reason": res.reason,
    }, indent=2)


@mcp.tool(
    name="job_render_latex_package",
    annotations=ToolAnnotations(
        title="Render Tailored LaTeX Resume and Cover Letter",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def job_render_latex_package(
    company: str,
    job_title: str,
    resume_markdown: str,
    cover_letter_text: str = "",
    template: str = "classic",
    job_id: int | None = None,
) -> str:
    """Render tailored Markdown resume and cover letter into .tex and .pdf files."""
    try:
        result = render_latex_package(
            company=company,
            job_title=job_title,
            resume_markdown=resume_markdown,
            cover_letter_text=cover_letter_text,
            template=template,
            job_id=job_id,
            data_dir=get_data_dir(),
        )
        return json.dumps(result, indent=2)
    except ValueError as exc:
        return json.dumps({"error": str(exc)})


@mcp.tool(
    name="job_tailor_with_api",
    annotations=ToolAnnotations(
        title="Tailor Documents via Configured LLM API Chain",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def job_tailor_with_api(
    job_title: str,
    company: str,
    jd_text: str,
    template: str = "classic",
    skip_cover_letter: bool = False,
) -> str:
    """Generate tailored LaTeX+PDF resume and cover letter using configured fallback APIs."""
    cfg = get_default_config()
    if not check_ai_available(cfg.llm):
        return json.dumps({
            "error": "No external LLM API key configured. Use job_render_latex_package directly."
        })
    exp_dir, res_dir, cl_dir = get_profile_dirs(get_data_dir())
    raw = RawJob(
        title=job_title,
        company=company,
        location="",
        salary=None,
        description=jd_text,
        apply_url="mcp://tailor",
        platform="web_ats",
        external_id=f"mcp-{uuid.uuid4().hex[:10]}",
        posted_at=None,
    )
    scored = ScoredJob(id=str(uuid.uuid4()), raw=raw, score=100, pass_filter=True, skip_reason=None)
    pdf_path, cl_txt, meta = generate_documents(
        job=scored,
        profile=cfg.profile,
        experience_dir=exp_dir,
        output_dir_resumes=res_dir,
        output_dir_cover_letters=cl_dir,
        llm_config=cfg.llm,
        skip_cover_letter=skip_cover_letter,
        latex_template=template,
    )
    return json.dumps({
        "resume_pdf_path": str(pdf_path),
        "cover_letter_txt_path": str(cl_txt) if cl_txt else None,
        **meta,
    }, indent=2)


@mcp.tool(
    name="job_answer_question",
    annotations=ToolAnnotations(
        title="Answer Application Screening Question",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def job_answer_question(question: str, job_title: str = "", company: str = "") -> str:
    """Answer an application form question using profile data and optional fallback."""
    cfg = get_default_config()
    exp_dir, _, _ = get_profile_dirs(get_data_dir())
    ans = answer_screening_question(
        question=question,
        profile=cfg.profile,
        experience_dir=exp_dir,
        llm_config=cfg.llm,
        job_title=job_title,
        company=company,
    )
    return json.dumps({"question": question, "answer": ans}, indent=2)


@mcp.tool(
    name="job_track_application",
    annotations=ToolAnnotations(
        title="Track or Update Job Application Status",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def job_track_application(
    external_id: str,
    platform: str,
    job_title: str,
    company: str,
    apply_url: str,
    status: str = "discovered",
    location: str = "",
    match_score: int = 80,
    resume_path: str | None = None,
    cover_letter_path: str | None = None,
    notes: str | None = None,
    application_id: int | None = None,
) -> str:
    """Insert or update a tracked job application in SQLite.

    Workflow lifecycle states (CONFIRMED, SUBMISSION_ATTEMPTED, etc.) are
    managed exclusively by core.state_machine with confirmation evidence and
    legal transitions; they are rejected here to prevent status spoofing.
    Legitimate manual statuses (applied, interview, rejected, closed, ...)
    are still recorded as history.
    """
    db = _get_db()
    normalized_status = (status or "discovered").strip()
    if normalized_status.upper() in _WORKFLOW_LIFECYCLE_STATES:
        raise ValueError(
            f"Status '{normalized_status}' is a workflow lifecycle state managed "
            "by core.state_machine and cannot be set manually via "
            "job_track_application. Use a manual status such as 'applied', "
            "'interview', 'rejected', or 'closed'."
        )
    if application_id is not None:
        db.update_status(application_id, normalized_status, notes)
        return json.dumps({"updated_id": application_id, "status": normalized_status})

    if db.exists(external_id, platform):
        for app in db.get_all_applications(limit=500):
            if app.external_id == external_id and app.platform == platform:
                db.update_status(app.id, normalized_status, notes)
                return json.dumps({"updated_id": app.id, "status": normalized_status})

    new_id = db.save_application(
        external_id=external_id,
        platform=platform,
        job_title=job_title,
        company=company,
        location=location,
        salary=None,
        apply_url=apply_url,
        match_score=match_score,
        resume_path=resume_path,
        cover_letter_path=cover_letter_path,
        cover_letter_text=None,
        status=normalized_status,
        error_message=None,
    )
    if notes:
        db.update_status(new_id, normalized_status, notes)
    return json.dumps({"created_id": new_id, "status": normalized_status})


@mcp.tool(
    name="job_list_applications",
    annotations=ToolAnnotations(
        title="List Tracked Job Applications",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def job_list_applications(
    status: str | None = None,
    platform: str | None = None,
    limit: int = 25,
) -> str:
    """List tracked jobs from SQLite."""
    db = _get_db()
    rows = db.get_all_applications(status=status, platform=platform, limit=limit)
    return json.dumps([r.model_dump() for r in rows], indent=2)


@mcp.tool(
    name="job_analyze",
    annotations=ToolAnnotations(
        title="Analyze Job Posting",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def job_analyze(
    url: str,
    title: str = "",
    company: str = "",
    description: str = "",
    location: str = "",
    requisition_id: str = "",
) -> str:
    """Analyze URL/JD (liveness, policy, dedup, scam) and advance to ANALYZED."""
    from core.workflow import analyze_posting

    return json.dumps(
        analyze_posting(
            _get_db(),
            url=url,
            title=title,
            company=company,
            description=description,
            location=location,
            requisition_id=requisition_id,
        ),
        indent=2,
    )


@mcp.tool(
    name="job_score",
    annotations=ToolAnnotations(
        title="Score Job Fit",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def job_score(
    application_id: int,
    description: str = "",
    skills: list[str] | None = None,
    min_score: int | None = None,
) -> str:
    """Run two-stage Fit Gate on an analyzed application."""
    from core.workflow import _resolve_user_paths, score_application

    profile_path, facts_dir, _ = _resolve_user_paths(get_data_dir())
    job_payload: dict = {}
    if description:
        job_payload["description"] = description
    if skills is not None:
        job_payload["skills"] = skills
    return json.dumps(
        score_application(
            _get_db(),
            application_id,
            job_payload=job_payload or None,
            profile_path=profile_path,
            facts_dir=facts_dir,
            min_score=min_score,
        ),
        indent=2,
    )


@mcp.tool(
    name="job_research",
    annotations=ToolAnnotations(
        title="Research Employer",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def job_research(
    company: str,
    official_domain: str = "",
    target_role: str = "",
    fetch_live: bool = False,
) -> str:
    """Research an employer with source tiers and draft-only referral suggestions."""
    from core.workflow import research_employer

    return json.dumps(
        research_employer(
            _get_db(),
            company=company,
            official_domain=official_domain,
            target_role=target_role,
            fetch_live=fetch_live,
        ),
        indent=2,
    )


@mcp.tool(
    name="job_prepare",
    annotations=ToolAnnotations(
        title="Prepare Verified Package",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def job_prepare(
    application_id: int,
    resume_markdown: str,
    cover_letter_text: str = "",
    template: str = "classic",
) -> str:
    """Render LaTeX+PDF package and advance to DOCUMENTS_GENERATED."""
    from core.workflow import _resolve_user_paths, prepare_application_package

    _, facts_dir, _ = _resolve_user_paths(get_data_dir())
    return json.dumps(
        prepare_application_package(
            _get_db(),
            application_id,
            resume_markdown=resume_markdown,
            cover_letter_text=cover_letter_text,
            template=template,
            facts_dir=facts_dir,
            data_dir=get_data_dir(),
        ),
        indent=2,
    )


@mcp.tool(
    name="job_verify",
    annotations=ToolAnnotations(
        title="Verify Application Package",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def job_verify(
    application_id: int,
    resume_markdown: str,
    cover_letter_text: str = "",
) -> str:
    """Run deterministic offline verification + PDF ATS check."""
    from core.contracts import DocumentBuildMetadata, TailoredDocumentBundle
    from core.workflow import _resolve_user_paths, verify_application

    profile_path, facts_dir, answer_memory_path = _resolve_user_paths(get_data_dir())
    bundle = TailoredDocumentBundle(
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        metadata=DocumentBuildMetadata(),
    )
    return json.dumps(
        verify_application(
            _get_db(),
            application_id,
            bundle=bundle,
            facts_dir=facts_dir,
            profile_path=profile_path,
            answer_memory_path=answer_memory_path,
        ),
        indent=2,
    )


@mcp.tool(
    name="job_form",
    annotations=ToolAnnotations(
        title="Inspect Application Form",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def job_form(
    application_id: int,
    raw_fields: list[dict],
    site_terms_verified: bool = False,
) -> str:
    """Classify form fields and return canonical answer/handoff plan."""
    from core.workflow import _resolve_user_paths, inspect_application_form

    profile_path, _, answer_memory_path = _resolve_user_paths(get_data_dir())
    return json.dumps(
        inspect_application_form(
            _get_db(),
            application_id,
            raw_fields=raw_fields,
            profile_path=profile_path,
            answer_memory_path=answer_memory_path,
            site_terms_verified=site_terms_verified,
        ),
        indent=2,
    )


@mcp.tool(
    name="job_review",
    annotations=ToolAnnotations(
        title="Review and Approve Application",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def job_review(
    application_id: int,
    proposed_answers: dict | None = None,
    approve: bool = False,
) -> str:
    """Advance reviewed package and optionally record SHA-256 approval snapshot."""
    from core.workflow import review_and_approve_application

    return json.dumps(
        review_and_approve_application(
            _get_db(),
            application_id,
            proposed_answers=proposed_answers,
            approve=approve,
        ),
        indent=2,
    )


def main() -> None:
    """Run the ApplyForge MCP server over STDIO."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
