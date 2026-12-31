#![forbid(unsafe_code)]

use applyforge_browser_client::{
    BrowserInspectResponse, PrefillRequest, inspect_form_controls, prefill_form_and_pause,
};
use applyforge_documents::{
    GeneratedPackagePaths, build_grounded_resume_and_cover_letter, inspect_pdf_visual_layout,
    render_latex_package, verify_application_package,
};
use applyforge_domain::{
    ApplicationRecord, ApplicationState, ApprovalSnapshot, CanonicalFormField,
    CompanyResearchReport, DedupMatch, DocumentBuildMetadata, DogfoodingLog, FitGateResult,
    FormPlan, FormReviewToken, JobIdentity, PolicyDecision, RawJob, ScamClassification,
    TailoredBullet, TailoredDocumentBundle, VerificationReport, VisualQAReport, WorkflowFailure,
};
use applyforge_intelligence::{
    assess_fit, build_form_plan, candidate_skills_from_facts, classify_scam, find_duplicate,
    research_company, wrap_untrusted_content,
};
use applyforge_policy::{
    ApprovalPayload, POLICY_VERSION, PolicySignals, create_approval_snapshot,
    create_form_review_token, evaluate_portal_policy, sha256_text,
};
use applyforge_profile::{
    ProfileSummary, assert_no_forbidden_secrets, load_answer_memory, load_fact_bank, load_profile,
    redact_sensitive_data, resolve_user_paths, summarize_profile,
};
use applyforge_sources::{
    LivenessResult, SearchFilter, check_job_liveness, fetch_job_from_url,
    fetch_public_ats_questions, search_public_ats_boards,
};
use applyforge_store::{ApplicationMetadataUpdate, NewApplication, SqliteStore};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};
use thiserror::Error;
use url::Url;

#[derive(Debug, Error)]
pub enum WorkflowError {
    #[error("profile error: {0}")]
    Profile(#[from] applyforge_profile::ProfileError),
    #[error("store error: {0}")]
    Store(#[from] applyforge_store::StoreError),
    #[error("source error: {0}")]
    Source(#[from] applyforge_sources::SourceError),
    #[error("document error: {0}")]
    Document(#[from] applyforge_documents::DocumentError),
    #[error("browser error: {0}")]
    Browser(#[from] applyforge_browser_client::BrowserError),
    #[error("policy error: {0}")]
    Policy(#[from] applyforge_policy::PolicyError),
    #[error("{0}")]
    Validation(String),
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SearchResultItem {
    pub job: RawJob,
    pub fit: FitGateResult,
    pub duplicate: bool,
    pub saved_application_id: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AnalysisResult {
    pub application_id: Option<i64>,
    pub portal: String,
    pub policy: PolicyDecision,
    pub liveness: Option<LivenessResult>,
    pub dedup: DedupMatch,
    pub scam: ScamClassification,
    pub injection_detected: bool,
    pub workflow_state: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GuidedApplyOptions {
    pub job_url: String,
    pub jd_text: String,
    pub company: String,
    pub job_title: String,
    pub location: String,
    pub official_domain: String,
    pub template: String,
    pub resume_markdown: String,
    pub cover_letter_text: String,
    pub raw_fields: Vec<CanonicalFormField>,
    pub approved_answers_override: Value,
    pub fetch_live_research: bool,
    pub inspect_browser: bool,
    pub prefill_only: bool,
    pub site_terms_verified: bool,
    pub dry_run: bool,
    pub approve: bool,
    pub keep_open_ms: u64,
}

impl Default for GuidedApplyOptions {
    fn default() -> Self {
        Self {
            job_url: String::new(),
            jd_text: String::new(),
            company: String::new(),
            job_title: String::new(),
            location: String::new(),
            official_domain: String::new(),
            template: "classic".to_owned(),
            resume_markdown: String::new(),
            cover_letter_text: String::new(),
            raw_fields: Vec::new(),
            approved_answers_override: Value::Object(Map::new()),
            fetch_live_research: false,
            inspect_browser: false,
            prefill_only: false,
            site_terms_verified: false,
            dry_run: true,
            approve: false,
            keep_open_ms: 5000,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GuidedSessionOutput {
    pub application_id: Option<i64>,
    pub stage: String,
    pub portal: String,
    pub job_url: String,
    pub company: String,
    pub job_title: String,
    pub analysis: Option<AnalysisResult>,
    pub fit: Option<FitGateResult>,
    pub research: Option<CompanyResearchReport>,
    pub resume_pdf_path: Option<String>,
    pub resume_compiler: Option<String>,
    pub cover_letter_pdf_path: Option<String>,
    pub verification: Option<VerificationReport>,
    pub visual_qa: Option<VisualQAReport>,
    pub browser_inspection: Option<BrowserInspectResponse>,
    pub form_plan: Option<FormPlan>,
    pub form_review_token: Option<FormReviewToken>,
    pub approval_snapshot: Option<ApprovalSnapshot>,
    pub prefill_result: Option<BrowserInspectResponse>,
    pub failure: Option<WorkflowFailure>,
    pub workflow_state: String,
}

#[must_use]
pub fn classify_workflow_failure(stage: &str, err: &str) -> WorkflowFailure {
    let lower = err.to_ascii_lowercase();
    if stage == "submit" || lower.contains("unknown") {
        return WorkflowFailure {
            failure_stage: stage.to_owned(),
            failure_root_cause: redact_sensitive_data(err),
            retry_safe: false,
            user_intervention_required: true,
            invalidates_previous_approval: true,
            recovery_action: "Do not auto-retry uncertain submission. Inspect portal status manually and record outcome.".to_owned(),
        };
    }
    if stage == "retrieval"
        || ["403", "401", "429", "captcha", "anti-bot", "blocked"]
            .iter()
            .any(|k| lower.contains(k))
    {
        return WorkflowFailure {
            failure_stage: stage.to_owned(),
            failure_root_cause: redact_sensitive_data(err),
            retry_safe: false,
            user_intervention_required: true,
            invalidates_previous_approval: false,
            recovery_action:
                "Open URL in your normal browser and pass --jd-file <path> to continue locally."
                    .to_owned(),
        };
    }
    if matches!(stage, "verify" | "prepare") {
        return WorkflowFailure {
            failure_stage: stage.to_owned(),
            failure_root_cause: redact_sensitive_data(err),
            retry_safe: true,
            user_intervention_required: true,
            invalidates_previous_approval: true,
            recovery_action:
                "Fix document provenance or FactBank mismatch and regenerate before approving."
                    .to_owned(),
        };
    }
    WorkflowFailure {
        failure_stage: stage.to_owned(),
        failure_root_cause: redact_sensitive_data(err),
        retry_safe: false,
        user_intervention_required: true,
        invalidates_previous_approval: false,
        recovery_action: "Review details with `applyforge application review <ID>`.".to_owned(),
    }
}

#[must_use]
pub fn infer_official_domain(url_str: &str) -> String {
    let Ok(parsed) = Url::parse(url_str) else {
        return String::new();
    };
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    let ats_hosts = [
        "greenhouse.io",
        "lever.co",
        "ashbyhq.com",
        "myworkdayjobs.com",
        "workday.com",
        "bamboohr.com",
        "linkedin.com",
        "naukri.com",
        "indeed.",
    ];
    if host.is_empty() || ats_hosts.iter().any(|h| host.contains(h)) {
        return String::new();
    }
    host.trim_start_matches("www.")
        .trim_start_matches("careers.")
        .trim_start_matches("jobs.")
        .trim_start_matches("apply.")
        .to_owned()
}

pub fn search_jobs(
    store: &SqliteStore,
    data_dir: Option<&Path>,
    boards: &[String],
    filter: &SearchFilter,
    save_to_db: bool,
) -> Result<Vec<SearchResultItem>, WorkflowError> {
    let (prof_p, facts_d, _) = resolve_user_paths(data_dir);
    let profile = load_profile(&prof_p)?;
    let fb = load_fact_bank(&facts_d)?;
    let skills = candidate_skills_from_facts(&fb);
    let known = store.get_known_job_identities(500)?;

    let raw_jobs = search_public_ats_boards(boards, filter);
    let mut results = Vec::new();
    for job in raw_jobs {
        let fit = assess_fit(
            &job.title,
            &job.description,
            &job.location,
            profile.as_ref(),
            &skills,
            None,
        );
        let ident = JobIdentity {
            company_name: job.company.clone(),
            job_title_normalized: job.title.trim().to_ascii_lowercase(),
            location_normalized: job.location.trim().to_ascii_lowercase(),
            employment_type: String::new(),
            requisition_id: job.external_id.clone(),
            canonical_url: job.apply_url.clone(),
            description: job.description.chars().take(1500).collect(),
        };
        let dedup = find_duplicate(&ident, &known);
        let mut saved_id = None;
        if save_to_db && !dedup.is_duplicate && !store.exists(&job.external_id, &job.platform)? {
            let id = store.save_application(&NewApplication {
                external_id: &job.external_id,
                platform: &job.platform,
                job_title: &job.title,
                company: &job.company,
                location: &job.location,
                apply_url: &job.apply_url,
                match_score: fit.total_score,
                status: "discovered",
            })?;
            store.transition_application(
                id,
                ApplicationState::Analyzed,
                "workflow.search",
                Some("Saved via Rust search"),
                None,
                None,
            )?;
            saved_id = Some(id);
        }
        results.push(SearchResultItem {
            job,
            fit,
            duplicate: dedup.is_duplicate,
            saved_application_id: saved_id,
        });
    }
    results.sort_by_key(|a| std::cmp::Reverse(a.fit.total_score));
    Ok(results)
}

#[allow(clippy::too_many_arguments)]
pub fn analyze_posting(
    store: &SqliteStore,
    url_str: &str,
    title: &str,
    company: &str,
    description: &str,
    location: &str,
    platform: &str,
    req_id: &str,
    check_liveness_flag: bool,
) -> Result<AnalysisResult, WorkflowError> {
    let isolated = wrap_untrusted_content(
        if url_str.is_empty() {
            "manual"
        } else {
            url_str
        },
        description,
    );
    let liveness = if check_liveness_flag && url_str.starts_with("http") {
        Some(check_job_liveness(url_str))
    } else {
        None
    };
    let policy = evaluate_portal_policy(url_str, Some(platform), PolicySignals::default());
    let scam = classify_scam(title, description, url_str);

    let known = store.get_known_job_identities(500)?;
    let cand = JobIdentity {
        company_name: if company.is_empty() {
            "Unknown".to_owned()
        } else {
            company.to_owned()
        },
        job_title_normalized: if title.is_empty() {
            "role".to_owned()
        } else {
            title.trim().to_ascii_lowercase()
        },
        location_normalized: location.trim().to_ascii_lowercase(),
        employment_type: String::new(),
        requisition_id: req_id.trim().to_owned(),
        canonical_url: url_str.trim().to_owned(),
        description: description.chars().take(2000).collect(),
    };
    let dedup = find_duplicate(&cand, &known);

    let ext_id = if !req_id.trim().is_empty() {
        req_id.trim().to_owned()
    } else {
        let mut h = Sha256::new();
        h.update(url_str.as_bytes());
        format!("job-{}", &hex::encode(h.finalize())[..12])
    };
    let plat = if policy.portal != "unknown" {
        policy.portal.clone()
    } else if !platform.is_empty() {
        platform.to_owned()
    } else {
        "web_ats".to_owned()
    };

    let mut app_id = dedup.matched_application_id;
    if !dedup.is_duplicate && !store.exists(&ext_id, &plat)? {
        let id = store.save_application(&NewApplication {
            external_id: &ext_id,
            platform: &plat,
            job_title: if title.is_empty() {
                "Target Role"
            } else {
                title
            },
            company: if company.is_empty() {
                "Target Company"
            } else {
                company
            },
            location,
            apply_url: url_str,
            match_score: 0,
            status: "discovered",
        })?;
        store.update_metadata(
            id,
            &ApplicationMetadataUpdate {
                requisition_id: if req_id.is_empty() {
                    None
                } else {
                    Some(req_id)
                },
                scam_status: Some(match scam.classification {
                    applyforge_domain::ScamLevel::Safe => "safe",
                    applyforge_domain::ScamLevel::Suspicious => "suspicious",
                    applyforge_domain::ScamLevel::HighRiskScam => "high_risk_scam",
                }),
                ..Default::default()
            },
        )?;
        store.transition_application(
            id,
            ApplicationState::Analyzed,
            "core.workflow",
            Some("Posting analyzed (liveness, policy, dedup, scam)"),
            None,
            None,
        )?;
        app_id = Some(id);
    }

    let wf_state = match app_id {
        Some(id) => store
            .get_workflow_state(id)?
            .map(|s| s.as_str().to_owned())
            .unwrap_or_else(|| "ANALYZED".to_owned()),
        None => "DUPLICATE".to_owned(),
    };

    Ok(AnalysisResult {
        application_id: app_id,
        portal: plat,
        policy,
        liveness,
        dedup,
        scam,
        injection_detected: isolated.injection_detected,
        workflow_state: wf_state,
    })
}

pub fn score_application(
    store: &SqliteStore,
    data_dir: Option<&Path>,
    application_id: i64,
    description: &str,
    min_score: Option<i32>,
) -> Result<FitGateResult, WorkflowError> {
    let app = store
        .get_application(application_id)?
        .ok_or(applyforge_store::StoreError::NotFound(application_id))?;
    let (prof_p, facts_d, _) = resolve_user_paths(data_dir);
    let profile = load_profile(&prof_p)?;
    let fb = load_fact_bank(&facts_d)?;
    let skills = candidate_skills_from_facts(&fb);

    let fetched_desc = if description.trim().is_empty() && app.apply_url.starts_with("http") {
        fetch_job_from_url(&app.apply_url)
            .ok()
            .map(|r| r.description)
            .unwrap_or_default()
    } else {
        String::new()
    };
    let eff_desc = if !description.trim().is_empty() {
        description
    } else if !fetched_desc.is_empty() {
        fetched_desc.as_str()
    } else {
        app.job_title.as_str()
    };
    let fit = assess_fit(
        &app.job_title,
        eff_desc,
        app.location.as_deref().unwrap_or(""),
        profile.as_ref(),
        &skills,
        min_score,
    );
    store.update_metadata(
        application_id,
        &ApplicationMetadataUpdate {
            match_score: Some(fit.total_score),
            fit_decision: Some(&fit.decision),
            ..Default::default()
        },
    )?;

    if fit.eligible && store.get_workflow_state(application_id)? == Some(ApplicationState::Analyzed)
    {
        store.transition_application(
            application_id,
            ApplicationState::FitApproved,
            "core.workflow",
            Some(&format!(
                "Fit score {}/100 ({})",
                fit.total_score, fit.decision
            )),
            None,
            None,
        )?;
    }
    Ok(fit)
}

pub fn research_employer_and_save(
    store: &SqliteStore,
    company: &str,
    official_domain: &str,
    target_role: &str,
    fetch_live: bool,
) -> Result<CompanyResearchReport, WorkflowError> {
    let report = research_company(company, official_domain, target_role, fetch_live);
    let rep_json = serde_json::to_string(&report).unwrap_or_else(|_| "{}".to_owned());
    store.save_company_research(company, &report.official_domain, &rep_json)?;
    Ok(report)
}

pub fn prepare_application_package(
    store: &SqliteStore,
    data_dir: Option<&Path>,
    application_id: i64,
    resume_markdown: &str,
    cover_letter_text: &str,
    template: &str,
) -> Result<(GeneratedPackagePaths, Vec<TailoredBullet>), WorkflowError> {
    let app = store
        .get_application(application_id)?
        .ok_or(applyforge_store::StoreError::NotFound(application_id))?;
    let (prof_p, facts_d, _) = resolve_user_paths(data_dir);
    let profile = load_profile(&prof_p)?;
    let fb = load_fact_bank(&facts_d)?;

    // Map markdown bullets under non-skill/education headings to verified FactBank claims cleanly
    let mut bullets = Vec::new();
    let mut cur_heading = String::new();
    for line in resume_markdown.lines() {
        let s = line.trim();
        if let Some(h) = s.strip_prefix("## ") {
            cur_heading = h.trim().to_ascii_lowercase();
            continue;
        }
        if (s.starts_with("- ") || s.starts_with("* "))
            && !["skill", "educat", "academ", "tech", "tool", "stack"]
                .iter()
                .any(|k| cur_heading.contains(k))
        {
            let btxt = s[2..].trim();
            let mut matched_claims = Vec::new();
            let mut matched_facts = Vec::new();
            let mut matched_techs = Vec::new();
            for fact in &fb.facts {
                for c in fact.claims.iter().filter(|c| c.verified) {
                    if c.text == btxt || btxt.contains(&c.text[..c.text.len().min(32)]) {
                        matched_claims.push(c.id.clone());
                        if !matched_facts.contains(&fact.id) {
                            matched_facts.push(fact.id.clone());
                        }
                        matched_techs.extend(fact.technologies.clone());
                    }
                }
            }
            bullets.push(TailoredBullet {
                text: btxt.to_owned(),
                claim_refs: matched_claims,
                fact_ids: matched_facts,
                technologies_used: matched_techs,
            });
        }
    }

    let eff_data = applyforge_profile::resolve_data_dir(data_dir);
    let paths = render_latex_package(
        &app.company,
        &app.job_title,
        resume_markdown,
        cover_letter_text,
        template,
        Some(application_id),
        profile.as_ref(),
        &eff_data,
    )?;

    let res_pdf_str = paths.resume_pdf_path.display().to_string();
    let cl_path_str = paths
        .cover_letter_pdf_path
        .as_ref()
        .or(paths.cover_letter_txt_path.as_ref())
        .map(|p| p.display().to_string());

    store.update_metadata(
        application_id,
        &ApplicationMetadataUpdate {
            resume_path: Some(&res_pdf_str),
            cover_letter_path: cl_path_str.as_deref(),
            cover_letter_text: Some(cover_letter_text),
            resume_sha256: Some(&paths.resume_sha256),
            ..Default::default()
        },
    )?;

    if store.get_workflow_state(application_id)? == Some(ApplicationState::FitApproved) {
        store.transition_application(
            application_id,
            ApplicationState::DocumentsGenerated,
            "core.workflow",
            Some("Tailored package generated cleanly"),
            None,
            None,
        )?;
    }
    Ok((paths, bullets))
}

pub fn verify_and_record_application(
    store: &SqliteStore,
    data_dir: Option<&Path>,
    application_id: i64,
    resume_markdown: &str,
    cover_letter_text: &str,
    bullets: &[TailoredBullet],
) -> Result<VerificationReport, WorkflowError> {
    let app = store
        .get_application(application_id)?
        .ok_or(applyforge_store::StoreError::NotFound(application_id))?;
    let (prof_p, facts_d, mem_p) = resolve_user_paths(data_dir);
    let profile = load_profile(&prof_p)?;
    let fb = load_fact_bank(&facts_d)?;
    let mem = load_answer_memory(&mem_p)?;
    let pdf_path = app.resume_path.as_deref().map(PathBuf::from);
    let sha = app.resume_sha256.clone().unwrap_or_default();

    let bundle = TailoredDocumentBundle {
        resume_markdown: resume_markdown.to_owned(),
        cover_letter_text: cover_letter_text.to_owned(),
        bullets: bullets.to_vec(),
        metadata: DocumentBuildMetadata {
            fact_ids_used: vec![],
            claim_refs_used: vec![],
            template_name: "classic".to_owned(),
            resume_sha256: sha.clone(),
            cover_letter_sha256: sha256_text(cover_letter_text),
            provider: "rust_workflow".to_owned(),
            model: String::new(),
        },
    };

    let rep = verify_application_package(
        &bundle,
        &fb,
        profile.as_ref(),
        Some(&mem),
        pdf_path.as_deref(),
    );
    let issues_json = serde_json::to_string(&rep.issues).unwrap_or_else(|_| "[]".to_owned());
    store.save_verification_report(
        application_id,
        rep.passed,
        rep.deterministic_passed,
        &sha,
        &rep.summary,
        &issues_json,
    )?;
    if rep.passed
        && store.get_workflow_state(application_id)? == Some(ApplicationState::DocumentsGenerated)
    {
        store.transition_application(
            application_id,
            ApplicationState::DocumentsVerified,
            "core.verifier",
            Some(&rep.summary),
            None,
            None,
        )?;
    }
    Ok(rep)
}

pub fn review_and_approve_application(
    store: &SqliteStore,
    application_id: i64,
    proposed_answers: &Value,
    approve: bool,
    actor: &str,
) -> Result<Option<ApprovalSnapshot>, WorkflowError> {
    assert_no_forbidden_secrets(proposed_answers, "proposed_answers")?;
    let app = store
        .get_application(application_id)?
        .ok_or(applyforge_store::StoreError::NotFound(application_id))?;

    let mut cur = store.get_workflow_state(application_id)?;
    if cur == Some(ApplicationState::DocumentsVerified) {
        store.transition_application(
            application_id,
            ApplicationState::HumanReview,
            actor,
            Some("Entered human review"),
            None,
            None,
        )?;
        cur = Some(ApplicationState::HumanReview);
    }
    if cur == Some(ApplicationState::HumanReview) {
        store.transition_application(
            application_id,
            ApplicationState::ApplicationReady,
            actor,
            Some("Package ready for review"),
            None,
            None,
        )?;
        cur = Some(ApplicationState::ApplicationReady);
    }

    if !approve {
        return Ok(None);
    }

    let Some(ver) = store.get_latest_verification_report(application_id)? else {
        return Err(WorkflowError::Validation(
            "Cannot approve application: missing verification report".to_owned(),
        ));
    };
    if ver.get("passed").and_then(Value::as_bool) != Some(true) {
        return Err(WorkflowError::Validation(
            "Cannot approve application: verification failed".to_owned(),
        ));
    }
    if ver.get("resume_sha256").and_then(Value::as_str) != app.resume_sha256.as_deref() {
        return Err(WorkflowError::Validation(
            "Cannot approve application: stale verification report for modified resume".to_owned(),
        ));
    }
    if cur != Some(ApplicationState::ApplicationReady) {
        return Err(WorkflowError::Validation(
            "Application must reach APPLICATION_READY before approval".to_owned(),
        ));
    }

    let resume_bytes = app
        .resume_path
        .as_deref()
        .and_then(|p| fs::read(p).ok())
        .unwrap_or_default();
    let cl_text = app.cover_letter_text.as_deref().unwrap_or("");
    let snap = create_approval_snapshot(&ApprovalPayload {
        application_id,
        employer: &app.company,
        job_title: &app.job_title,
        job_url: &app.apply_url,
        resume_bytes: &resume_bytes,
        cover_letter_text: cl_text,
        proposed_answers,
        policy_version: POLICY_VERSION,
    });
    store.save_approval_snapshot(&snap, proposed_answers)?;
    let meta = json!({ "snapshot_sha256": snap.snapshot_sha256 });
    store.transition_application(
        application_id,
        ApplicationState::HumanSubmissionApproval,
        actor,
        Some("Explicit SHA-256 human approval recorded"),
        None,
        Some(&meta),
    )?;
    Ok(Some(snap))
}

fn redact_form_log(plan: &FormPlan) -> String {
    let entries: Vec<Value> = plan
        .drafts
        .iter()
        .map(|d| {
            json!({
                "field_name": d.field_name,
                "label": d.label,
                "taxonomy_category": d.taxonomy_category,
                "confidence": d.confidence,
                "answer_source": d.answer_source,
                "requires_user_confirmation": d.requires_user_confirmation,
                "proposed_preview": if d.requires_user_confirmation {
                    "[REDACTED_SENSITIVE]".to_owned()
                } else {
                    d.proposed_value.as_ref().map(|v| v.to_string()).unwrap_or_default().chars().take(80).collect()
                }
            })
        })
        .collect();
    serde_json::to_string(&entries).unwrap_or_else(|_| "[]".to_owned())
}

pub fn run_guided_application_session(
    store: &SqliteStore,
    data_dir: Option<&Path>,
    opts: &GuidedApplyOptions,
) -> GuidedSessionOutput {
    let eff_data = applyforge_profile::resolve_data_dir(data_dir);
    let (prof_p, facts_d, mem_p) = resolve_user_paths(data_dir);
    let profile = load_profile(&prof_p).ok().flatten();
    let fb = load_fact_bank(&facts_d).unwrap_or_default();
    let mem = load_answer_memory(&mem_p).unwrap_or_default();

    let mut app_id: Option<i64> = None;
    let mut portal = "web_ats".to_owned();
    let mut title = opts.job_title.clone();
    let mut company = opts.company.clone();
    let mut location = opts.location.clone();
    let mut desc = opts.jd_text.clone();
    let mut req_id = String::new();

    if desc.trim().is_empty() {
        match fetch_job_from_url(&opts.job_url) {
            Ok(raw) => {
                if title.is_empty() {
                    title = raw.title;
                }
                if company.is_empty() {
                    company = raw.company;
                }
                if location.is_empty() {
                    location = raw.location;
                }
                desc = raw.description;
                req_id = raw.external_id;
                portal = raw.platform;
            }
            Err(err) => {
                let fail = classify_workflow_failure("retrieval", &err.to_string());
                let _ = store.save_dogfooding_log(&DogfoodingLog {
                    id: None,
                    application_id: None,
                    job_url: opts.job_url.clone(),
                    requisition_id: None,
                    company: if company.is_empty() {
                        "Unknown".into()
                    } else {
                        company.clone()
                    },
                    job_title: if title.is_empty() {
                        "Target Role".into()
                    } else {
                        title.clone()
                    },
                    portal: portal.clone(),
                    stage: "retrieval".into(),
                    fit_decision: None,
                    fit_score: None,
                    research_sources_json: "[]".into(),
                    resume_md_path: None,
                    resume_pdf_path: None,
                    resume_sha256: None,
                    cover_letter_path: None,
                    cover_letter_sha256: None,
                    verification_passed: None,
                    verification_summary: None,
                    form_fields_json: "[]".into(),
                    approval_snapshot_sha256: None,
                    workflow_state: "NEW".into(),
                    submission_receipt: None,
                    failure_stage: Some(fail.failure_stage.clone()),
                    failure_root_cause: Some(fail.failure_root_cause.clone()),
                    retry_safe: fail.retry_safe,
                    user_intervention_required: fail.user_intervention_required,
                    invalidates_previous_approval: fail.invalidates_previous_approval,
                    recovery_action: Some(fail.recovery_action.clone()),
                });
                return GuidedSessionOutput {
                    application_id: None,
                    stage: "retrieval".into(),
                    portal,
                    job_url: opts.job_url.clone(),
                    company,
                    job_title: title,
                    analysis: None,
                    fit: None,
                    research: None,
                    resume_pdf_path: None,
                    resume_compiler: None,
                    cover_letter_pdf_path: None,
                    verification: None,
                    visual_qa: None,
                    browser_inspection: None,
                    form_plan: None,
                    form_review_token: None,
                    approval_snapshot: None,
                    prefill_result: None,
                    failure: Some(fail),
                    workflow_state: "NEW".into(),
                };
            }
        }
    }

    if title.is_empty() {
        title = "Target Role".into();
    }
    if company.is_empty() {
        company = "Target Company".into();
    }

    let analysis = match analyze_posting(
        store,
        &opts.job_url,
        &title,
        &company,
        &desc,
        &location,
        &portal,
        &req_id,
        true,
    ) {
        Ok(a) => {
            app_id = a.application_id;
            portal = a.portal.clone();
            a
        }
        Err(e) => {
            return failed_output(
                store,
                app_id,
                "analysis",
                &opts.job_url,
                &company,
                &title,
                &portal,
                &e.to_string(),
            );
        }
    };

    let Some(aid) = app_id else {
        return failed_output(
            store,
            None,
            "analysis",
            &opts.job_url,
            &company,
            &title,
            &portal,
            "Could not resolve application ID",
        );
    };

    let fit = match score_application(store, data_dir, aid, &desc, None) {
        Ok(f) => f,
        Err(e) => {
            return failed_output(
                store,
                Some(aid),
                "fit",
                &opts.job_url,
                &company,
                &title,
                &portal,
                &e.to_string(),
            );
        }
    };

    let domain = if opts.official_domain.is_empty() {
        infer_official_domain(&opts.job_url)
    } else {
        opts.official_domain.clone()
    };
    let research =
        research_employer_and_save(store, &company, &domain, &title, opts.fetch_live_research).ok();

    let (res_md, cl_txt, _grounded_bullets) = if opts.resume_markdown.trim().is_empty() {
        let (rmd, cl, b) = build_grounded_resume_and_cover_letter(
            profile.as_ref(),
            &fb,
            &company,
            &title,
            &desc,
            research.as_ref(),
        );
        let final_cl = if opts.cover_letter_text.trim().is_empty() {
            cl
        } else {
            opts.cover_letter_text.clone()
        };
        (rmd, final_cl, b)
    } else {
        (
            opts.resume_markdown.clone(),
            opts.cover_letter_text.clone(),
            vec![],
        )
    };

    let (paths, bullets) =
        match prepare_application_package(store, data_dir, aid, &res_md, &cl_txt, &opts.template) {
            Ok(p) => p,
            Err(e) => {
                return failed_output(
                    store,
                    Some(aid),
                    "prepare",
                    &opts.job_url,
                    &company,
                    &title,
                    &portal,
                    &e.to_string(),
                );
            }
        };

    let verification =
        match verify_and_record_application(store, data_dir, aid, &res_md, &cl_txt, &bullets) {
            Ok(v) => v,
            Err(e) => {
                return failed_output(
                    store,
                    Some(aid),
                    "verify",
                    &opts.job_url,
                    &company,
                    &title,
                    &portal,
                    &e.to_string(),
                );
            }
        };
    let visual_qa = Some(inspect_pdf_visual_layout(&paths.resume_pdf_path, 2));

    let mut failure = None;
    if !verification.passed {
        let _ = store.invalidate_approval_snapshots(aid);
        failure = Some(classify_workflow_failure("verify", &verification.summary));
    }

    let mut fields = opts.raw_fields.clone();
    let mut browser_inspection = None;
    if fields.is_empty() && (opts.inspect_browser || opts.prefill_only) {
        match inspect_form_controls(&opts.job_url, &eff_data, opts.site_terms_verified) {
            Ok(resp) => {
                if !resp.blocked && !resp.fields.is_empty() {
                    fields = resp.fields.clone();
                }
                browser_inspection = Some(resp);
            }
            Err(e) => {
                failure = Some(classify_workflow_failure("form", &e.to_string()));
            }
        }
    }
    if fields.is_empty() {
        fields = fetch_public_ats_questions(&opts.job_url);
    }

    let res_pdf_str = paths.resume_pdf_path.display().to_string();
    let cl_pdf_str = paths
        .cover_letter_pdf_path
        .as_ref()
        .map(|p| p.display().to_string())
        .unwrap_or_default();
    let form_plan = build_form_plan(
        &fields,
        &portal,
        &opts.job_url,
        profile.as_ref(),
        Some(&mem),
        &res_pdf_str,
        &cl_pdf_str,
    );

    // Collect non-sensitive approved answers only
    let mut approved_answers = Map::new();
    for d in &form_plan.drafts {
        if !d.requires_user_confirmation
            && d.validation_errors.is_empty()
            && let Some(val) = &d.proposed_value
        {
            approved_answers.insert(d.field_name.clone(), val.clone());
        }
    }
    if let Value::Object(extra) = &opts.approved_answers_override {
        for (k, v) in extra {
            approved_answers.insert(k.clone(), v.clone());
        }
    }
    let approved_val = Value::Object(approved_answers);

    let mut review_token: Option<FormReviewToken> = None;
    let mut prefill_result: Option<BrowserInspectResponse> = None;
    if opts.prefill_only && !fields.is_empty() {
        let token = create_form_review_token(
            aid,
            &opts.job_url,
            &fields,
            &approved_val,
            &paths.resume_sha256,
            &paths.cover_letter_sha256,
            POLICY_VERSION,
        );
        let _ = store.save_form_review_token(&token);
        match prefill_form_and_pause(&PrefillRequest {
            url: &opts.job_url,
            data_dir: &eff_data,
            site_terms_verified: opts.site_terms_verified,
            review_token: &token,
            approved_answers: &approved_val,
            live_fields: &fields,
            resume_sha256: &paths.resume_sha256,
            cover_letter_sha256: &paths.cover_letter_sha256,
            resume_path: Some(&res_pdf_str),
            cover_letter_path: if cl_pdf_str.is_empty() {
                None
            } else {
                Some(&cl_pdf_str)
            },
            keep_open_ms: opts.keep_open_ms,
            headless_override: None,
        }) {
            Ok(p) => prefill_result = Some(p),
            Err(e) => failure = Some(classify_workflow_failure("form", &e.to_string())),
        }
        review_token = Some(token);
    }

    let stage = "review";
    let can_approve = opts.approve && !opts.dry_run && verification.passed;
    let approval_snapshot =
        review_and_approve_application(store, aid, &approved_val, can_approve, "cli:apply")
            .ok()
            .flatten();

    let wf_state = store
        .get_workflow_state(aid)
        .ok()
        .flatten()
        .map(|s| s.as_str().to_owned())
        .unwrap_or_else(|| "NEW".to_owned());

    let research_sources = research
        .as_ref()
        .map(|r| {
            serde_json::to_string(
                &r.claims
                    .iter()
                    .map(|c| c.source.clone())
                    .collect::<Vec<_>>(),
            )
            .unwrap_or_else(|_| "[]".to_owned())
        })
        .unwrap_or_else(|| "[]".to_owned());

    let _ = store.save_dogfooding_log(&DogfoodingLog {
        id: None,
        application_id: Some(aid),
        job_url: opts.job_url.clone(),
        requisition_id: if req_id.is_empty() {
            None
        } else {
            Some(req_id)
        },
        company: company.clone(),
        job_title: title.clone(),
        portal: portal.clone(),
        stage: stage.to_owned(),
        fit_decision: Some(fit.decision.clone()),
        fit_score: Some(fit.total_score),
        research_sources_json: research_sources,
        resume_md_path: Some(paths.resume_md_path.display().to_string()),
        resume_pdf_path: Some(res_pdf_str.clone()),
        resume_sha256: Some(paths.resume_sha256.clone()),
        cover_letter_path: if cl_pdf_str.is_empty() {
            None
        } else {
            Some(cl_pdf_str.clone())
        },
        cover_letter_sha256: Some(paths.cover_letter_sha256.clone()),
        verification_passed: Some(verification.passed),
        verification_summary: Some(verification.summary.clone()),
        form_fields_json: redact_form_log(&form_plan),
        approval_snapshot_sha256: approval_snapshot
            .as_ref()
            .map(|s| s.snapshot_sha256.clone()),
        workflow_state: wf_state.clone(),
        submission_receipt: None,
        failure_stage: failure.as_ref().map(|f| f.failure_stage.clone()),
        failure_root_cause: failure.as_ref().map(|f| f.failure_root_cause.clone()),
        retry_safe: failure.as_ref().is_some_and(|f| f.retry_safe),
        user_intervention_required: failure
            .as_ref()
            .is_some_and(|f| f.user_intervention_required),
        invalidates_previous_approval: failure
            .as_ref()
            .is_some_and(|f| f.invalidates_previous_approval),
        recovery_action: failure.as_ref().map(|f| f.recovery_action.clone()),
    });

    GuidedSessionOutput {
        application_id: Some(aid),
        stage: stage.to_owned(),
        portal,
        job_url: opts.job_url.clone(),
        company,
        job_title: title,
        analysis: Some(analysis),
        fit: Some(fit),
        research,
        resume_pdf_path: Some(res_pdf_str),
        resume_compiler: Some(paths.resume_compiler),
        cover_letter_pdf_path: if cl_pdf_str.is_empty() {
            None
        } else {
            Some(cl_pdf_str)
        },
        verification: Some(verification),
        visual_qa,
        browser_inspection,
        form_plan: Some(form_plan),
        form_review_token: review_token,
        approval_snapshot,
        prefill_result,
        failure,
        workflow_state: wf_state,
    }
}

#[allow(clippy::too_many_arguments)]
fn failed_output(
    store: &SqliteStore,
    app_id: Option<i64>,
    stage: &str,
    url: &str,
    company: &str,
    title: &str,
    portal: &str,
    msg: &str,
) -> GuidedSessionOutput {
    let fail = classify_workflow_failure(stage, msg);
    if let Some(id) = app_id
        && fail.invalidates_previous_approval
    {
        let _ = store.invalidate_approval_snapshots(id);
    }
    let wf = app_id
        .and_then(|id| store.get_workflow_state(id).ok().flatten())
        .map(|s| s.as_str().to_owned())
        .unwrap_or_else(|| "NEW".to_owned());
    let _ = store.save_dogfooding_log(&DogfoodingLog {
        id: None,
        application_id: app_id,
        job_url: url.to_owned(),
        requisition_id: None,
        company: company.to_owned(),
        job_title: title.to_owned(),
        portal: portal.to_owned(),
        stage: stage.to_owned(),
        fit_decision: None,
        fit_score: None,
        research_sources_json: "[]".into(),
        resume_md_path: None,
        resume_pdf_path: None,
        resume_sha256: None,
        cover_letter_path: None,
        cover_letter_sha256: None,
        verification_passed: None,
        verification_summary: None,
        form_fields_json: "[]".into(),
        approval_snapshot_sha256: None,
        workflow_state: wf.clone(),
        submission_receipt: None,
        failure_stage: Some(fail.failure_stage.clone()),
        failure_root_cause: Some(fail.failure_root_cause.clone()),
        retry_safe: fail.retry_safe,
        user_intervention_required: fail.user_intervention_required,
        invalidates_previous_approval: fail.invalidates_previous_approval,
        recovery_action: Some(fail.recovery_action.clone()),
    });
    GuidedSessionOutput {
        application_id: app_id,
        stage: stage.to_owned(),
        portal: portal.to_owned(),
        job_url: url.to_owned(),
        company: company.to_owned(),
        job_title: title.to_owned(),
        analysis: None,
        fit: None,
        research: None,
        resume_pdf_path: None,
        resume_compiler: None,
        cover_letter_pdf_path: None,
        verification: None,
        visual_qa: None,
        browser_inspection: None,
        form_plan: None,
        form_review_token: None,
        approval_snapshot: None,
        prefill_result: None,
        failure: Some(fail),
        workflow_state: wf,
    }
}

pub fn get_profile_summary_safe(data_dir: Option<&Path>) -> Result<ProfileSummary, WorkflowError> {
    summarize_profile(data_dir).map_err(WorkflowError::from)
}

#[derive(Debug, Clone, Serialize)]
pub struct ApplicationReviewBundle {
    pub application: ApplicationRecord,
    pub workflow_state: String,
    pub events: Vec<Value>,
    pub verification: Option<Value>,
    pub company_research: Option<Value>,
    pub approval_snapshot: Option<ApprovalSnapshot>,
    pub dogfooding_logs: Vec<DogfoodingLog>,
}

pub fn get_application_review_bundle(
    store: &SqliteStore,
    application_id: i64,
) -> Result<ApplicationReviewBundle, WorkflowError> {
    let app = store
        .get_application(application_id)?
        .ok_or(applyforge_store::StoreError::NotFound(application_id))?;
    Ok(ApplicationReviewBundle {
        workflow_state: app.workflow_state.clone(),
        events: store.list_application_events(application_id)?,
        verification: store.get_latest_verification_report(application_id)?,
        company_research: store.get_latest_company_research(&app.company)?,
        approval_snapshot: store.get_latest_approval_snapshot(application_id)?,
        dogfooding_logs: store.list_dogfooding_logs(Some(application_id), 10)?,
        application: app,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn guided_session_stops_safely_at_application_ready_without_submitting() {
        let dir = tempdir().expect("tmp");
        let data = dir.path().join("data");
        let prof = data.join("profile");
        let facts = prof.join("facts");
        fs::create_dir_all(&facts).expect("mkdir");
        fs::write(
            prof.join("profile.yaml"),
            "personal:\n  full_name: Avery Synth\n  email: avery@example.com\n  phone: '+1-555-0100'\n  location: Remote\n  linkedin_url: https://linkedin.com/in/avery\neducation:\n  degree: B.Tech CSE\n  institution: Example\n  graduation_year: '2028'\npreferences:\n  locations: [Remote]\n  minimum_fit_score: 50\n",
        ).expect("p");
        fs::write(
            facts.join("proj.yaml"),
            "facts:\n  - id: PROJ_1\n    category: project\n    title: Queue\n    dates: 2026\n    technologies: [Rust, SQLite]\n    claims:\n      - id: C_1\n        text: Built a Rust SQLite scheduler.\n        verified: true\n",
        ).expect("f");
        fs::write(prof.join("answer-memory.yaml"), "answers: []\n").expect("a");

        let store = SqliteStore::open(data.join("autoapply.db")).expect("db");
        let out = run_guided_application_session(
            &store,
            Some(&data),
            &GuidedApplyOptions {
                job_url: "https://boards.greenhouse.io/example/jobs/1".into(),
                jd_text: "Backend Intern Rust SQLite Remote".into(),
                company: "ExampleCo".into(),
                job_title: "Backend Intern".into(),
                location: "Remote".into(),
                approve: true,
                dry_run: true, // dry_run must withhold submission approval
                ..Default::default()
            },
        );
        assert_eq!(out.workflow_state, "APPLICATION_READY");
        assert!(out.verification.as_ref().is_some_and(|v| v.passed));
        assert!(out.approval_snapshot.is_none());
        assert_eq!(store.list_dogfooding_logs(None, 10).expect("logs").len(), 1);
    }
}
