"""Provider-agnostic core helpers for context loading and LaTeX package building."""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

from config.settings import (
    AppConfig,
    BotConfig,
    LLMConfig,
    SearchCriteria,
    UserProfile,
    get_data_dir,
    load_config,
)
from core.ai_engine import read_all_experience_files
from core.latex_compiler import (
    AVAILABLE_TEMPLATES,
    build_cover_letter_context,
    compile_latex,
    markdown_to_resume_context,
    render_cover_letter_fallback_pdf,
    render_cover_letter_template,
    render_template,
)
from core.resume_renderer import render_resume_to_pdf
from core.security_guard import assert_no_forbidden_secrets


def get_default_config() -> AppConfig:
    """Load saved AppConfig or return an empty non-secret placeholder config."""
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


def get_profile_dirs(data_dir: Path | None = None) -> tuple[Path, Path, Path]:
    """Ensure and return (experiences_dir, resumes_dir, cover_letters_dir)."""
    base = (data_dir or get_data_dir()) / "profile"
    exp = base / "experiences"
    res = base / "resumes"
    cl = base / "cover_letters"
    for d in (exp, res, cl):
        d.mkdir(parents=True, exist_ok=True)
    return exp, res, cl


def get_non_secret_context(data_dir: Path | None = None) -> dict:
    """Return candidate profile, search criteria, and experience notes with zero secrets."""
    cfg = get_default_config()
    exp_dir, _, _ = get_profile_dirs(data_dir)
    exp_text = read_all_experience_files(exp_dir)
    profile_payload = {
        "full_name": cfg.profile.full_name,
        "email": cfg.profile.email,
        "phone": cfg.profile.phone_full,
        "location": cfg.profile.location,
        "linkedin_url": cfg.profile.linkedin_url,
        "portfolio_url": cfg.profile.portfolio_url,
        "bio": cfg.profile.bio,
        "screening_answers": cfg.profile.screening_answers,
    }
    assert_no_forbidden_secrets(profile_payload, context="profile_context")
    return {
        "configured": load_config() is not None,
        "profile": profile_payload,
        "search_criteria": cfg.search_criteria.model_dump(),
        "latex_template": cfg.latex.template,
        "experience_notes": exp_text,
    }


def render_latex_package(
    *,
    company: str,
    job_title: str,
    resume_markdown: str,
    cover_letter_text: str = "",
    template: str = "classic",
    job_id: int | None = None,
    data_dir: Path | None = None,
) -> dict:
    """Render Markdown resume and cover letter text into .tex and .pdf files."""
    if template not in AVAILABLE_TEMPLATES:
        raise ValueError(f"Unknown template '{template}'. Choose from {AVAILABLE_TEMPLATES}")

    cfg = get_default_config()
    _, res_dir, cl_dir = get_profile_dirs(data_dir)
    safe_company = (
        "".join(c if c.isalnum() or c in "-_" else "-" for c in company.lower()).strip("-")
        or "company"
    )
    date_str = datetime.now().strftime("%Y-%m-%d")
    slug = f"{job_id or uuid.uuid4().hex[:8]}_{safe_company}_{date_str}"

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
        import re
        from types import SimpleNamespace
        from typing import Any

        cl_txt_path = cl_dir / f"{slug}.txt"
        cl_tex_path = cl_dir / f"{slug}.tex"
        cl_pdf_path = cl_dir / f"{slug}.pdf"
        cl_txt_path.write_text(cover_letter_text, encoding="utf-8")

        header_profile: Any = cfg.profile
        cfg_name = (getattr(cfg.profile, "full_name", "") or "").strip()
        if cfg_name in ("", "Applicant", "Example User"):
            md_lines = [ln.strip() for ln in resume_markdown.splitlines() if ln.strip()]
            parsed_name = md_lines[0].lstrip("#").strip() if md_lines and md_lines[0].startswith("#") else cfg_name
            contact_blob = md_lines[1] if len(md_lines) > 1 and not md_lines[1].startswith("#") else ""
            email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", contact_blob)
            phone_m = re.search(r"\+?\d[\d\s().-]{7,}\d", contact_blob)
            loc_parts = [
                part.strip()
                for part in re.split(r"\s*[|•·]\s*", contact_blob)
                if part.strip()
                and "@" not in part
                and not re.fullmatch(r"\+?\d[\d\s().-]{7,}\d", part.strip())
                and "http" not in part.lower()
            ]
            header_profile = SimpleNamespace(
                full_name=parsed_name or cfg_name,
                email=email_m.group(0) if email_m else "",
                phone_full=phone_m.group(0) if phone_m else "",
                location=loc_parts[0] if loc_parts else "",
                linkedin_url=getattr(cfg.profile, "linkedin_url", ""),
            )

        cl_ctx = build_cover_letter_context(
            cover_letter_text, header_profile, job_title=job_title, company=company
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
                profile=header_profile,
                job_title=job_title,
                company=company,
            )
        result.update({
            "cover_letter_txt_path": str(cl_txt_path),
            "cover_letter_tex_path": str(cl_tex_path),
            "cover_letter_pdf_path": str(cl_pdf_path),
            "cover_letter_pdf_compiler": cl_compiler,
        })

    return result
