"""Shared Phase 2-5 Pydantic contracts for ApplyForge Core modules.

All workers and adapters import these canonical schemas rather than
redefining overlapping data structures.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Worker 1: Job Intelligence (Fit Gate, Dedup, Scam Detection)
# ---------------------------------------------------------------------------


class ScamClassification(str, Enum):
    CONFIRMED_SCAM = "CONFIRMED_SCAM"
    HIGH_RISK = "HIGH_RISK"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    NO_OBVIOUS_WARNING = "NO_OBVIOUS_WARNING"


class ScamSignal(BaseModel):
    code: str
    severity: Literal["critical", "high", "medium", "low"]
    detail: str


class ScamReport(BaseModel):
    classification: ScamClassification
    signals: list[ScamSignal] = Field(default_factory=list)
    auto_reject: bool = False  # Only True for CONFIRMED_SCAM


class FitGateResult(BaseModel):
    eligible: bool
    decision: Literal["strong_match", "worth_considering", "weak_match", "skip", "needs_confirmation"]
    total_score: int = Field(ge=0, le=100)
    breakdown: dict[str, float] = Field(default_factory=dict)  # K, P, E, R, L
    confirmed_failures: list[str] = Field(default_factory=list)
    unknown_requirements: list[str] = Field(default_factory=list)
    explanation: str = ""


class JobIdentity(BaseModel):
    company_domain: str = ""
    company_name: str
    job_title_normalized: str
    location_normalized: str = ""
    employment_type: str = ""
    requisition_id: str = ""
    ats_job_id: str = ""
    posting_date: str = ""
    canonical_url: str
    description: str = ""


class DedupMatch(BaseModel):
    is_duplicate: bool
    stage: Literal["exact", "fuzzy", "none"]
    similarity_score: float = Field(default=0.0, ge=0.0, le=1.0)
    matched_application_id: int | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# Worker 2: Fact Bank, Claim Provenance & Document Metadata
# ---------------------------------------------------------------------------


class TailoredBullet(BaseModel):
    text: str
    claim_refs: list[str] = Field(default_factory=list)
    fact_ids: list[str] = Field(default_factory=list)
    technologies_used: list[str] = Field(default_factory=list)


class DocumentBuildMetadata(BaseModel):
    fact_ids_used: list[str] = Field(default_factory=list)
    claim_refs_used: list[str] = Field(default_factory=list)
    template_name: str = "classic"
    resume_sha256: str = ""
    cover_letter_sha256: str = ""
    provider: str = "cli_brain"
    model: str = ""


class TailoredDocumentBundle(BaseModel):
    resume_markdown: str
    cover_letter_text: str = ""
    bullets: list[TailoredBullet] = Field(default_factory=list)
    metadata: DocumentBuildMetadata


# ---------------------------------------------------------------------------
# Worker 3: Independent Verifier & ATS Validation
# ---------------------------------------------------------------------------


class VerificationIssue(BaseModel):
    severity: Literal["error", "warning"]
    category: Literal["claim", "metric", "technology", "education", "consistency", "ats_pdf", "style"]
    message: str
    detail: str = ""


class ATSExtractionReport(BaseModel):
    readable: bool
    char_count: int = 0
    page_count: int = 0
    extracted_preview: str = ""
    warnings: list[str] = Field(default_factory=list)


class VisualPageMetric(BaseModel):
    page_number: int
    ink_ratio: float
    is_blank: bool = False
    edge_clipping_detected: bool = False
    text_char_count: int = 0
    widow_lines: list[str] = Field(default_factory=list)


class VisualQAReport(BaseModel):
    readable: bool
    page_count: int = 0
    rendered_png_paths: list[str] = Field(default_factory=list)
    pages: list[VisualPageMetric] = Field(default_factory=list)
    blank_pages: list[int] = Field(default_factory=list)
    clipped_pages: list[int] = Field(default_factory=list)
    underfilled_pages: list[int] = Field(default_factory=list)
    font_warnings: list[str] = Field(default_factory=list)
    missing_keywords: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    visually_inspected: bool = False
    passed: bool = True


class VerificationReport(BaseModel):
    passed: bool
    deterministic_passed: bool
    llm_verifier_passed: bool | None = None
    issues: list[VerificationIssue] = Field(default_factory=list)
    ats_report: ATSExtractionReport | None = None
    summary: str = ""


# ---------------------------------------------------------------------------
# Worker 4: Company Research & Canonical Form Schema
# ---------------------------------------------------------------------------


class SourceTier(str, Enum):
    OFFICIAL = "official"
    INDEPENDENT = "independent"
    EMPLOYEE_OPINION = "employee_opinion"
    UNVERIFIED = "unverified"


class ResearchClaim(BaseModel):
    claim: str
    source: str = ""
    source_tier: SourceTier = SourceTier.UNVERIFIED
    verified: bool = False


class ReferralSuggestion(BaseModel):
    role_or_title: str
    relevance: str
    source: str = ""
    draft_message: str
    auto_send: bool = False  # Never auto-sent


class CompanyResearchReport(BaseModel):
    company: str
    official_domain: str = ""
    claims: list[ResearchClaim] = Field(default_factory=list)
    products: list[str] = Field(default_factory=list)
    engineering_culture: list[str] = Field(default_factory=list)
    referral_suggestions: list[ReferralSuggestion] = Field(default_factory=list)
    scam_signals: list[str] = Field(default_factory=list)
    injection_detected: bool = False


class AnswerState(str, Enum):
    VERIFIED = "verified"
    NEEDS_CONTEXT = "needs_context"
    UNKNOWN = "unknown"
    SENSITIVE = "sensitive"
    AMBIGUOUS = "ambiguous"
    PROHIBITED = "prohibited"


class CanonicalFormField(BaseModel):
    field_id: str
    label: str
    control_type: Literal["text", "textarea", "number", "select", "radio", "checkbox", "file", "unknown"] = "text"
    semantic_type: str = "unknown"
    taxonomy_category: str = "other_unknown"
    required: bool = False
    options: list[str] = Field(default_factory=list)
    max_length: int | None = None
    expected_format: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    requires_user_confirmation: bool = True


class FormAnswerDraft(BaseModel):
    field_id: str
    label: str
    semantic_type: str
    taxonomy_category: str = "other_unknown"
    proposed_value: Any = None
    state: AnswerState = AnswerState.UNKNOWN
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    requires_user_confirmation: bool = True
    source: str = ""
    evidence_refs: list[str] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)


class CanonicalFormPlan(BaseModel):
    portal: str
    job_url: str
    fields: list[CanonicalFormField] = Field(default_factory=list)
    drafts: list[FormAnswerDraft] = Field(default_factory=list)
    unresolved_count: int = 0
    manual_handoff_required: bool = False
    handoff_reason: str = ""
