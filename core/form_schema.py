"""Canonical application form classification, sanitization, and safe answer drafting."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from core.answer_memory import find_matching_answer
from core.contracts import (
    AnswerState,
    CanonicalFormField,
    CanonicalFormPlan,
    FormAnswerDraft,
)
from core.schemas import AnswerMemoryDocument, ProfileDocument
from core.security_guard import (
    FORBIDDEN_FIELD_NAMES,
    SecurityViolationError,
    assert_no_forbidden_secrets,
    detect_prompt_injection,
)

CONFIDENCE_THRESHOLD = 0.85

ANSWER_TAXONOMY_CATEGORIES: tuple[str, ...] = (
    "personal_identity",
    "education",
    "experience",
    "technical_skills",
    "project_description",
    "why_this_company",
    "why_this_role",
    "behavioral_situational",
    "portfolio",
    "work_authorization",
    "sponsorship",
    "salary_compensation",
    "legal_declaration",
    "other_unknown",
)

SENSITIVE_SEMANTIC_TYPES: frozenset[str] = frozenset({
    "work_authorization",
    "visa_sponsorship",
    "salary_expectation",
    "legal_declaration",
})

SEMANTIC_TYPES: tuple[str, ...] = (
    "full_name",
    "first_name",
    "last_name",
    "email",
    "phone",
    "linkedin_url",
    "graduation_year",
    "professional_experience",
    "work_authorization",
    "visa_sponsorship",
    "salary_expectation",
    "notice_period",
    "resume_upload",
    "cover_letter",
    "unknown",
)

ControlType = Literal["text", "textarea", "number", "select", "radio", "checkbox", "file", "unknown"]

_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")

_FORBIDDEN_LABEL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:social security|ssn)\b", re.I),
    re.compile(r"\b(?:aadhaar|aadhar)\b", re.I),
    re.compile(r"\b(?:pan number|pan card)\b", re.I),
    re.compile(r"\b(?:passport number|national id|government id)\b", re.I),
    re.compile(r"\b(?:bank account|routing number|iban|credit card|cvv)\b", re.I),
    re.compile(r"\b(?:password|passphrase|api key|access token)\b", re.I),
)

_SEMANTIC_RULES: tuple[tuple[str, float, tuple[re.Pattern[str], ...]], ...] = (
    (
        "work_authorization",
        0.95,
        (
            re.compile(r"\b(?:work authorization|work permit|right to work)\b", re.I),
            re.compile(r"\b(?:legally\s+)?authori[sz]ed\s+to\s+work\b", re.I),
            re.compile(r"\beligible\s+to\s+work\b", re.I),
        ),
    ),
    (
        "visa_sponsorship",
        0.95,
        (
            re.compile(r"\b(?:visa\s+sponsorship|require\s+sponsorship|need\s+sponsorship)\b", re.I),
            re.compile(r"\b(?:sponsorship|visa\s+status|h1b|h-1b)\b", re.I),
        ),
    ),
    (
        "salary_expectation",
        0.95,
        (
            re.compile(r"\b(?:salary|compensation|expected\s+ctc|current\s+ctc)\b", re.I),
            re.compile(r"\b(?:desired\s+pay|expected\s+pay|pay\s+expectation|hourly\s+rate)\b", re.I),
        ),
    ),
    (
        "notice_period",
        0.91,
        (
            re.compile(r"\b(?:notice\s+period|days\s+notice)\b", re.I),
            re.compile(r"\b(?:how\s+soon\s+can\s+you\s+start|earliest\s+start\s+date|availability\s+to\s+start)\b", re.I),
        ),
    ),
    (
        "graduation_year",
        0.92,
        (
            re.compile(r"\b(?:graduation\s+year|year\s+of\s+graduation|grad\s+year|expected\s+graduation|passing\s+year)\b", re.I),
        ),
    ),
    (
        "professional_experience",
        0.91,
        (
            re.compile(r"\b(?:years\s+of\s+(?:professional\s+|work\s+|relevant\s+)?experience)\b", re.I),
            re.compile(r"\b(?:professional\s+experience|total\s+experience|years\s+experience)\b", re.I),
        ),
    ),
    (
        "linkedin_url",
        0.96,
        (
            re.compile(r"\blinkedin\b", re.I),
        ),
    ),
    (
        "email",
        0.97,
        (
            re.compile(r"\b(?:e-?mail|email\s+address)\b", re.I),
        ),
    ),
    (
        "phone",
        0.95,
        (
            re.compile(r"\b(?:phone|mobile|telephone|contact\s+number)\b", re.I),
        ),
    ),
    (
        "cover_letter",
        0.94,
        (
            re.compile(r"\bcover\s*letter\b", re.I),
        ),
    ),
    (
        "resume_upload",
        0.94,
        (
            re.compile(r"\b(?:resume|curriculum\s+vitae|attach\s+cv|upload\s+cv|\bcv\b)\b", re.I),
        ),
    ),
    (
        "full_name",
        0.93,
        (
            re.compile(r"\b(?:full\s+name|your\s+name|applicant\s+name|candidate\s+name)\b", re.I),
        ),
    ),
)

_PARTIAL_NAME_RE = re.compile(r"\b(?:middle|given|family|sur)\s*name\b", re.I)
_FIRST_NAME_RE = re.compile(r"\b(?:first[\s_-]*name|given[\s_-]*name)\b", re.I)
_LAST_NAME_RE = re.compile(r"\b(?:last[\s_-]*name|surname|family[\s_-]*name)\b", re.I)

_TAXONOMY_LABEL_RULES: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    ("why_this_company", (re.compile(r"\bwhy\b.*\b(?:company|us|organization|team|work here)\b", re.I),)),
    ("why_this_role", (re.compile(r"\bwhy\b.*\b(?:role|position|internship|job|apply)\b", re.I),)),
    (
        "behavioral_situational",
        (
            re.compile(r"\btell (?:me|us) about a time\b", re.I),
            re.compile(r"\b(?:challenging|conflict|disagreement|ownership|mistake|proud)\b", re.I),
        ),
    ),
    ("project_description", (re.compile(r"\b(?:describe|detail).*\bproject\b|\bflagship project\b", re.I),)),
    ("technical_skills", (re.compile(r"\b(?:technical|domain)\s+skills?\b|\bpreferred\s+language\b", re.I),)),
    ("education", (re.compile(r"\b(?:school|university|degree|major|branch|cgpa|gpa|backlog|arrear|student)\b", re.I),)),
    ("portfolio", (re.compile(r"\b(?:github|portfolio|website|work\s+samples?)\b", re.I),)),
    ("legal_declaration", (re.compile(r"\b(?:non-?competes?|sanctioned|government\s+entity|acknowledge|certify|background\s+check|declaration|eeo|veteran|disability)\b", re.I),)),
    ("experience", (re.compile(r"\b(?:employer|current\s+title|work\s+history)\b", re.I),)),
)

_EMAIL_FORMAT_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL_FORMAT_RE = re.compile(r"^https?://\S+$", re.I)
_NUMBER_FORMAT_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_DATE_FORMAT_RE = re.compile(r"^(?:\d{4}-\d{2}(?:-\d{2})?|\d{1,2}/\d{1,2}/\d{2,4})$")


def map_to_taxonomy_category(semantic_type: str, label: str = "") -> str:
    """Map an internal field semantic type and label into the 14-class Answer Taxonomy."""
    direct: dict[str, str] = {
        "full_name": "personal_identity",
        "first_name": "personal_identity",
        "last_name": "personal_identity",
        "email": "personal_identity",
        "phone": "personal_identity",
        "linkedin_url": "portfolio",
        "graduation_year": "education",
        "professional_experience": "experience",
        "work_authorization": "work_authorization",
        "visa_sponsorship": "sponsorship",
        "salary_expectation": "salary_compensation",
        "notice_period": "experience",
        "legal_declaration": "legal_declaration",
    }
    if semantic_type in direct:
        return direct[semantic_type]
    for category, patterns in _TAXONOMY_LABEL_RULES:
        if any(pat.search(label) for pat in patterns):
            return category
    return "other_unknown"


def validate_form_answer(answer: Any, field: CanonicalFormField) -> list[str]:
    """Deterministically validate *answer* against *field* constraints and forbidden secrets."""
    errors: list[str] = []
    if answer in (None, ""):
        return errors
    try:
        assert_no_forbidden_secrets({"label": field.label, "value": answer}, context="form_answer")
    except SecurityViolationError as exc:
        errors.append(str(exc))
        return errors

    text = str(answer).strip()
    if field.max_length is not None and len(text) > field.max_length:
        errors.append(
            f"Answer length {len(text)} exceeds field max_length={field.max_length}"
        )
    if field.options and not _option_matches(text, field.options):
        errors.append(
            f"Answer '{text}' is not in allowed options: {', '.join(field.options)}"
        )
    if field.expected_format == "email" and not _EMAIL_FORMAT_RE.match(text):
        errors.append(f"Expected valid email format for '{field.label}'")
    elif field.expected_format == "url" and not _URL_FORMAT_RE.match(text):
        errors.append(f"Expected http(s) URL format for '{field.label}'")
    elif field.expected_format == "number" and not _NUMBER_FORMAT_RE.match(text):
        errors.append(f"Expected numeric value for '{field.label}'")
    elif field.expected_format == "date" and not _DATE_FORMAT_RE.match(text):
        errors.append(f"Expected date value for '{field.label}'")
    return errors


def sanitize_form_label(raw_text: str, max_len: int = 300) -> str:
    """Sanitize untrusted DOM label text into a plain single-line string."""
    if not raw_text:
        return ""
    cleaned = _CTRL_RE.sub(" ", raw_text)
    cleaned = _TAG_RE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:max_len]


def _normalize_control_type(raw_field: Mapping[str, Any]) -> ControlType:
    raw_type = str(
        raw_field.get("control_type")
        or raw_field.get("type")
        or raw_field.get("tag")
        or raw_field.get("role")
        or "text"
    ).strip().lower()

    if raw_type in ("textarea", "select", "radio", "checkbox", "file", "number"):
        return raw_type  # type: ignore[return-value]
    if raw_type in ("combobox", "dropdown", "listbox"):
        return "select"
    if raw_type == "range":
        return "number"
    if raw_type in ("text", "email", "tel", "url", "input", "search"):
        return "text"
    return "unknown"


def _field_has_injection(raw_field: Mapping[str, Any]) -> bool:
    parts: list[str] = []
    for key in ("label", "aria_label", "aria-label", "placeholder", "name", "id", "field_id", "description"):
        val = raw_field.get(key)
        if isinstance(val, str) and val:
            parts.append(val)
    for opt in raw_field.get("options") or []:
        if isinstance(opt, str) and opt:
            parts.append(opt)
    return any(bool(detect_prompt_injection(part)) for part in parts)


def _field_is_forbidden(raw_label: str, field_id: str, field_name: str) -> bool:
    for identifier in (field_id, field_name):
        norm = identifier.strip().lower().replace("-", "_").replace(" ", "_")
        if norm in FORBIDDEN_FIELD_NAMES:
            return True
    return any(pat.search(raw_label) for pat in _FORBIDDEN_LABEL_PATTERNS)


def _classify_semantic_type(
    raw_field: Mapping[str, Any],
    clean_label: str,
    control_type: ControlType,
) -> tuple[str, float, bool]:
    """Return (semantic_type, confidence, is_ambiguous)."""
    html_type = str(raw_field.get("type") or "").strip().lower()
    raw_name = str(raw_field.get("name") or raw_field.get("id") or raw_field.get("field_id") or "")
    combined = " ".join(part for part in (clean_label, raw_name.replace("_", " ").replace("-", " ")) if part)

    if html_type == "email":
        return "email", 0.97, False
    if html_type == "tel":
        return "phone", 0.95, False

    if control_type == "file":
        if re.search(r"\bcover\b", combined, re.I):
            return "cover_letter", 0.95, False
        if re.search(r"\b(?:resume|cv)\b", combined, re.I):
            return "resume_upload", 0.95, False
        return "unknown", 0.4, False

    matches: list[tuple[str, float]] = []
    if _FIRST_NAME_RE.search(combined) and not _LAST_NAME_RE.search(combined):
        return "first_name", 0.92, False
    if _LAST_NAME_RE.search(combined) and not _FIRST_NAME_RE.search(combined):
        return "last_name", 0.92, False

    for sem_type, conf, patterns in _SEMANTIC_RULES:
        if any(pat.search(combined) for pat in patterns):
            matches.append((sem_type, conf))

    if not matches:
        # Exact bare "Name" label/name without first/last qualifier
        if re.fullmatch(r"name\*?", clean_label.strip().lower()) and not _PARTIAL_NAME_RE.search(combined):
            return "full_name", 0.90, False
        return "unknown", 0.0, False

    if len(matches) > 1:
        # Multiple distinct semantic intents in one question -> ambiguous, require confirmation
        primary_type, _ = matches[0]
        return primary_type, 0.60, True

    sem_type, conf = matches[0]
    if sem_type == "full_name" and _PARTIAL_NAME_RE.search(combined):
        return "unknown", 0.40, False

    return sem_type, conf, False


def classify_form_field(raw_field: Mapping[str, Any], index: int = 0) -> CanonicalFormField:
    """Classify a raw DOM/Playwright form field dictionary into CanonicalFormField."""
    field_id = str(
        raw_field.get("field_id")
        or raw_field.get("id")
        or raw_field.get("name")
        or f"field_{index}"
    ).strip()

    raw_label = str(
        raw_field.get("label")
        or raw_field.get("aria_label")
        or raw_field.get("aria-label")
        or raw_field.get("placeholder")
        or raw_field.get("name")
        or field_id
    )
    clean_label = sanitize_form_label(raw_label) or field_id
    control_type = _normalize_control_type(raw_field)
    required = bool(raw_field.get("required", False))
    options = [
        sanitize_form_label(str(opt), max_len=120)
        for opt in (raw_field.get("options") or [])
        if str(opt).strip()
    ]

    raw_max_len = raw_field.get("max_length") or raw_field.get("maxlength")
    max_length = int(raw_max_len) if isinstance(raw_max_len, (int, str)) and str(raw_max_len).isdigit() else None
    raw_fmt = str(raw_field.get("expected_format") or raw_field.get("type") or "").strip().lower()
    expected_format = raw_fmt if raw_fmt in {"email", "url", "number", "date"} else ""

    raw_name = str(raw_field.get("name") or "")
    if _field_has_injection(raw_field) or _field_is_forbidden(raw_label, field_id, raw_name):
        return CanonicalFormField(
            field_id=field_id,
            label=clean_label,
            control_type=control_type,
            semantic_type="unknown",
            taxonomy_category="other_unknown",
            required=required,
            options=options,
            max_length=max_length,
            expected_format=expected_format,
            confidence=0.0,
            requires_user_confirmation=True,
        )

    sem_type, confidence, is_ambiguous = _classify_semantic_type(raw_field, clean_label, control_type)
    taxonomy_category = map_to_taxonomy_category(sem_type, clean_label)
    if sem_type == "unknown" and taxonomy_category == "legal_declaration":
        sem_type = "legal_declaration"
        confidence = max(confidence, 0.90)

    requires_confirm = (
        sem_type in SENSITIVE_SEMANTIC_TYPES
        or sem_type == "unknown"
        or confidence < CONFIDENCE_THRESHOLD
        or is_ambiguous
    )

    return CanonicalFormField(
        field_id=field_id,
        label=clean_label,
        control_type=control_type,
        semantic_type=sem_type,
        taxonomy_category=taxonomy_category,
        required=required,
        options=options,
        max_length=max_length,
        expected_format=expected_format,
        confidence=confidence,
        requires_user_confirmation=requires_confirm,
    )


def _profile_value(
    profile: ProfileDocument | Mapping[str, Any] | None,
    semantic_type: str,
) -> str:
    if profile is None:
        return ""
    if isinstance(profile, ProfileDocument):
        name_parts = (profile.personal.full_name or "").split()
        first_part = name_parts[0] if len(name_parts) >= 2 else ""
        last_part = " ".join(name_parts[1:]) if len(name_parts) >= 2 else ""
        mapping = {
            "full_name": profile.personal.full_name,
            "first_name": first_part,
            "last_name": last_part,
            "email": profile.personal.email,
            "phone": profile.personal.phone,
            "linkedin_url": profile.personal.linkedin_url,
            "graduation_year": profile.education.graduation_year,
        }
        return str(mapping.get(semantic_type, "") or "").strip()

    personal = profile.get("personal") if isinstance(profile.get("personal"), Mapping) else profile
    education = profile.get("education") if isinstance(profile.get("education"), Mapping) else profile
    if semantic_type in ("first_name", "last_name") and isinstance(personal, Mapping):
        direct = str(personal.get(semantic_type, "") or "").strip()
        if direct:
            return direct
        parts = str(personal.get("full_name", "") or "").split()
        if len(parts) >= 2:
            return parts[0] if semantic_type == "first_name" else " ".join(parts[1:])
        return ""
    if semantic_type in ("full_name", "email", "phone", "linkedin_url") and isinstance(personal, Mapping):
        return str(personal.get(semantic_type, "") or "").strip()
    if semantic_type == "graduation_year" and isinstance(education, Mapping):
        return str(education.get("graduation_year", "") or "").strip()
    return ""


def _option_matches(value: Any, options: list[str]) -> bool:
    if not options:
        return True
    val_norm = str(value).strip().lower()
    return any(opt.strip().lower() == val_norm for opt in options)


def build_form_plan(
    raw_fields: Sequence[Mapping[str, Any]],
    *,
    portal: str = "unknown",
    job_url: str = "",
    profile: ProfileDocument | Mapping[str, Any] | None = None,
    answer_memory: AnswerMemoryDocument | None = None,
    resume_path: str = "",
    cover_letter_text: str = "",
    cover_letter_path: str = "",
) -> CanonicalFormPlan:
    """Classify form fields and draft safe, non-invented answers with confirmation gates."""
    fields: list[CanonicalFormField] = []
    drafts: list[FormAnswerDraft] = []
    injection_found = False

    for idx, raw_field in enumerate(raw_fields):
        raw_label = str(
            raw_field.get("label")
            or raw_field.get("aria_label")
            or raw_field.get("aria-label")
            or raw_field.get("placeholder")
            or raw_field.get("name")
            or ""
        )
        raw_name = str(raw_field.get("name") or "")
        field = classify_form_field(raw_field, index=idx)
        fields.append(field)

        if _field_has_injection(raw_field):
            injection_found = True
            drafts.append(
                FormAnswerDraft(
                    field_id=field.field_id,
                    label=field.label,
                    semantic_type="unknown",
                    proposed_value=None,
                    state=AnswerState.PROHIBITED,
                    confidence=0.0,
                    requires_user_confirmation=True,
                    source="prompt_injection_detected",
                )
            )
            continue

        if _field_is_forbidden(raw_label, field.field_id, raw_name):
            drafts.append(
                FormAnswerDraft(
                    field_id=field.field_id,
                    label=field.label,
                    semantic_type="unknown",
                    proposed_value=None,
                    state=AnswerState.PROHIBITED,
                    confidence=0.0,
                    requires_user_confirmation=True,
                    source="security_guard_prohibited",
                )
            )
            continue

        mem_match = (
            find_matching_answer(
                answer_memory,
                question=field.label,
                question_id=field.field_id,
                semantic_type=field.semantic_type,
            )
            if answer_memory is not None
            else None
        )

        # Ambiguous classification -> never auto-approve
        if field.semantic_type != "unknown" and field.confidence < CONFIDENCE_THRESHOLD:
            proposed = mem_match.entry.answer if mem_match is not None else None
            drafts.append(
                FormAnswerDraft(
                    field_id=field.field_id,
                    label=field.label,
                    semantic_type=field.semantic_type,
                    taxonomy_category=field.taxonomy_category,
                    proposed_value=proposed,
                    state=AnswerState.AMBIGUOUS,
                    confidence=field.confidence,
                    requires_user_confirmation=True,
                    source="answer_memory" if mem_match is not None else "",
                )
            )
            continue

        # Sensitive fields ALWAYS require user confirmation
        if field.semantic_type in SENSITIVE_SEMANTIC_TYPES:
            proposed = mem_match.entry.answer if mem_match is not None else None
            drafts.append(
                FormAnswerDraft(
                    field_id=field.field_id,
                    label=field.label,
                    semantic_type=field.semantic_type,
                    taxonomy_category=field.taxonomy_category,
                    proposed_value=proposed,
                    state=AnswerState.SENSITIVE,
                    confidence=field.confidence if proposed is not None else 0.0,
                    requires_user_confirmation=True,
                    source="answer_memory" if mem_match is not None else "",
                )
            )
            continue

        # Unknown semantic type -> never invent; require confirmation even if memory matched
        if field.semantic_type == "unknown":
            if mem_match is not None and mem_match.entry.answer not in (None, ""):
                drafts.append(
                    FormAnswerDraft(
                        field_id=field.field_id,
                        label=field.label,
                        semantic_type="unknown",
                        taxonomy_category=field.taxonomy_category,
                        proposed_value=mem_match.entry.answer,
                        state=AnswerState.NEEDS_CONTEXT,
                        confidence=min(mem_match.score, 0.80),
                        requires_user_confirmation=True,
                        source=f"answer_memory:{mem_match.match_type}",
                    )
                )
            else:
                drafts.append(
                    FormAnswerDraft(
                        field_id=field.field_id,
                        label=field.label,
                        semantic_type="unknown",
                        taxonomy_category=field.taxonomy_category,
                        proposed_value=None,
                        state=AnswerState.UNKNOWN,
                        confidence=0.0,
                        requires_user_confirmation=True,
                        source="",
                    )
                )
            continue

        # Standard known non-sensitive fields
        proposed_value: Any = None
        source = ""

        if field.semantic_type == "resume_upload" and resume_path:
            proposed_value = resume_path
            source = "document_package"
        elif field.semantic_type == "cover_letter":
            if field.control_type == "file" and cover_letter_path:
                proposed_value = cover_letter_path
                source = "document_package"
            elif field.control_type != "file" and cover_letter_text:
                proposed_value = cover_letter_text
                source = "document_package"
        else:
            prof_val = _profile_value(profile, field.semantic_type)
            if prof_val:
                proposed_value = prof_val
                source = "profile"

        if proposed_value in (None, "") and mem_match is not None and mem_match.entry.answer not in (None, ""):
            proposed_value = mem_match.entry.answer
            source = f"answer_memory:{mem_match.match_type}"
            if mem_match.entry.status != "approved" or mem_match.entry.requires_user_confirmation:
                drafts.append(
                    FormAnswerDraft(
                        field_id=field.field_id,
                        label=field.label,
                        semantic_type=field.semantic_type,
                        taxonomy_category=field.taxonomy_category,
                        proposed_value=proposed_value,
                        state=AnswerState.NEEDS_CONTEXT,
                        confidence=min(field.confidence, mem_match.score),
                        requires_user_confirmation=True,
                        source=source,
                    )
                )
                continue

        if proposed_value in (None, ""):
            drafts.append(
                FormAnswerDraft(
                    field_id=field.field_id,
                    label=field.label,
                    semantic_type=field.semantic_type,
                    taxonomy_category=field.taxonomy_category,
                    proposed_value=None,
                    state=AnswerState.NEEDS_CONTEXT,
                    confidence=0.0,
                    requires_user_confirmation=True,
                    source="",
                )
            )
            continue

        val_errors = validate_form_answer(proposed_value, field)
        if val_errors or not _option_matches(proposed_value, field.options):
            drafts.append(
                FormAnswerDraft(
                    field_id=field.field_id,
                    label=field.label,
                    semantic_type=field.semantic_type,
                    taxonomy_category=field.taxonomy_category,
                    proposed_value=proposed_value,
                    state=AnswerState.AMBIGUOUS,
                    confidence=0.60,
                    requires_user_confirmation=True,
                    source=source,
                    evidence_refs=[source] if source else [],
                    validation_errors=val_errors,
                )
            )
            continue

        drafts.append(
            FormAnswerDraft(
                field_id=field.field_id,
                label=field.label,
                semantic_type=field.semantic_type,
                taxonomy_category=field.taxonomy_category,
                proposed_value=proposed_value,
                state=AnswerState.VERIFIED,
                confidence=field.confidence,
                requires_user_confirmation=False,
                source=source,
                evidence_refs=[source] if source else [],
            )
        )

    unresolved_count = sum(
        1
        for d in drafts
        if d.state != AnswerState.VERIFIED
        or d.requires_user_confirmation
        or d.proposed_value in (None, "")
    )
    manual_handoff = injection_found or unresolved_count > 0
    reason = ""
    if injection_found:
        reason = "Prompt injection detected in external form labels — manual review required"
    elif unresolved_count > 0:
        reason = f"{unresolved_count} field(s) require user confirmation or missing context"

    return CanonicalFormPlan(
        portal=portal,
        job_url=job_url,
        fields=fields,
        drafts=drafts,
        unresolved_count=unresolved_count,
        manual_handoff_required=manual_handoff,
        handoff_reason=reason,
    )
