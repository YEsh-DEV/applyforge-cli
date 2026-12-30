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
            raw_bullets = [
                ln.strip()[2:].strip()
                for ln in resume_markdown.splitlines()
                if ln.strip().startswith(("- ", "* "))
            ]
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
