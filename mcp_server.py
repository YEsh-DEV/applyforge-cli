"""Local MCP server exposing AutoApply tools to AGY CLI.

Allows AGY (as the primary CLI orchestrator) to inspect profile/experience
data, search public ATS boards, check posting liveness, render AGY-authored
LaTeX resumes & cover letters to PDF, answer screening questions, and track
applications in SQLite — with zero web/Electron UI required.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from bot.search.base import RawJob
from bot.search.web_ats import WebATSSearcher, fetch_job_from_url
from config.settings import (
    AppConfig,
    BotConfig,
    LLMConfig,
    SearchCriteria,
    UserProfile,
    get_data_dir,
    load_config,
)
from core.ai_engine import (
    check_ai_available,
    generate_documents,
    read_all_experience_files,
)
from core.filter import ScoredJob, score_job
from core.latex_compiler import (
    AVAILABLE_TEMPLATES,
    build_cover_letter_context,
    compile_latex,
    markdown_to_resume_context,
    render_cover_letter_fallback_pdf,
    render_cover_letter_template,
    render_template,
)
from core.liveness import check_job_liveness
from core.qa_engine import answer_screening_question
from core.resume_renderer import render_resume_to_pdf
from db.database import Database

mcp = MCPServer(
    name="autoapply_mcp",
    title="AutoApply Job Copilot",
    description=(
        "CLI-first job search, liveness check, LaTeX resume/cover-letter "
        "rendering, Q&A, and SQLite application tracking."
    ),
)


def _get_db() -> Database:
    return Database(get_data_dir() / "autoapply.db")


def _default_config() -> AppConfig:
    cfg = load_config()
    if cfg is not None:
        return cfg
    return AppConfig(
        profile=UserProfile(
            first_name="Applicant",
            last_name="",
            email="applicant@example.com",
            phone="",
            city="",
            state="",
            bio="",
        ),
        search_criteria=SearchCriteria(job_titles=[], locations=[]),
        bot=BotConfig(),
        llm=LLMConfig(),
    )


def _profile_dirs() -> tuple[Path, Path, Path]:
    base = get_data_dir() / "profile"
    exp = base / "experiences"
    res = base / "resumes"
    cl = base / "cover_letters"
    for d in (exp, res, cl):
        d.mkdir(parents=True, exist_ok=True)
    return exp, res, cl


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
    """Return non-secret user profile, search criteria, and experience notes.

    Use this first so AGY can tailor resumes, cover letters, and form answers
    directly from the user's real experience without inventing facts.
    """
    cfg = _default_config()
    exp_dir, _, _ = _profile_dirs()
    exp_text = read_all_experience_files(exp_dir)
    payload = {
        "configured": load_config() is not None,
        "profile": {
            "full_name": cfg.profile.full_name,
            "email": cfg.profile.email,
            "phone": cfg.profile.phone_full,
            "location": cfg.profile.location,
            "linkedin_url": cfg.profile.linkedin_url,
            "portfolio_url": cfg.profile.portfolio_url,
            "bio": cfg.profile.bio,
            "screening_answers": cfg.profile.screening_answers,
        },
        "search_criteria": cfg.search_criteria.model_dump(),
        "latex_template": cfg.latex.template,
        "experience_notes": exp_text,
    }
    return json.dumps(payload, indent=2)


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
    """Search public Greenhouse, Lever, and Ashby boards via official JSON APIs.

    Args:
        boards: List like ["greenhouse:stripe", "lever:netflix", "ashby:linear"].
        titles: Optional job title filters.
        locations: Optional location filters.
        remote_only: Filter to remote postings only.
        max_results: Max matching postings to return.
        save_to_db: Save passing matches to SQLite as 'discovered'.
    """
    cfg = _default_config()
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
    """Fetch job details from a public ATS or accessible career page.

    If gated by login, CAPTCHA, or Cloudflare, reports the block cleanly
    without attempting to bypass security controls.
    """
    try:
        raw = fetch_job_from_url(url)
        return json.dumps({
            "blocked": False,
            "title": raw.title,
            "company": raw.company,
            "location": raw.location,
            "platform": raw.platform,
            "external_id": raw.external_id,
            "apply_url": raw.apply_url,
            "description": raw.description,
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
        title="Render AGY-Authored LaTeX Resume and Cover Letter",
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
    """Render AGY-authored resume Markdown and cover letter into .tex and .pdf files.

    Use this in AGY Brain Mode (0 external LLM API cost) after AGY writes
    the tailored Markdown resume and cover letter text.
    """
    if template not in AVAILABLE_TEMPLATES:
        return json.dumps({"error": f"Unknown template '{template}'. Choose from {AVAILABLE_TEMPLATES}"})

    cfg = _default_config()
    _, res_dir, cl_dir = _profile_dirs()
    safe_company = "".join(c if c.isalnum() or c in "-_" else "-" for c in company.lower()).strip("-") or "company"
    date_str = datetime.now().strftime("%Y-%m-%d")
    slug = f"{job_id or uuid.uuid4().hex[:8]}_{safe_company}_{date_str}"

    # Resume .md + .tex + .pdf
    resume_md_path = res_dir / f"{slug}.md"
    resume_tex_path = res_dir / f"{slug}.tex"
    resume_pdf_path = res_dir / f"{slug}.pdf"
    resume_md_path.write_text(resume_markdown, encoding="utf-8")

    resume_ctx = markdown_to_resume_context(resume_markdown, cfg.profile)
    resume_tex = render_template(template, resume_ctx)
    resume_tex_path.write_text(resume_tex, encoding="utf-8")

    pdf_bytes = compile_latex(resume_tex)
    resume_compiler = "latex"
    if pdf_bytes:
        resume_pdf_path.write_bytes(pdf_bytes)
    else:
        resume_compiler = "reportlab_fallback"
        render_resume_to_pdf(resume_markdown, resume_pdf_path)

    result: dict = {
        "resume_md_path": str(resume_md_path),
        "resume_tex_path": str(resume_tex_path),
        "resume_pdf_path": str(resume_pdf_path),
        "resume_pdf_compiler": resume_compiler,
    }

    if cover_letter_text.strip():
        cl_txt_path = cl_dir / f"{slug}.txt"
        cl_tex_path = cl_dir / f"{slug}.tex"
        cl_pdf_path = cl_dir / f"{slug}.pdf"
        cl_txt_path.write_text(cover_letter_text, encoding="utf-8")

        cl_ctx = build_cover_letter_context(
            cover_letter_text, cfg.profile, job_title=job_title, company=company
        )
        cl_tex = render_cover_letter_template(template, cl_ctx)
        cl_tex_path.write_text(cl_tex, encoding="utf-8")

        cl_pdf_bytes = compile_latex(cl_tex)
        cl_compiler = "latex"
        if cl_pdf_bytes:
            cl_pdf_path.write_bytes(cl_pdf_bytes)
        else:
            cl_compiler = "reportlab_fallback"
            render_cover_letter_fallback_pdf(
                cover_letter_text,
                cl_pdf_path,
                profile=cfg.profile,
                job_title=job_title,
                company=company,
            )
        result.update({
            "cover_letter_txt_path": str(cl_txt_path),
            "cover_letter_tex_path": str(cl_tex_path),
            "cover_letter_pdf_path": str(cl_pdf_path),
            "cover_letter_pdf_compiler": cl_compiler,
        })

    return json.dumps(result, indent=2)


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
    """Generate tailored LaTeX+PDF resume and cover letter using NVIDIA/Gemini APIs."""
    cfg = _default_config()
    if not check_ai_available(cfg.llm):
        return json.dumps({
            "error": "No external LLM API key configured. Use job_render_latex_package directly or set NVIDIA_API_KEY / GEMINI_API_KEY."
        })
    exp_dir, res_dir, cl_dir = _profile_dirs()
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
    """Answer an application form question using profile data and optional LLM."""
    cfg = _default_config()
    exp_dir, _, _ = _profile_dirs()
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
    """Insert or update a tracked job application in SQLite."""
    db = _get_db()
    if application_id is not None:
        db.update_status(application_id, status, notes)
        return json.dumps({"updated_id": application_id, "status": status})

    if db.exists(external_id, platform):
        for app in db.get_all_applications(limit=500):
            if app.external_id == external_id and app.platform == platform:
                db.update_status(app.id, status, notes)
                return json.dumps({"updated_id": app.id, "status": status})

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
        status=status,
        error_message=None,
    )
    if notes:
        db.update_status(new_id, status, notes)
    return json.dumps({"created_id": new_id, "status": status})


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


# Keep SimpleNamespace referenced cleanly if needed for future extensions
_ = SimpleNamespace


def main() -> None:
    """Run the AutoApply MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
