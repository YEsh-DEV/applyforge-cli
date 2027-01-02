#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct RawJob {
    pub title: String,
    pub company: String,
    #[serde(default)]
    pub location: String,
    #[serde(default)]
    pub salary: Option<String>,
    #[serde(default)]
    pub description: String,
    pub apply_url: String,
    pub platform: String,
    pub external_id: String,
    #[serde(default)]
    pub posted_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct JobIdentity {
    pub company_name: String,
    pub job_title_normalized: String,
    #[serde(default)]
    pub location_normalized: String,
    #[serde(default)]
    pub employment_type: String,
    #[serde(default)]
    pub requisition_id: String,
    #[serde(default)]
    pub canonical_url: String,
    #[serde(default)]
    pub description: String,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ApplicationState {
    New,
    Analyzed,
    FitApproved,
    DocumentsGenerated,
    DocumentsVerified,
    HumanReview,
    ApplicationReady,
    HumanSubmissionApproval,
    SubmissionAttempted,
    Confirmed,
    Unknown,
    Failed,
}

impl ApplicationState {
    #[must_use]
    pub fn as_str(self) -> &'static str {
        match self {
            Self::New => "NEW",
            Self::Analyzed => "ANALYZED",
            Self::FitApproved => "FIT_APPROVED",
            Self::DocumentsGenerated => "DOCUMENTS_GENERATED",
            Self::DocumentsVerified => "DOCUMENTS_VERIFIED",
            Self::HumanReview => "HUMAN_REVIEW",
            Self::ApplicationReady => "APPLICATION_READY",
            Self::HumanSubmissionApproval => "HUMAN_SUBMISSION_APPROVAL",
            Self::SubmissionAttempted => "SUBMISSION_ATTEMPTED",
            Self::Confirmed => "CONFIRMED",
            Self::Unknown => "UNKNOWN",
            Self::Failed => "FAILED",
        }
    }

    pub fn parse(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_uppercase().as_str() {
            "NEW" => Some(Self::New),
            "ANALYZED" => Some(Self::Analyzed),
            "FIT_APPROVED" => Some(Self::FitApproved),
            "DOCUMENTS_GENERATED" => Some(Self::DocumentsGenerated),
            "DOCUMENTS_VERIFIED" => Some(Self::DocumentsVerified),
            "HUMAN_REVIEW" => Some(Self::HumanReview),
            "APPLICATION_READY" => Some(Self::ApplicationReady),
            "HUMAN_SUBMISSION_APPROVAL" => Some(Self::HumanSubmissionApproval),
            "SUBMISSION_ATTEMPTED" => Some(Self::SubmissionAttempted),
            "CONFIRMED" => Some(Self::Confirmed),
            "UNKNOWN" => Some(Self::Unknown),
            "FAILED" => Some(Self::Failed),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PortalAction {
    PrepareOnly,
    NoAutomatedApply,
    ManualHandoff,
    AssistedFillAllowed,
    HumanHandoff,
    Stop,
}

impl PortalAction {
    #[must_use]
    pub fn as_str(self) -> &'static str {
        match self {
            Self::PrepareOnly => "prepare_only",
            Self::NoAutomatedApply => "no_automated_apply",
            Self::ManualHandoff => "manual_handoff",
            Self::AssistedFillAllowed => "assisted_fill_allowed",
            Self::HumanHandoff => "human_handoff",
            Self::Stop => "stop",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct PolicyDecision {
    pub portal: String,
    pub action: PortalAction,
    pub can_auto_fill: bool,
    pub can_submit_with_approval: bool,
    pub requires_human_handoff: bool,
    pub reason: String,
    pub policy_version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ApprovalSnapshot {
    pub application_id: i64,
    pub employer: String,
    pub job_title: String,
    pub job_url: String,
    pub resume_sha256: String,
    pub cover_letter_sha256: String,
    pub proposed_answers_sha256: String,
    pub policy_version: String,
    pub snapshot_sha256: String,
    pub approval_status: String,
    pub approved_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FormReviewToken {
    pub application_id: i64,
    pub portal_url: String,
    pub dom_fingerprint_sha256: String,
    pub approved_answers_sha256: String,
    pub resume_sha256: String,
    pub cover_letter_sha256: String,
    pub policy_version: String,
    pub token_sha256: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct PersonalInfo {
    pub full_name: String,
    pub email: String,
    #[serde(default)]
    pub phone: String,
    #[serde(default)]
    pub location: String,
    #[serde(default)]
    pub linkedin_url: String,
    #[serde(default)]
    pub portfolio_url: String,
    #[serde(default)]
    pub github_url: String,
    #[serde(default)]
    pub leetcode_url: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct EducationSummary {
    #[serde(default)]
    pub degree: String,
    #[serde(default)]
    pub specialization: String,
    #[serde(default)]
    pub institution: String,
    #[serde(default)]
    pub graduation_year: String,
    #[serde(default)]
    pub gpa: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CandidatePreferences {
    #[serde(default)]
    pub work_types: Vec<String>,
    #[serde(default)]
    pub locations: Vec<String>,
    #[serde(default = "default_min_fit")]
    pub minimum_fit_score: i32,
}

fn default_min_fit() -> i32 {
    70
}

impl Default for CandidatePreferences {
    fn default() -> Self {
        Self {
            work_types: Vec::new(),
            locations: Vec::new(),
            minimum_fit_score: default_min_fit(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ProfileDocument {
    pub personal: PersonalInfo,
    #[serde(default)]
    pub education: EducationSummary,
    #[serde(default)]
    pub preferences: CandidatePreferences,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FactEvidence {
    #[serde(rename = "type")]
    pub evidence_type: String,
    pub reference: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FactClaim {
    pub id: String,
    pub text: String,
    #[serde(default)]
    pub evidence: Vec<FactEvidence>,
    #[serde(default)]
    pub verified: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FactItem {
    pub id: String,
    pub category: String,
    pub title: String,
    #[serde(default)]
    pub company: String,
    #[serde(default)]
    pub institution: String,
    #[serde(default)]
    pub location: String,
    #[serde(default)]
    pub dates: String,
    #[serde(default)]
    pub technologies: Vec<String>,
    #[serde(default)]
    pub claims: Vec<FactClaim>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct FactBankDocument {
    #[serde(default)]
    pub facts: Vec<FactItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AnswerEntry {
    pub question_id: String,
    pub question: String,
    #[serde(default = "default_semantic")]
    pub semantic_type: String,
    #[serde(default)]
    pub answer: Option<serde_json::Value>,
    #[serde(default = "default_answer_status")]
    pub status: String,
    #[serde(default = "default_true")]
    pub requires_user_confirmation: bool,
}

fn default_semantic() -> String {
    "general".to_owned()
}
fn default_answer_status() -> String {
    "requires_confirmation".to_owned()
}
fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct AnswerMemoryDocument {
    #[serde(default)]
    pub answers: Vec<AnswerEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FitGateResult {
    pub eligible: bool,
    pub decision: String,
    pub total_score: i32,
    pub component_scores: BTreeMap<String, f64>,
    #[serde(default)]
    pub matched_requirements: Vec<String>,
    #[serde(default)]
    pub missing_requirements: Vec<String>,
    #[serde(default)]
    pub unknown_requirements: Vec<String>,
    #[serde(default)]
    pub hard_blockers: Vec<String>,
    #[serde(default)]
    pub explanation: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct DedupMatch {
    pub is_duplicate: bool,
    pub stage: String,
    pub similarity_score: f64,
    pub matched_application_id: Option<i64>,
    pub reason: String,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ScamLevel {
    Safe,
    Suspicious,
    HighRiskScam,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ScamClassification {
    pub classification: ScamLevel,
    pub risk_score: i32,
    #[serde(default)]
    pub signals: Vec<String>,
    #[serde(default)]
    pub auto_reject: bool,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum SourceTier {
    Official,
    Independent,
    EmployeeOpinion,
    Unverified,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ResearchClaim {
    pub claim: String,
    pub source: String,
    pub source_tier: SourceTier,
    pub verified: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CompanyResearchReport {
    pub company: String,
    pub official_domain: String,
    pub claims: Vec<ResearchClaim>,
    pub scam_signals: Vec<String>,
    pub injection_detected: bool,
    pub referral_drafts: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct TailoredBullet {
    pub text: String,
    pub claim_refs: Vec<String>,
    pub fact_ids: Vec<String>,
    pub technologies_used: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DocumentBuildMetadata {
    pub fact_ids_used: Vec<String>,
    pub claim_refs_used: Vec<String>,
    pub template_name: String,
    pub resume_sha256: String,
    pub cover_letter_sha256: String,
    pub provider: String,
    pub model: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct TailoredDocumentBundle {
    pub resume_markdown: String,
    #[serde(default)]
    pub cover_letter_text: String,
    #[serde(default)]
    pub bullets: Vec<TailoredBullet>,
    pub metadata: DocumentBuildMetadata,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct VerificationIssue {
    pub severity: String,
    pub category: String,
    pub message: String,
    #[serde(default)]
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct VerificationReport {
    pub passed: bool,
    pub deterministic_passed: bool,
    pub issues: Vec<VerificationIssue>,
    pub page_count: usize,
    pub pdf_readable: bool,
    pub summary: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct VisualQAReport {
    pub readable: bool,
    pub page_count: usize,
    pub rendered_png_paths: Vec<String>,
    pub blank_pages: Vec<usize>,
    pub clipped_pages: Vec<usize>,
    pub warnings: Vec<String>,
    pub errors: Vec<String>,
    pub passed: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CanonicalFormField {
    pub name: String,
    pub label: String,
    #[serde(rename = "type")]
    pub field_type: String,
    #[serde(default)]
    pub required: bool,
    #[serde(default)]
    pub options: Vec<String>,
    #[serde(default)]
    pub max_length: Option<usize>,
    #[serde(default)]
    pub taxonomy_category: String,
    #[serde(default)]
    pub sensitive: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FormAnswerDraft {
    pub field_name: String,
    pub label: String,
    pub taxonomy_category: String,
    pub proposed_value: Option<serde_json::Value>,
    pub answer_source: String,
    pub confidence: f64,
    pub requires_user_confirmation: bool,
    pub validation_errors: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FormPlan {
    pub portal: String,
    pub job_url: String,
    pub drafts: Vec<FormAnswerDraft>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DogfoodingLog {
    pub id: Option<i64>,
    pub application_id: Option<i64>,
    pub job_url: String,
    pub requisition_id: Option<String>,
    pub company: String,
    pub job_title: String,
    pub portal: String,
    pub stage: String,
    pub fit_decision: Option<String>,
    pub fit_score: Option<i32>,
    pub research_sources_json: String,
    pub resume_md_path: Option<String>,
    pub resume_pdf_path: Option<String>,
    pub resume_sha256: Option<String>,
    pub cover_letter_path: Option<String>,
    pub cover_letter_sha256: Option<String>,
    pub verification_passed: Option<bool>,
    pub verification_summary: Option<String>,
    pub form_fields_json: String,
    pub approval_snapshot_sha256: Option<String>,
    pub workflow_state: String,
    pub submission_receipt: Option<String>,
    pub failure_stage: Option<String>,
    pub failure_root_cause: Option<String>,
    pub retry_safe: bool,
    pub user_intervention_required: bool,
    pub invalidates_previous_approval: bool,
    pub recovery_action: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ApplicationRecord {
    pub id: i64,
    pub external_id: String,
    pub platform: String,
    pub job_title: String,
    pub company: String,
    pub location: Option<String>,
    pub apply_url: String,
    pub match_score: i32,
    pub resume_path: Option<String>,
    pub cover_letter_path: Option<String>,
    pub cover_letter_text: Option<String>,
    pub status: String,
    pub workflow_state: String,
    pub requisition_id: Option<String>,
    pub resume_sha256: Option<String>,
    pub fit_decision: Option<String>,
    pub scam_status: Option<String>,
    pub error_message: Option<String>,
    pub applied_at: String,
    pub updated_at: String,
    pub notes: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct WorkflowFailure {
    pub failure_stage: String,
    pub failure_root_cause: String,
    pub retry_safe: bool,
    pub user_intervention_required: bool,
    pub invalidates_previous_approval: bool,
    pub recovery_action: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrips_application_states_and_portal_actions() {
        let states = [
            ApplicationState::New,
            ApplicationState::Analyzed,
            ApplicationState::FitApproved,
            ApplicationState::DocumentsGenerated,
            ApplicationState::DocumentsVerified,
            ApplicationState::HumanReview,
            ApplicationState::ApplicationReady,
            ApplicationState::HumanSubmissionApproval,
            ApplicationState::SubmissionAttempted,
            ApplicationState::Confirmed,
            ApplicationState::Unknown,
            ApplicationState::Failed,
        ];
        for st in states {
            let label = st.as_str();
            assert_eq!(ApplicationState::parse(label), Some(st));
            assert_eq!(
                ApplicationState::parse(&format!("  {} ", label.to_ascii_lowercase())),
                Some(st)
            );
        }
        assert_eq!(ApplicationState::parse("NOT_A_STATE"), None);

        let decision = PolicyDecision {
            portal: "greenhouse".into(),
            action: PortalAction::AssistedFillAllowed,
            can_auto_fill: true,
            can_submit_with_approval: true,
            requires_human_handoff: false,
            reason: "verified".into(),
            policy_version: "1.0.0".into(),
        };
        let json = serde_json::to_string(&decision).expect("serialize");
        let back: PolicyDecision = serde_json::from_str(&json).expect("deserialize");
        assert_eq!(back, decision);
        assert_eq!(back.action.as_str(), "assisted_fill_allowed");
    }
}
