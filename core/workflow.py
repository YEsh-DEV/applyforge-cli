"""Unified core workflow orchestrator shared by ApplyForge CLI and MCP.

Coordinates Phases 1-5 across state transitions, job intelligence, fact bank,
provenance, verification, company research, canonical form plans, and approvals.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from config.settings import restrict_local_permissions
from core.answer_memory import load_answer_memory
from core.approval import create_approval_snapshot, sha256_bytes, sha256_text
from core.claim_provenance import attach_provenance, render_verified_package
from core.contracts import (
    DocumentBuildMetadata,
    JobIdentity,
    TailoredBullet,
    TailoredDocumentBundle,
    VerificationReport,
)
from core.dedup import find_duplicate
from core.fact_bank import FactBank, load_fact_bank
from core.fit_gate import assess_fit
from core.form_schema import build_form_plan
from core.liveness import check_job_liveness
from core.package_builder import render_latex_package
from core.policy import POLICY_VERSION, evaluate_portal_policy
from core.researcher import research_company
from core.scam_detector import classify_scam
from core.schemas import AnswerMemoryDocument, ProfileDocument, load_yaml_document
from core.security_guard import wrap_untrusted_content
from core.state_machine import ApplicationState, transition_application
from core.verifier import verify_application_package
from db.database import Database
from providers.manual_handoff import ManualHandoffProvider


def _is_populated_profile_dir(root: Path) -> bool:
    facts_dir = root / "facts"
    has_facts = facts_dir.exists() and any(
        not p.name.endswith(".example.yaml") for p in facts_dir.glob("*.yaml")
    )
    return (root / "profile.yaml").exists() or (root / "answer-memory.yaml").exists() or has_facts


def _resolve_user_paths(data_dir: Path | None = None) -> tuple[Path, Path, Path]:
    """Resolve (profile_yaml, facts_dir, answer_memory_yaml).

    Explicit populated ``data_dir/profile`` takes precedence (supporting
    ``APPLYFORGE_DATA_DIR`` and isolated tests), then local ``./profile`` if
    populated, otherwise ``~/.autoapply/profile``.
    """
    data_profile = (data_dir / "profile") if data_dir is not None else None
    local_root = Path("profile")
    if data_profile is not None and _is_populated_profile_dir(data_profile):
        base = data_profile
    elif _is_populated_profile_dir(local_root):
        base = local_root
    else:
        base = (data_dir or Path.home() / ".autoapply") / "profile"
    return base / "profile.yaml", base / "facts", base / "answer-memory.yaml"


def _restrict_non_example_yaml(path: Path) -> None:
    """Restrict permissions on user YAML files without ever touching .example.yaml templates."""
    if path.exists() and not path.name.endswith(".example.yaml"):
        restrict_local_permissions(path, is_dir=False)


def _restrict_package_outputs(paths: dict[str, Any], bundle_path: Path | None = None) -> None:
    """Restrict user-layer directories (0o700) and generated outputs (0o600)."""
    resume_pdf_raw = paths.get("resume_pdf_path")
    if resume_pdf_raw:
        res_dir = Path(resume_pdf_raw).parent
        profile_dir = res_dir.parent
        data_root = profile_dir.parent
        for d in (
            data_root,
            profile_dir,
            profile_dir / "experiences",
            res_dir,
            profile_dir / "cover_letters",
        ):
            restrict_local_permissions(d, is_dir=True)

    for key in (
        "resume_md_path",
        "resume_tex_path",
        "resume_pdf_path",
        "cover_letter_txt_path",
        "cover_letter_tex_path",
        "cover_letter_pdf_path",
    ):
        val = paths.get(key)
        if val:
            restrict_local_permissions(Path(val), is_dir=False)

    if bundle_path is not None:
        restrict_local_permissions(bundle_path, is_dir=False)


def _load_optional_profile(profile_path: Path | None) -> ProfileDocument | None:
    if profile_path and profile_path.exists():
        restrict_local_permissions(profile_path.parent, is_dir=True)
        _restrict_non_example_yaml(profile_path)
        loaded = load_yaml_document(profile_path, ProfileDocument)
        return loaded if isinstance(loaded, ProfileDocument) else None
    return None


def _load_optional_fact_bank(facts_dir: Path | None) -> FactBank | None:
    if facts_dir and facts_dir.exists():
        has_user_yaml = False
        for yaml_path in facts_dir.glob("*.yaml"):
            if not yaml_path.name.endswith(".example.yaml"):
                has_user_yaml = True
                restrict_local_permissions(yaml_path, is_dir=False)
        if has_user_yaml:
            restrict_local_permissions(facts_dir, is_dir=True)
        return load_fact_bank(facts_dir)
    return None


def _load_optional_answer_memory(memory_path: Path | None) -> AnswerMemoryDocument | None:
    if memory_path and memory_path.exists():
        _restrict_non_example_yaml(memory_path)
        return load_answer_memory(memory_path)
    return None


def analyze_posting(
    db: Database,
    *,
    url: str,
    title: str = "",
    company: str = "",
    description: str = "",
    location: str = "",
    platform: str = "",
    requisition_id: str = "",
    employment_type: str = "",
    check_liveness_flag: bool = True,
) -> dict[str, Any]:
    """Analyze a job posting (liveness, policy, dedup, scam, untrusted isolation) and persist NEW -> ANALYZED."""
    isolated = wrap_untrusted_content(url or "manual", description)
    liveness = check_job_liveness(url) if (check_liveness_flag and url.startswith("http")) else None
    policy_decision = evaluate_portal_policy(url, platform or None)
    scam = classify_scam({
        "title": title,
        "company": company,
        "description": description,
        "apply_url": url,
    })

    candidate_id = JobIdentity(
        company_name=company or "Unknown",
        job_title_normalized=(title or "role").lower().strip(),
        location_normalized=location.lower().strip(),
        employment_type=employment_type.lower().strip(),
        requisition_id=requisition_id.strip(),
        canonical_url=url.strip(),
        description=description[:2000],
    )
    known_rows = db.get_known_job_identities()
    existing_ids = [
        JobIdentity(
            company_name=row["company"],
            job_title_normalized=row["job_title"].lower().strip(),
            location_normalized=(row.get("location") or "").lower().strip(),
            requisition_id=(row.get("requisition_id") or "").strip(),
            canonical_url=row["apply_url"],
        )
        for _, row in known_rows
    ]
    existing_app_ids: list[int | None] = [app_id for app_id, _ in known_rows]
    dedup = find_duplicate(candidate_id, existing_ids, existing_app_ids=existing_app_ids)

    ext_id = requisition_id.strip() or f"job-{hashlib.sha1(url.encode()).hexdigest()[:12]}"
    plat = policy_decision.portal if policy_decision.portal != "unknown" else (platform or "web_ats")

    app_id: int | None = None
    if not dedup.is_duplicate and not db.exists(ext_id, plat):
        app_id = db.save_application(
            external_id=ext_id,
            platform=plat,
            job_title=title or "Target Role",
            company=company or "Target Company",
            location=location,
            salary=None,
            apply_url=url,
            match_score=0,
            resume_path=None,
            cover_letter_path=None,
            cover_letter_text=None,
            status="discovered",
            error_message=None,
        )
        db.update_application_metadata(
            app_id,
            requisition_id=requisition_id or None,
            scam_status=scam.classification.value,
        )
        transition_application(
            db,
            app_id,
            ApplicationState.ANALYZED,
            actor="core.workflow",
            reason="Posting analyzed (liveness, policy, dedup, scam)",
        )

    return {
        "application_id": app_id,
        "portal": plat,
        "policy": policy_decision.model_dump(mode="json"),
        "liveness": {"status": liveness.status, "vendor": liveness.vendor, "reason": liveness.reason} if liveness else None,
        "dedup": dedup.model_dump(mode="json"),
        "scam": scam.model_dump(mode="json"),
        "injection_detected": isolated.injection_detected,
        "workflow_state": ApplicationState.ANALYZED.value if app_id else "DUPLICATE",
    }


def score_application(
    db: Database,
    application_id: int,
    *,
    job_payload: dict[str, Any] | None = None,
    candidate_payload: dict[str, Any] | None = None,
    profile_path: Path | None = None,
    facts_dir: Path | None = None,
    min_score: int | None = None,
) -> dict[str, Any]:
    """Run two-stage Fit Gate on *application_id* and transition ANALYZED -> FIT_APPROVED when eligible."""
    app = db.get_application(application_id)
    if app is None:
        raise KeyError(f"Application {application_id} not found")

    cand = dict(candidate_payload or {})
    prof = _load_optional_profile(profile_path)
    if prof and not cand.get("locations"):
        cand["locations"] = prof.preferences.locations
        cand.setdefault("work_types", prof.preferences.work_types)
        cand.setdefault("minimum_fit_score", prof.preferences.minimum_fit_score)
        cand.setdefault("target_titles", [app.job_title])

    fb = _load_optional_fact_bank(facts_dir)
    if fb and not cand.get("skills"):
        cand["skills"] = fb.all_technologies()

    job = dict(job_payload or {})
    job.setdefault("title", app.job_title)
    job.setdefault("location", app.location or "")
    job.setdefault("description", app.job_title)

    fit = assess_fit(job, cand, min_score=min_score)
    db.update_application_metadata(
        application_id,
        match_score=fit.total_score,
        fit_decision=fit.decision,
    )

    cur_state = db.get_workflow_state(application_id)
    if fit.eligible and cur_state == ApplicationState.ANALYZED.value:
        transition_application(
            db,
            application_id,
            ApplicationState.FIT_APPROVED,
            actor="core.workflow",
            reason=f"Fit score {fit.total_score}/100 ({fit.decision})",
        )

    return {
        "application_id": application_id,
        "fit": fit.model_dump(mode="json"),
        "workflow_state": db.get_workflow_state(application_id),
    }


def research_employer(
    db: Database,
    *,
    company: str,
    official_domain: str = "",
    target_role: str = "",
    fetched_pages: dict[str, str] | None = None,
    fetch_live: bool = False,
) -> dict[str, Any]:
    """Run source-tiered company research + draft-only referrals and persist report."""
    report = research_company(
        company,
        official_domain=official_domain,
        target_role=target_role,
        fetched_pages=fetched_pages,
        fetch_online=fetch_live,
    )
    db.save_company_research(
        company=company,
        official_domain=report.official_domain,
        report_json=report.model_dump_json(),
    )
    return report.model_dump(mode="json")


def prepare_application_package(
    db: Database,
    application_id: int,
    *,
    resume_markdown: str,
    cover_letter_text: str = "",
    bullets: list[TailoredBullet] | None = None,
    template: str = "classic",
    facts_dir: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Render LaTeX+PDF package (with FactBank provenance when facts exist) and transition -> DOCUMENTS_GENERATED."""
    app = db.get_application(application_id)
    if app is None:
        raise KeyError(f"Application {application_id} not found")

    fb = _load_optional_fact_bank(facts_dir)
    bundle_dict: dict[str, Any] | None = None
    if fb is not None and fb.facts:
        resolved_bullets: list[TailoredBullet]
        if bullets is None:
            raw_bullets: list[str] = []
            current_heading = ""
            for ln in resume_markdown.splitlines():
                stripped = ln.strip()
                if stripped.startswith("## "):
                    current_heading = stripped[3:].strip().lower()
                    continue
                if stripped.startswith(("- ", "* ")) and not any(
                    k in current_heading for k in ("skill", "educat", "academ", "tech", "tool", "stack")
                ):
                    raw_bullets.append(stripped[2:].strip())
            resolved_bullets = [attach_provenance(b, fb) for b in raw_bullets]
        else:
            resolved_bullets = list(bullets)
        bundle, paths = render_verified_package(
            fact_bank=fb,
            resume_markdown=resume_markdown,
            bullets=resolved_bullets,
            company=app.company,
            job_title=app.job_title,
            cover_letter_text=cover_letter_text,
            template_name=template,
            job_id=application_id,
            data_dir=data_dir,
        )
        bundle_dict = bundle.model_dump(mode="json")
        resume_hash = bundle.metadata.resume_sha256
        bundle_path = Path(paths["resume_pdf_path"]).with_suffix(".bundle.json")
        bundle_path.write_text(bundle.model_dump_json(indent=2), encoding="utf-8")
        _restrict_package_outputs(paths, bundle_path)
    else:
        paths = render_latex_package(
            company=app.company,
            job_title=app.job_title,
            resume_markdown=resume_markdown,
            cover_letter_text=cover_letter_text,
            template=template,
            job_id=application_id,
            data_dir=data_dir,
        )
        resume_hash = sha256_bytes(Path(paths["resume_pdf_path"]).read_bytes())
        _restrict_package_outputs(paths)

    db.update_application_metadata(
        application_id,
        resume_path=paths["resume_pdf_path"],
        cover_letter_path=paths.get("cover_letter_pdf_path") or paths.get("cover_letter_txt_path"),
        cover_letter_text=cover_letter_text,
        resume_sha256=resume_hash,
    )
    if db.get_workflow_state(application_id) == ApplicationState.FIT_APPROVED.value:
        transition_application(
            db,
            application_id,
            ApplicationState.DOCUMENTS_GENERATED,
            actor="core.workflow",
            reason="Tailored LaTeX/PDF package generated",
        )

    return {
        "application_id": application_id,
        "paths": paths,
        "resume_sha256": resume_hash,
        "bundle": bundle_dict,
        "workflow_state": db.get_workflow_state(application_id),
    }


def verify_application(
    db: Database,
    application_id: int,
    *,
    bundle: TailoredDocumentBundle | dict[str, Any],
    facts_dir: Path | None = None,
    fact_bank: Any = None,
    profile_path: Path | None = None,
    answer_memory_path: Path | None = None,
    proposed_answers: dict[str, Any] | None = None,
    pdf_path: Path | None = None,
    llm_verify_fn: Any = None,
) -> dict[str, Any]:
    """Run offline deterministic Verifier (+ optional LLM check), persist report, and transition -> DOCUMENTS_VERIFIED."""
    app = db.get_application(application_id)
    if app is None:
        raise KeyError(f"Application {application_id} not found")

    fb = fact_bank if fact_bank is not None else (_load_optional_fact_bank(facts_dir) or {"facts": []})
    prof = _load_optional_profile(profile_path)
    mem = _load_optional_answer_memory(answer_memory_path)
    resolved_pdf = pdf_path or (Path(app.resume_path) if app.resume_path and Path(app.resume_path).exists() else None)
    resolved_bundle = bundle
    if isinstance(bundle, TailoredDocumentBundle) and not bundle.bullets and resolved_pdf:
        bundle_file = resolved_pdf.with_suffix(".bundle.json")
        if bundle_file.exists():
            resolved_bundle = TailoredDocumentBundle.model_validate_json(
                bundle_file.read_text(encoding="utf-8")
            )

    report: VerificationReport = verify_application_package(
        resolved_bundle,
        fb,
        profile=prof,
        answer_memory=mem,
        proposed_answers=proposed_answers,
        pdf_bytes_or_path=resolved_pdf,
        llm_verify_fn=llm_verify_fn,
    )
    resume_sha = (
        sha256_bytes(resolved_pdf.read_bytes())
        if resolved_pdf is not None and resolved_pdf.exists()
        else ""
    )
    db.save_verification_report(
        application_id,
        passed=report.passed,
        deterministic_passed=report.deterministic_passed,
        summary=report.summary,
        issues_json=json.dumps([i.model_dump(mode="json") for i in report.issues]),
        ats_report_json=report.ats_report.model_dump_json() if report.ats_report else None,
        resume_sha256=resume_sha,
    )
    if report.passed and db.get_workflow_state(application_id) == ApplicationState.DOCUMENTS_GENERATED.value:
        transition_application(
            db,
            application_id,
            ApplicationState.DOCUMENTS_VERIFIED,
            actor="core.verifier",
            reason=report.summary or "Deterministic verification passed",
        )

    return {
        "application_id": application_id,
        "report": report.model_dump(mode="json"),
        "workflow_state": db.get_workflow_state(application_id),
    }


def inspect_application_form(
    db: Database,
    application_id: int,
    *,
    raw_fields: list[dict[str, Any]],
    profile_path: Path | None = None,
    answer_memory_path: Path | None = None,
    site_terms_verified: bool = False,
) -> dict[str, Any]:
    """Classify form fields, draft non-invented answers, and return policy/handoff plan."""
    app = db.get_application(application_id)
    if app is None:
        raise KeyError(f"Application {application_id} not found")

    prof = _load_optional_profile(profile_path)
    mem = _load_optional_answer_memory(answer_memory_path)
    decision = evaluate_portal_policy(
        app.apply_url,
        app.platform,
        site_terms_verified=site_terms_verified,
    )
    plan = build_form_plan(
        raw_fields,
        portal=decision.portal,
        job_url=app.apply_url,
        profile=prof,
        answer_memory=mem,
        resume_path=app.resume_path or "",
        cover_letter_text=app.cover_letter_text or "",
        cover_letter_path=app.cover_letter_path or "",
    )
    handoff = ManualHandoffProvider().prepare(
        app.apply_url,
        portal=decision.portal,
        prepared_docs={
            k: v
            for k, v in {
                "resume_pdf": app.resume_path or "",
                "cover_letter": app.cover_letter_path or "",
            }.items()
            if v
        },
        form_plan=plan,
    )
    return {
        "application_id": application_id,
        "policy": decision.model_dump(mode="json"),
        "form_plan": plan.model_dump(mode="json"),
        "handoff": handoff.model_dump(mode="json"),
    }


def review_and_approve_application(
    db: Database,
    application_id: int,
    *,
    proposed_answers: dict[str, Any] | None = None,
    approve: bool = False,
    actor: str = "user",
) -> dict[str, Any]:
    """Advance verified package through HUMAN_REVIEW -> APPLICATION_READY -> HUMAN_SUBMISSION_APPROVAL."""
    app = db.get_application(application_id)
    if app is None:
        raise KeyError(f"Application {application_id} not found")

    cur = db.get_workflow_state(application_id)
    if cur == ApplicationState.DOCUMENTS_VERIFIED.value:
        transition_application(db, application_id, ApplicationState.HUMAN_REVIEW, actor=actor, reason="Entered human review")
        cur = ApplicationState.HUMAN_REVIEW.value
    if cur == ApplicationState.HUMAN_REVIEW.value:
        transition_application(db, application_id, ApplicationState.APPLICATION_READY, actor=actor, reason="Package ready for approval")
        cur = ApplicationState.APPLICATION_READY.value

    snapshot_dict: dict[str, Any] | None = None
    if approve:
        ver = db.get_latest_verification_report(application_id)
        if ver is not None and not ver["passed"]:
            raise ValueError("Cannot approve application: latest verification report failed")
        if cur != ApplicationState.APPLICATION_READY.value:
            raise ValueError(f"Application must be APPLICATION_READY before approval (currently {cur})")

        answers = proposed_answers or {}
        resume_bytes = Path(app.resume_path).read_bytes() if app.resume_path and Path(app.resume_path).exists() else b""
        snap = create_approval_snapshot(
            application_id=application_id,
            employer=app.company,
            job_title=app.job_title,
            job_url=app.apply_url,
            resume_bytes=resume_bytes,
            cover_letter_text=app.cover_letter_text or "",
            proposed_answers=answers,
            policy_version=POLICY_VERSION,
        )
        db.save_approval_snapshot(snap, proposed_answers=answers)
        transition_application(
            db,
            application_id,
            ApplicationState.HUMAN_SUBMISSION_APPROVAL,
            actor=actor,
            reason="Explicit human SHA-256 approval granted",
            metadata={"snapshot_sha256": snap.snapshot_sha256},
        )
        snapshot_dict = snap.model_dump(mode="json")

    return {
        "application_id": application_id,
        "workflow_state": db.get_workflow_state(application_id),
        "approval_snapshot": snapshot_dict,
        "cover_letter_sha256": sha256_text(app.cover_letter_text or ""),
    }


def _infer_official_domain(url: str) -> str:
    """Return employer domain only for first-party career URLs (never ATS hosts)."""
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    ats_hosts = (
        "greenhouse.io",
        "lever.co",
        "ashbyhq.com",
        "myworkdayjobs.com",
        "workday.com",
        "bamboohr.com",
        "linkedin.com",
        "naukri.com",
        "indeed.com",
    )
    if not host or any(h in host for h in ats_hosts):
        return ""
    for prefix in ("www.", "careers.", "jobs.", "apply."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host


def build_grounded_resume_and_cover_letter(
    *,
    profile: ProfileDocument | None,
    fact_bank: FactBank | None,
    company: str,
    job_title: str,
    description: str,
    research_report: dict[str, Any] | None = None,
) -> tuple[str, str, list[TailoredBullet]]:
    """Build deterministic resume Markdown and formal cover letter strictly from verified facts."""
    name = profile.personal.full_name if profile else "Candidate"
    email = profile.personal.email if profile else ""
    phone = profile.personal.phone if profile else ""
    location = profile.personal.location if profile else ""
    linkedin = profile.personal.linkedin_url if profile else ""
    portfolio = profile.personal.portfolio_url if profile else ""
    contact_parts = [p for p in (email, phone, location, linkedin, portfolio) if p]

    desc_l = (description or "").lower()
    facts = fact_bank.facts if fact_bank else []

    scored_facts: list[tuple[int, Any]] = []
    for fact in facts:
        approved = [c for c in fact.claims if c.verified]
        if not approved:
            continue
        tech_hits = sum(1 for t in fact.technologies if t.lower() in desc_l)
        title_hits = sum(1 for w in fact.title.lower().split() if len(w) > 3 and w in desc_l)
        scored_facts.append((tech_hits * 3 + title_hits, fact))

    scored_facts.sort(key=lambda item: (-item[0], item[1].id))
    selected_facts = [f for _, f in scored_facts]

    # Separate verified experiences vs projects vs education/skills/achievements
    exp_facts = [f for f in selected_facts if f.category == "experience"][:3]
    proj_facts = [f for f in selected_facts if f.category == "project"][:3]
    edu_facts = [f for f in selected_facts if f.category == "education"]
    all_techs: list[str] = []
    for f in selected_facts:
        for t in f.technologies:
            if t not in all_techs:
                all_techs.append(t)

    prioritized_techs = [t for t in all_techs if t.lower() in desc_l] + [
        t for t in all_techs if t.lower() not in desc_l
    ]

    lines: list[str] = [f"# {name}"]
    if contact_parts:
        lines.append(" | ".join(contact_parts))
    lines.append("")

    role_line = job_title or "Software Engineer"
    tech_focus = ", ".join(prioritized_techs[:6]) if prioritized_techs else "software systems"
    edu_summary = ""
    if profile and profile.education.degree:
        edu_summary = profile.education.degree
        if profile.education.specialization:
            edu_summary += f" in {profile.education.specialization}"
        if profile.education.institution:
            edu_summary += f" at {profile.education.institution}"
    lines.extend([
        "## Summary",
        (
            f"Candidate targeting {role_line}"
            + (f" ({edu_summary})" if edu_summary else "")
            + f", applying verified work across {tech_focus}."
        ),
        "",
    ])

    if prioritized_techs:
        lines.extend(["## Skills", f"- Technical Skills: {', '.join(prioritized_techs[:14])}", ""])

    chosen_bullets: list[TailoredBullet] = []

    def _append_fact_group(heading: str, group: list[Any], max_claims_each: int = 2) -> None:
        if not group:
            return
        lines.append(f"## {heading}")
        for fact in group:
            org = fact.company or fact.institution
            header_bits = [fact.title]
            if org and org.lower() not in fact.title.lower():
                header_bits.append(org)
            if fact.dates:
                header_bits.append(fact.dates)
            lines.append(f"### {' — '.join(header_bits)}")
            verified_claims = [c for c in fact.claims if c.verified][:max_claims_each]
            for claim in verified_claims:
                lines.append(f"- {claim.text}")
                chosen_bullets.append(
                    TailoredBullet(
                        text=claim.text,
                        claim_refs=[claim.id],
                        fact_ids=[fact.id],
                        technologies_used=list(fact.technologies),
                    )
                )
            lines.append("")

    _append_fact_group("Experience", exp_facts, max_claims_each=2)
    _append_fact_group("Projects", proj_facts, max_claims_each=2)

    lines.append("## Education")
    if profile and (profile.education.degree or profile.education.institution):
        deg = profile.education.degree
        if profile.education.specialization:
            deg = f"{deg} ({profile.education.specialization})" if deg else profile.education.specialization
        edu_parts = [p for p in (deg, profile.education.institution, profile.education.graduation_year) if p]
        lines.append(f"- {' | '.join(edu_parts)}")
    if edu_facts:
        for ef in edu_facts:
            sub = ef.institution or ef.title
            if profile and profile.education.institution and sub.lower() == profile.education.institution.lower():
                continue
            bits = [ef.title]
            if ef.institution and ef.institution.lower() not in ef.title.lower():
                bits.append(ef.institution)
            if ef.dates:
                bits.append(ef.dates)
            lines.append(f"- {' — '.join(bits)}")
    lines.append("")

    resume_md = "\n".join(lines).strip() + "\n"

    # Formal cover letter grounded in verified project/experience facts & verified research only
    highlighted_items = []
    for f in (exp_facts + proj_facts)[:2]:
        tech_list = ", ".join(f.technologies[:4])
        label = f"{f.title}" + (f" ({tech_list})" if tech_list else "")
        highlighted_items.append(label)

    official_note = ""
    if research_report:
        for claim_item in research_report.get("claims", []):
            if claim_item.get("source_tier") == "official" and claim_item.get("claim"):
                official_note = str(claim_item["claim"]).strip()[:180]
                break

    body_p1 = (
        f"I am applying for the {role_line} position at {company}. "
        + (f"My academic background includes {edu_summary}. " if edu_summary else "")
        + (
            f"Based on {company}'s official materials ({official_note}), this role aligns closely with my engineering focus."
            if official_note
            else f"Your engineering focus on {tech_focus} matches my hands-on technical work."
        )
    )
    body_p2 = (
        f"Across verified work including {' and '.join(highlighted_items)}, "
        f"I have built production-style services and tooling using {tech_focus}. "
        "My attached resume details the verified implementation outcomes from these efforts without overstating scope."
        if highlighted_items
        else f"My verified technical background centers on {tech_focus}."
    )
    body_p3 = (
        "I welcome the opportunity to contribute thoughtfully to your team and discuss how my experience fits this role. "
        "Thank you for your time and consideration."
    )
    cl_lines = [
        "Dear Hiring Team,",
        "",
        body_p1,
        "",
        body_p2,
        "",
        body_p3,
        "",
        "Sincerely,",
        name,
    ]
    cover_letter_text = "\n".join(cl_lines).strip() + "\n"
    return resume_md, cover_letter_text, chosen_bullets


def classify_workflow_failure(stage: str, error: Exception | str) -> dict[str, Any]:
    """Classify a pipeline failure cleanly for dogfooding diagnostics & safe recovery."""
    msg = str(error)
    lower = msg.lower()
    if stage == "submit" or "unknown" in lower:
        return {
            "failure_stage": stage,
            "failure_root_cause": msg,
            "retry_safe": False,
            "user_intervention_required": True,
            "invalidates_previous_approval": True,
            "recovery_action": "Do not auto-retry uncertain submission. Inspect portal status manually and record outcome.",
        }
    if stage == "retrieval" or any(m in lower for m in ("403", "401", "429", "captcha", "anti-bot", "blocked")):
        return {
            "failure_stage": stage,
            "failure_root_cause": msg,
            "retry_safe": False,
            "user_intervention_required": True,
            "invalidates_previous_approval": False,
            "recovery_action": "Open URL in your normal browser and pass --jd-file <path> to continue locally.",
        }
    if stage in ("verify", "prepare"):
        return {
            "failure_stage": stage,
            "failure_root_cause": msg,
            "retry_safe": True,
            "user_intervention_required": True,
            "invalidates_previous_approval": True,
            "recovery_action": "Fix document provenance or FactBank mismatch and regenerate before approving.",
        }
    return {
        "failure_stage": stage,
        "failure_root_cause": msg,
        "retry_safe": False,
        "user_intervention_required": True,
        "invalidates_previous_approval": False,
        "recovery_action": "Review error details with `applyforge application review <ID>`.",
    }


def _redact_form_log(form_result: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return non-sensitive form field log entries (never persisting raw sensitive values)."""
    if not form_result:
        return []
    plan = form_result.get("form_plan") or {}
    entries: list[dict[str, Any]] = []
    for item in plan.get("drafts", []):
        requires_conf = bool(item.get("requires_user_confirmation"))
        entries.append({
            "field_name": item.get("field_name"),
            "label": item.get("label"),
            "taxonomy_category": item.get("taxonomy_category"),
            "confidence": item.get("confidence"),
            "answer_source": item.get("answer_source"),
            "requires_user_confirmation": requires_conf,
            "proposed_preview": "[REDACTED_SENSITIVE]" if requires_conf else str(item.get("proposed_value") or "")[:80],
        })
    return entries


def run_guided_application_session(
    db: Database,
    *,
    job_url: str,
    jd_text: str = "",
    company: str = "",
    job_title: str = "",
    location: str = "",
    official_domain: str = "",
    requisition_id: str = "",
    template: str = "classic",
    resume_markdown: str = "",
    cover_letter_text: str = "",
    raw_fields: list[dict[str, Any]] | None = None,
    fetch_live_research: bool = False,
    inspect_browser: bool = False,
    site_terms_verified: bool = False,
    approve: bool = False,
    mode: str = "review",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Orchestrate the guided CLI session from JOB_URL through verification, forms, and safe review."""
    from bot.search.web_ats import fetch_job_from_url, fetch_public_ats_questions
    from core.ats_validation import inspect_pdf_visual_layout

    profile_path, facts_dir, answer_memory_path = _resolve_user_paths(data_dir)
    profile_doc = _load_optional_profile(profile_path)
    fact_bank = _load_optional_fact_bank(facts_dir)

    app_id: int | None = None
    portal = "web_ats"
    effective_title = job_title
    effective_company = company
    effective_location = location
    effective_desc = jd_text
    effective_req = requisition_id
    research_sources: list[str] = []
    fit_decision: str | None = None
    fit_score: int | None = None
    resume_sha: str | None = None
    cl_sha: str | None = None
    paths: dict[str, Any] = {}
    verification_out: dict[str, Any] | None = None
    visual_qa: dict[str, Any] | None = None
    form_out: dict[str, Any] | None = None
    review_out: dict[str, Any] | None = None
    failure_info: dict[str, Any] | None = None
    stage = "retrieval"

    try:
        # 1. Retrieval (if jd_text not explicitly provided)
        if not effective_desc.strip():
            raw_job = fetch_job_from_url(job_url)
            effective_title = effective_title or raw_job.title
            effective_company = effective_company or raw_job.company
            effective_location = effective_location or raw_job.location
            effective_desc = raw_job.description
            effective_req = effective_req or raw_job.external_id
            portal = raw_job.platform or portal
        else:
            effective_title = effective_title or "Target Role"
            effective_company = effective_company or "Target Company"

        # 2. Analysis (liveness, policy, dedup, scam)
        stage = "analysis"
        analysis_out = analyze_posting(
            db,
            url=job_url,
            title=effective_title,
            company=effective_company,
            description=effective_desc,
            location=effective_location,
            platform=portal,
            requisition_id=effective_req,
            check_liveness_flag=True,
        )
        app_id = analysis_out.get("application_id")
        portal = str(analysis_out.get("portal") or portal)
        if app_id is None:
            matched_id = (analysis_out.get("dedup") or {}).get("matched_application_id")
            if matched_id is not None:
                app_id = int(matched_id)
            else:
                failure_info = classify_workflow_failure("analysis", "Duplicate posting without retrievable ID")
                return {
                    "application_id": None,
                    "stage": "analysis",
                    "analysis": analysis_out,
                    "failure": failure_info,
                    "workflow_state": "DUPLICATE",
                }

        # 3. Fit scoring
        stage = "fit"
        score_out = score_application(
            db,
            app_id,
            job_payload={"title": effective_title, "location": effective_location, "description": effective_desc},
            profile_path=profile_path,
            facts_dir=facts_dir,
        )
        fit_data = score_out.get("fit") or {}
        fit_decision = str(fit_data.get("decision") or "")
        fit_score = int(fit_data.get("total_score") or 0)

        # 4. Company research
        stage = "research"
        inferred_domain = official_domain or _infer_official_domain(job_url)
        research_out = research_employer(
            db,
            company=effective_company,
            official_domain=inferred_domain,
            target_role=effective_title,
            fetch_live=fetch_live_research,
        )
        research_sources = [
            str(c.get("source")) for c in research_out.get("claims", []) if c.get("source")
        ]

        # 5. Document drafting & LaTeX/PDF generation
        stage = "prepare"
        chosen_bullets: list[TailoredBullet] | None = None
        if not resume_markdown.strip():
            gen_md, gen_cl, chosen_bullets = build_grounded_resume_and_cover_letter(
                profile=profile_doc,
                fact_bank=fact_bank,
                company=effective_company,
                job_title=effective_title,
                description=effective_desc,
                research_report=research_out,
            )
            resume_markdown = gen_md
            if not cover_letter_text.strip():
                cover_letter_text = gen_cl

        prep_out = prepare_application_package(
            db,
            app_id,
            resume_markdown=resume_markdown,
            cover_letter_text=cover_letter_text,
            bullets=chosen_bullets,
            template=template,
            facts_dir=facts_dir,
            data_dir=data_dir,
        )
        paths = prep_out.get("paths") or {}
        resume_sha = prep_out.get("resume_sha256")
        cl_sha = sha256_text(cover_letter_text or "")

        # 6. Verification + PDF Visual Layout inspection
        stage = "verify"
        bundle_payload = prep_out.get("bundle") or TailoredDocumentBundle(
            resume_markdown=resume_markdown,
            cover_letter_text=cover_letter_text,
            metadata=DocumentBuildMetadata(template_name=template),
        )
        verification_out = verify_application(
            db,
            app_id,
            bundle=bundle_payload,
            facts_dir=facts_dir,
            profile_path=profile_path,
            answer_memory_path=answer_memory_path,
        )
        res_pdf = paths.get("resume_pdf_path")
        if res_pdf and Path(res_pdf).exists():
            visual_qa = inspect_pdf_visual_layout(
                Path(res_pdf),
                source_markdown=resume_markdown,
                max_pages=2,
            ).model_dump(mode="json")

        # 7. Form discovery & answer planning
        stage = "form"
        fields = list(raw_fields or [])
        browser_info: dict[str, Any] | None = None
        if not fields and inspect_browser:
            from bot.browser import inspect_url_form_fields

            browser_info = inspect_url_form_fields(
                job_url, site_terms_verified=site_terms_verified
            )
            if not browser_info.get("blocked"):
                fields = list(browser_info.get("fields") or [])
        if not fields:
            fields = fetch_public_ats_questions(job_url)

        form_out = inspect_application_form(
            db,
            app_id,
            raw_fields=fields,
            profile_path=profile_path,
            answer_memory_path=answer_memory_path,
            site_terms_verified=site_terms_verified,
        )

        # 8. Review transition (never auto-submitting; approval only if explicitly requested & verified)
        stage = "review"
        ver_passed = bool((verification_out.get("report") or {}).get("passed", False))
        if not ver_passed:
            db.invalidate_approval_snapshots(app_id)
            failure_info = classify_workflow_failure(
                "verify",
                (verification_out.get("report") or {}).get("summary") or "Verification failed",
            )
        review_answers = {
            str(d.get("field_name")): d.get("proposed_value")
            for d in ((form_out.get("form_plan") or {}).get("drafts") or [])
            if d.get("proposed_value") is not None and not d.get("requires_user_confirmation")
        }
        can_approve = bool(approve and mode != "dry-run" and ver_passed)
        review_out = review_and_approve_application(
            db,
            app_id,
            proposed_answers=review_answers,
            approve=can_approve,
            actor="cli:apply",
        )

        snap = (review_out.get("approval_snapshot") or {}) if review_out else {}
        wf_state = db.get_workflow_state(app_id) or "NEW"
        db.save_dogfooding_log(
            application_id=app_id,
            job_url=job_url,
            requisition_id=effective_req or None,
            company=effective_company,
            job_title=effective_title,
            portal=portal,
            stage=stage,
            fit_decision=fit_decision,
            fit_score=fit_score,
            research_sources_json=json.dumps(research_sources),
            resume_md_path=paths.get("resume_md_path"),
            resume_pdf_path=paths.get("resume_pdf_path"),
            resume_sha256=resume_sha,
            cover_letter_path=paths.get("cover_letter_pdf_path") or paths.get("cover_letter_txt_path"),
            cover_letter_sha256=cl_sha,
            verification_passed=ver_passed,
            verification_summary=str((verification_out.get("report") or {}).get("summary") or ""),
            form_fields_json=json.dumps(_redact_form_log(form_out)),
            approval_snapshot_sha256=snap.get("snapshot_sha256"),
            workflow_state=wf_state,
            failure_stage=failure_info["failure_stage"] if failure_info else None,
            failure_root_cause=failure_info["failure_root_cause"] if failure_info else None,
            retry_safe=failure_info["retry_safe"] if failure_info else False,
            user_intervention_required=failure_info["user_intervention_required"] if failure_info else False,
            invalidates_previous_approval=failure_info["invalidates_previous_approval"] if failure_info else False,
            recovery_action=failure_info["recovery_action"] if failure_info else None,
        )

        return {
            "application_id": app_id,
            "stage": stage,
            "portal": portal,
            "job_url": job_url,
            "company": effective_company,
            "job_title": effective_title,
            "location": effective_location,
            "analysis": analysis_out,
            "fit": score_out,
            "research": research_out,
            "package": prep_out,
            "verification": verification_out,
            "visual_qa": visual_qa,
            "browser_inspection": browser_info,
            "form": form_out,
            "review": review_out,
            "failure": failure_info,
            "workflow_state": wf_state,
        }
    except Exception as exc:
        failure_info = classify_workflow_failure(stage, exc)
        if app_id is not None and failure_info["invalidates_previous_approval"]:
            db.invalidate_approval_snapshots(app_id)
        db.save_dogfooding_log(
            application_id=app_id,
            job_url=job_url,
            requisition_id=effective_req or None,
            company=effective_company or "Unknown",
            job_title=effective_title or "Target Role",
            portal=portal,
            stage=stage,
            fit_decision=fit_decision,
            fit_score=fit_score,
            research_sources_json=json.dumps(research_sources),
            resume_md_path=paths.get("resume_md_path"),
            resume_pdf_path=paths.get("resume_pdf_path"),
            resume_sha256=resume_sha,
            cover_letter_path=paths.get("cover_letter_pdf_path") or paths.get("cover_letter_txt_path"),
            cover_letter_sha256=cl_sha,
            verification_passed=(verification_out.get("report") or {}).get("passed") if verification_out else None,
            verification_summary=str((verification_out.get("report") or {}).get("summary") or "") if verification_out else None,
            form_fields_json=json.dumps(_redact_form_log(form_out)),
            workflow_state=(db.get_workflow_state(app_id) or "NEW") if app_id is not None else "NEW",
            failure_stage=failure_info["failure_stage"],
            failure_root_cause=failure_info["failure_root_cause"],
            retry_safe=failure_info["retry_safe"],
            user_intervention_required=failure_info["user_intervention_required"],
            invalidates_previous_approval=failure_info["invalidates_previous_approval"],
            recovery_action=failure_info["recovery_action"],
        )
        return {
            "application_id": app_id,
            "stage": stage,
            "portal": portal,
            "job_url": job_url,
            "company": effective_company or "Unknown",
            "job_title": effective_title or "Target Role",
            "location": effective_location,
            "failure": failure_info,
            "workflow_state": (db.get_workflow_state(app_id) or "NEW") if app_id is not None else "NEW",
        }


def get_profile_summary(data_dir: Path | None = None) -> dict[str, Any]:
    """Return non-secret summary of candidate profile, FactBank, and AnswerMemory."""
    profile_path, facts_dir, memory_path = _resolve_user_paths(data_dir)
    profile_doc = _load_optional_profile(profile_path)
    fact_bank = _load_optional_fact_bank(facts_dir)
    answer_mem = _load_optional_answer_memory(memory_path)

    total_claims = 0
    verified_claims = 0
    categories: dict[str, int] = {}
    if fact_bank:
        for fact in fact_bank.facts:
            categories[fact.category] = categories.get(fact.category, 0) + 1
            for claim in fact.claims:
                total_claims += 1
                if claim.verified:
                    verified_claims += 1

    answers_total = len(answer_mem.answers) if answer_mem else 0
    answers_approved = sum(
        1 for a in (answer_mem.answers if answer_mem else []) if a.status == "approved"
    )
    return {
        "profile_path": str(profile_path),
        "profile_exists": profile_path.exists(),
        "personal": {
            "full_name": profile_doc.personal.full_name if profile_doc else "",
            "email": profile_doc.personal.email if profile_doc else "",
            "location": profile_doc.personal.location if profile_doc else "",
            "linkedin_url": profile_doc.personal.linkedin_url if profile_doc else "",
            "portfolio_url": profile_doc.personal.portfolio_url if profile_doc else "",
        },
        "education": profile_doc.education.model_dump() if profile_doc else {},
        "preferences": profile_doc.preferences.model_dump() if profile_doc else {},
        "fact_bank": {
            "dir": str(facts_dir),
            "facts_count": len(fact_bank.facts) if fact_bank else 0,
            "categories": categories,
            "total_claims": total_claims,
            "verified_claims": verified_claims,
            "unverified_claims": total_claims - verified_claims,
            "technologies": fact_bank.all_technologies() if fact_bank else [],
        },
        "answer_memory": {
            "path": str(memory_path),
            "total_entries": answers_total,
            "approved_entries": answers_approved,
            "needs_confirmation": answers_total - answers_approved,
        },
    }


def get_application_review_bundle(db: Database, application_id: int) -> dict[str, Any]:
    """Assemble full review dossier for ``applyforge application review <ID>``."""
    app = db.get_application(application_id)
    if app is None:
        raise KeyError(f"Application {application_id} not found")
    snap = db.get_latest_approval_snapshot(application_id)
    return {
        "application": app.model_dump(mode="json"),
        "workflow_state": db.get_workflow_state(application_id),
        "events": db.get_application_events(application_id),
        "verification": db.get_latest_verification_report(application_id),
        "company_research": db.get_company_research(app.company),
        "approval_snapshot": snap.model_dump(mode="json") if snap else None,
        "dogfooding_logs": db.get_dogfooding_logs(application_id=application_id, limit=10),
    }
