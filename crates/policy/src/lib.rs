#![forbid(unsafe_code)]

use applyforge_domain::{
    ApplicationState, ApprovalSnapshot, CanonicalFormField, FormReviewToken, PolicyDecision,
    PortalAction,
};
use chrono::Utc;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use thiserror::Error;
use url::Url;

pub const POLICY_VERSION: &str = "1.0.0";

#[derive(Debug, Error)]
pub enum PolicyError {
    #[error("illegal state transition from {from:?} to {to:?}")]
    IllegalTransition {
        from: ApplicationState,
        to: ApplicationState,
    },
    #[error("approval mismatch: {0}")]
    ApprovalMismatch(String),
}

/// Typestate wrapper proving human + policy approval before external actions.
#[derive(Debug, Clone)]
pub struct Approved<T> {
    inner: T,
    snapshot: ApprovalSnapshot,
}

impl<T> Approved<T> {
    pub fn into_inner(self) -> (T, ApprovalSnapshot) {
        (self.inner, self.snapshot)
    }

    #[must_use]
    pub fn snapshot(&self) -> &ApprovalSnapshot {
        &self.snapshot
    }
}

#[must_use]
pub fn sha256_bytes(data: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hex::encode(hasher.finalize())
}

#[must_use]
pub fn sha256_text(text: &str) -> String {
    sha256_bytes(text.as_bytes())
}

#[must_use]
pub fn canonical_json_hash(val: &Value) -> String {
    let normalized = sort_json(val);
    let serialized = serde_json::to_string(&normalized).unwrap_or_else(|_| "{}".to_owned());
    sha256_text(&serialized)
}

fn sort_json(val: &Value) -> Value {
    match val {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let mut sorted = Map::new();
            for k in keys {
                if let Some(v) = map.get(k) {
                    sorted.insert(k.clone(), sort_json(v));
                }
            }
            Value::Object(sorted)
        }
        Value::Array(arr) => Value::Array(arr.iter().map(sort_json).collect()),
        other => other.clone(),
    }
}

fn host_matches_domain(host: &str, domain: &str) -> bool {
    host == domain || host.ends_with(&format!(".{domain}"))
}

fn host_is_indeed(host: &str) -> bool {
    host.starts_with("indeed.") || host.contains(".indeed.")
}

#[must_use]
pub fn resolve_portal_name(url_str: &str, platform: Option<&str>) -> String {
    let plat_l = platform.unwrap_or("").trim().to_ascii_lowercase();
    let host = Url::parse(url_str)
        .ok()
        .and_then(|u| u.host_str().map(|h| h.to_ascii_lowercase()))
        .unwrap_or_default();

    if host_matches_domain(&host, "linkedin.com") || plat_l == "linkedin" {
        return "linkedin".to_owned();
    }
    if host_matches_domain(&host, "naukri.com") || plat_l == "naukri" {
        return "naukri".to_owned();
    }
    if host_is_indeed(&host) || plat_l == "indeed" {
        return "indeed".to_owned();
    }
    if host_matches_domain(&host, "internshala.com") || plat_l == "internshala" {
        return "internshala".to_owned();
    }
    if host_matches_domain(&host, "greenhouse.io")
        || url_str.contains("gh_jid=")
        || plat_l == "greenhouse"
    {
        return "greenhouse".to_owned();
    }
    if host_matches_domain(&host, "lever.co") || plat_l == "lever" {
        return "lever".to_owned();
    }
    if host_matches_domain(&host, "ashbyhq.com") || plat_l == "ashby" {
        return "ashby".to_owned();
    }
    if host_matches_domain(&host, "myworkdayjobs.com")
        || host_matches_domain(&host, "workday.com")
        || host_matches_domain(&host, "myworkdaysite.com")
        || plat_l == "workday"
    {
        return "workday".to_owned();
    }
    if host_matches_domain(&host, "workable.com") || plat_l == "workable" {
        return "workable".to_owned();
    }
    if host_matches_domain(&host, "tally.so")
        || host_matches_domain(&host, "forms.cloud.microsoft")
        || host_matches_domain(&host, "recruit41.com")
        || plat_l == "web_ats"
    {
        return "web_ats".to_owned();
    }
    "unknown".to_owned()
}

#[derive(Debug, Clone, Copy, Default)]
pub struct PolicySignals {
    pub captcha_detected: bool,
    pub mfa_or_oauth_required: bool,
    pub waf_or_http403: bool,
    pub site_terms_verified: bool,
}

#[must_use]
pub fn evaluate_portal_policy(
    url_str: &str,
    platform: Option<&str>,
    signals: PolicySignals,
) -> PolicyDecision {
    let portal = resolve_portal_name(url_str, platform);

    if signals.waf_or_http403 {
        return PolicyDecision {
            portal,
            action: PortalAction::Stop,
            can_auto_fill: false,
            can_submit_with_approval: false,
            requires_human_handoff: true,
            reason: "WAF, security challenge, or HTTP 403 encountered — stopping without bypass"
                .to_owned(),
            policy_version: POLICY_VERSION.to_owned(),
        };
    }

    if signals.captcha_detected {
        return PolicyDecision {
            portal,
            action: PortalAction::HumanHandoff,
            can_auto_fill: false,
            can_submit_with_approval: false,
            requires_human_handoff: true,
            reason: "CAPTCHA detected — human handoff required (never automated)".to_owned(),
            policy_version: POLICY_VERSION.to_owned(),
        };
    }

    if signals.mfa_or_oauth_required {
        return PolicyDecision {
            portal,
            action: PortalAction::HumanHandoff,
            can_auto_fill: false,
            can_submit_with_approval: false,
            requires_human_handoff: true,
            reason: "MFA or Google authentication required — user must sign in manually".to_owned(),
            policy_version: POLICY_VERSION.to_owned(),
        };
    }

    if matches!(portal.as_str(), "linkedin" | "naukri" | "internshala") {
        let cap = if let Some(first) = portal.get(..1) {
            format!("{}{}", first.to_ascii_uppercase(), &portal[1..])
        } else {
            portal.clone()
        };
        return PolicyDecision {
            portal,
            action: PortalAction::PrepareOnly,
            can_auto_fill: false,
            can_submit_with_approval: false,
            requires_human_handoff: true,
            reason: format!(
                "{cap} is prepare-only — generate documents locally; user applies manually"
            ),
            policy_version: POLICY_VERSION.to_owned(),
        };
    }

    if portal == "indeed" {
        return PolicyDecision {
            portal,
            action: PortalAction::NoAutomatedApply,
            can_auto_fill: false,
            can_submit_with_approval: false,
            requires_human_handoff: true,
            reason: "Indeed prohibits third-party automated Apply".to_owned(),
            policy_version: POLICY_VERSION.to_owned(),
        };
    }

    if matches!(
        portal.as_str(),
        "web_ats" | "greenhouse" | "lever" | "ashby" | "workday" | "workable"
    ) {
        if !signals.site_terms_verified {
            return PolicyDecision {
                portal: portal.clone(),
                action: PortalAction::ManualHandoff,
                can_auto_fill: false,
                can_submit_with_approval: false,
                requires_human_handoff: true,
                reason: format!(
                    "{portal} requires policy/terms verification before assisted interaction"
                ),
                policy_version: POLICY_VERSION.to_owned(),
            };
        }
        return PolicyDecision {
            portal: portal.clone(),
            action: PortalAction::AssistedFillAllowed,
            can_auto_fill: true,
            can_submit_with_approval: true,
            requires_human_handoff: false,
            reason: format!(
                "Policy verified for {portal}; explicit approval snapshot still required to submit"
            ),
            policy_version: POLICY_VERSION.to_owned(),
        };
    }

    PolicyDecision {
        portal,
        action: PortalAction::ManualHandoff,
        can_auto_fill: false,
        can_submit_with_approval: false,
        requires_human_handoff: true,
        reason: "Unknown portal — defaulting to manual handoff".to_owned(),
        policy_version: POLICY_VERSION.to_owned(),
    }
}

#[must_use]
pub fn is_legal_transition(from: ApplicationState, to: ApplicationState) -> bool {
    matches!(
        (from, to),
        (
            ApplicationState::New,
            ApplicationState::Analyzed | ApplicationState::Failed
        ) | (
            ApplicationState::Analyzed,
            ApplicationState::FitApproved | ApplicationState::Failed
        ) | (
            ApplicationState::FitApproved,
            ApplicationState::DocumentsGenerated | ApplicationState::Failed
        ) | (
            ApplicationState::DocumentsGenerated,
            ApplicationState::DocumentsVerified | ApplicationState::Failed
        ) | (
            ApplicationState::DocumentsVerified,
            ApplicationState::HumanReview | ApplicationState::Failed
        ) | (
            ApplicationState::HumanReview,
            ApplicationState::ApplicationReady | ApplicationState::Failed
        ) | (
            ApplicationState::ApplicationReady,
            ApplicationState::HumanSubmissionApproval
                | ApplicationState::HumanReview
                | ApplicationState::Failed
        ) | (
            ApplicationState::HumanSubmissionApproval,
            ApplicationState::SubmissionAttempted | ApplicationState::Failed
        ) | (
            ApplicationState::SubmissionAttempted,
            ApplicationState::Confirmed | ApplicationState::Unknown | ApplicationState::Failed
        )
    )
}

pub fn validate_transition(
    from: ApplicationState,
    to: ApplicationState,
) -> Result<(), PolicyError> {
    if is_legal_transition(from, to) {
        Ok(())
    } else {
        Err(PolicyError::IllegalTransition { from, to })
    }
}

/// Input payload verified against an `ApprovalSnapshot`.
#[derive(Debug, Clone, Copy)]
pub struct ApprovalPayload<'a> {
    pub application_id: i64,
    pub employer: &'a str,
    pub job_title: &'a str,
    pub job_url: &'a str,
    pub resume_bytes: &'a [u8],
    pub cover_letter_text: &'a str,
    pub proposed_answers: &'a Value,
    pub policy_version: &'a str,
}

#[must_use]
pub fn create_approval_snapshot(input: &ApprovalPayload<'_>) -> ApprovalSnapshot {
    let resume_sha256 = sha256_bytes(input.resume_bytes);
    let cover_letter_sha256 = sha256_text(input.cover_letter_text);
    let proposed_answers_sha256 = canonical_json_hash(input.proposed_answers);
    let payload = serde_json::json!({
        "application_id": input.application_id,
        "employer": input.employer,
        "job_title": input.job_title,
        "job_url": input.job_url,
        "resume_sha256": resume_sha256,
        "cover_letter_sha256": cover_letter_sha256,
        "proposed_answers_sha256": proposed_answers_sha256,
        "policy_version": input.policy_version,
    });
    let snapshot_sha256 = canonical_json_hash(&payload);
    ApprovalSnapshot {
        application_id: input.application_id,
        employer: input.employer.to_owned(),
        job_title: input.job_title.to_owned(),
        job_url: input.job_url.to_owned(),
        resume_sha256,
        cover_letter_sha256,
        proposed_answers_sha256,
        policy_version: input.policy_version.to_owned(),
        snapshot_sha256,
        approval_status: "approved".to_owned(),
        approved_at: Utc::now().to_rfc3339(),
    }
}

pub fn verify_approval_snapshot(
    snapshot: &ApprovalSnapshot,
    input: &ApprovalPayload<'_>,
) -> Result<(), PolicyError> {
    if snapshot.approval_status != "approved" {
        return Err(PolicyError::ApprovalMismatch(format!(
            "approval status is '{}', expected 'approved'",
            snapshot.approval_status
        )));
    }
    if snapshot.application_id != input.application_id {
        return Err(PolicyError::ApprovalMismatch(
            "application_id changed".to_owned(),
        ));
    }
    if snapshot.employer != input.employer
        || snapshot.job_title != input.job_title
        || snapshot.job_url != input.job_url
    {
        return Err(PolicyError::ApprovalMismatch(
            "job identity or URL changed".to_owned(),
        ));
    }
    if snapshot.policy_version != input.policy_version {
        return Err(PolicyError::ApprovalMismatch(
            "policy version changed".to_owned(),
        ));
    }
    if snapshot.resume_sha256 != sha256_bytes(input.resume_bytes) {
        return Err(PolicyError::ApprovalMismatch(
            "resume PDF hash mismatch".to_owned(),
        ));
    }
    if snapshot.cover_letter_sha256 != sha256_text(input.cover_letter_text) {
        return Err(PolicyError::ApprovalMismatch(
            "cover letter text hash mismatch".to_owned(),
        ));
    }
    if snapshot.proposed_answers_sha256 != canonical_json_hash(input.proposed_answers) {
        return Err(PolicyError::ApprovalMismatch(
            "proposed answers hash mismatch".to_owned(),
        ));
    }
    Ok(())
}

pub fn mint_approved<T>(
    inner: T,
    snapshot: ApprovalSnapshot,
    policy_decision: &PolicyDecision,
    input: &ApprovalPayload<'_>,
) -> Result<Approved<T>, PolicyError> {
    if policy_decision.action != PortalAction::AssistedFillAllowed {
        return Err(PolicyError::ApprovalMismatch(
            policy_decision.reason.clone(),
        ));
    }
    verify_approval_snapshot(&snapshot, input)?;
    Ok(Approved { inner, snapshot })
}

fn canonical_field_key(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.starts_with("input_files_input_") {
        return "input_files_resume_upload".to_owned();
    }
    trimmed.to_owned()
}

#[must_use]
pub fn compute_dom_fingerprint(fields: &[CanonicalFormField]) -> String {
    let mut normalized: Vec<Value> = fields
        .iter()
        .map(|f| {
            serde_json::json!({
                "name": canonical_field_key(&f.name),
                "label": canonical_field_key(&f.label),
                "type": f.field_type.trim().to_ascii_lowercase(),
                "required": f.required,
            })
        })
        .collect();
    normalized.sort_by_key(|a| a.to_string());
    canonical_json_hash(&Value::Array(normalized))
}

#[must_use]
pub fn create_form_review_token(
    application_id: i64,
    portal_url: &str,
    fields: &[CanonicalFormField],
    approved_answers: &Value,
    resume_sha256: &str,
    cover_letter_sha256: &str,
    policy_version: &str,
) -> FormReviewToken {
    let dom_fingerprint_sha256 = compute_dom_fingerprint(fields);
    let approved_answers_sha256 = canonical_json_hash(approved_answers);
    let token_payload = serde_json::json!({
        "application_id": application_id,
        "portal_url": portal_url,
        "dom_fingerprint_sha256": dom_fingerprint_sha256,
        "approved_answers_sha256": approved_answers_sha256,
        "resume_sha256": resume_sha256,
        "cover_letter_sha256": cover_letter_sha256,
        "policy_version": policy_version,
    });
    let token_sha256 = canonical_json_hash(&token_payload);
    FormReviewToken {
        application_id,
        portal_url: portal_url.to_owned(),
        dom_fingerprint_sha256,
        approved_answers_sha256,
        resume_sha256: resume_sha256.to_owned(),
        cover_letter_sha256: cover_letter_sha256.to_owned(),
        policy_version: policy_version.to_owned(),
        token_sha256,
        created_at: Utc::now().to_rfc3339(),
    }
}

pub fn verify_form_review_token(
    token: &FormReviewToken,
    live_fields: &[CanonicalFormField],
    answers: &Value,
    resume_sha256: &str,
    cover_letter_sha256: &str,
    policy_version: &str,
) -> Result<(), PolicyError> {
    if token.policy_version != policy_version {
        return Err(PolicyError::ApprovalMismatch(
            "policy_version mismatch on form review token".to_owned(),
        ));
    }
    if token.resume_sha256 != resume_sha256 || token.cover_letter_sha256 != cover_letter_sha256 {
        return Err(PolicyError::ApprovalMismatch(
            "document hash mismatch against form review token".to_owned(),
        ));
    }
    if token.approved_answers_sha256 != canonical_json_hash(answers) {
        return Err(PolicyError::ApprovalMismatch(
            "approved answers modified after review".to_owned(),
        ));
    }
    if token.dom_fingerprint_sha256 != compute_dom_fingerprint(live_fields) {
        return Err(PolicyError::ApprovalMismatch(
            "live DOM fields drifted from reviewed form".to_owned(),
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn enforces_portal_restrictions() {
        assert_eq!(
            evaluate_portal_policy(
                "https://linkedin.com/jobs/view/1",
                None,
                PolicySignals::default()
            )
            .action,
            PortalAction::PrepareOnly
        );
        assert_eq!(
            evaluate_portal_policy("https://naukri.com/job/1", None, PolicySignals::default())
                .action,
            PortalAction::PrepareOnly
        );
        assert_eq!(
            evaluate_portal_policy(
                "https://indeed.com/viewjob?jk=1",
                None,
                PolicySignals::default()
            )
            .action,
            PortalAction::NoAutomatedApply
        );
        assert_eq!(
            evaluate_portal_policy(
                "https://unknown.example/1",
                None,
                PolicySignals {
                    site_terms_verified: true,
                    ..Default::default()
                }
            )
            .action,
            PortalAction::ManualHandoff
        );
        assert_eq!(
            evaluate_portal_policy(
                "https://boards.greenhouse.io/co/jobs/1",
                None,
                PolicySignals {
                    waf_or_http403: true,
                    site_terms_verified: true,
                    ..Default::default()
                }
            )
            .action,
            PortalAction::Stop
        );
        assert_eq!(
            resolve_portal_name("https://greenhouse.io.evil.example/jobs/1", None),
            "unknown"
        );
        assert_eq!(
            resolve_portal_name("https://in.indeed.com/viewjob?jk=abc", None),
            "indeed"
        );
        assert_eq!(
            resolve_portal_name("https://proofpoint.wd5.myworkdayjobs.com/en-US/job/1", None),
            "workday"
        );
    }

    #[test]
    fn approval_snapshot_invalidates_on_tampered_pdf_or_answers() {
        let answers = serde_json::json!({"q1": "yes"});
        let base = ApprovalPayload {
            application_id: 1,
            employer: "Acme",
            job_title: "SWE",
            job_url: "https://boards.greenhouse.io/acme/jobs/1",
            resume_bytes: b"PDF_V1",
            cover_letter_text: "CL1",
            proposed_answers: &answers,
            policy_version: POLICY_VERSION,
        };
        let snap = create_approval_snapshot(&base);
        assert!(verify_approval_snapshot(&snap, &base).is_ok());

        let mut bad_pdf = base;
        bad_pdf.resume_bytes = b"PDF_V2";
        assert!(verify_approval_snapshot(&snap, &bad_pdf).is_err());

        let tampered = serde_json::json!({"q1": "no"});
        let mut bad_ans = base;
        bad_ans.proposed_answers = &tampered;
        assert!(verify_approval_snapshot(&snap, &bad_ans).is_err());
    }
}
