"""Deterministic and optional LLM-assisted verification for tailored application packages."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, Protocol, runtime_checkable

from core.ats_validation import (
    PDFInput,
    lint_human_voice,
    validate_cover_letter_format,
    validate_pdf_ats_readability,
    validate_resume_format,
    validate_typography_and_dates,
)
from core.contracts import (
    ATSExtractionReport,
    FormAnswerDraft,
    TailoredBullet,
    TailoredDocumentBundle,
    VerificationIssue,
    VerificationReport,
)
from core.jd_analyzer import SYNONYM_MAP, TECH_TERMS, normalize_term
from core.schemas import (
    AnswerEntry,
    AnswerMemoryDocument,
    EducationSummary,
    FactBankDocument,
    FactClaim,
    FactItem,
    PersonalInfo,
    ProfileDocument,
)
from core.security_guard import wrap_untrusted_content

FactBank = FactBankDocument

# ---------------------------------------------------------------------------
# Regexes & Normalization Constants
# ---------------------------------------------------------------------------

_BULLET_LINE_RE = re.compile(r"^\s*[-*•]\s+(.+)$", re.MULTILINE)
_HEADING_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s*|\*\*)([A-Za-z][A-Za-z0-9 &/_-]{1,60})(?:\*\*)?\s*:?\s*$")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})(?!\w)")
_TECH_VERSION_RE = re.compile(
    r"\b(?:python|java|go|golang|rust|node(?:\.?js)?|react|vue|angular|next(?:\.?js)?|"
    r"django|flask|fastapi|postgres(?:ql)?|mysql|redis|docker|kubernetes|k8s|"
    r"tls|ssl|http/?|oauth|ipv|sha-?|ec|s|web|arm|x86_?|win|v)\s*[-_/]?\d+(?:\.\d+)*\b",
    re.IGNORECASE,
)
_COMMON_TECH_IDENTIFIERS_RE = re.compile(
    r"\b(?:b2b|b2c|24/7|oauth2|http/2|http/3|ipv4|ipv6|sha-?256|sha-?1|md5|utf-?8|iso\d+|100%?\s*remote)\b",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"(?<![A-Za-z0-9])([+-]?\d+(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)
_CURRENCY_RE = re.compile(
    r"(?:([$€£₹])\s*(\d[\d,]*(?:\.\d+)?)\s*([kKmMbBtT])?\b|"
    r"\b(USD|EUR|GBP|INR)\s*(\d[\d,]*(?:\.\d+)?)\s*([kKmMbBtT])?\b)",
    re.IGNORECASE,
)
_SCALED_OR_PLUS_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*([xX])\b|"
    r"\b(\d[\d,]*(?:\.\d+)?)\s*([kKmMbB])(\+)?\b|"
    r"\b(\d[\d,]*)\+(?!\w)"
)
_UNIT_METRIC_RE = re.compile(
    r"\b(\d[\d,]*(?:\.\d+)?)\s*"
    r"(ms|sec|secs|seconds|min|mins|minutes|hr|hrs|hours|days|weeks|months|years|"
    r"kb|mb|gb|tb|pb|rps|qps|tps|fps|users|customers|clients|engineers|developers|"
    r"services|endpoints|tests|pipelines|nodes|pods|requests|transactions|records|rows|projects|teams)\b",
    re.IGNORECASE,
)
_STANDALONE_NUM_RE = re.compile(r"(?<![A-Za-z0-9./-])\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9./-])")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_GPA_RE = re.compile(r"\b(?:GPA|CGPA)\s*[:=]?\s*(\d(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?", re.IGNORECASE)

_GRAD_PHRASE_RE = re.compile(
    r"(?:expected\s+(?:graduation\s+)?|class\s+of\s+|graduat(?:ing|ed|ion)\s+(?:in\s+)?)"
    r"(?:[A-Za-z]+\s+)?((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_DATE_RANGE_RE = re.compile(
    r"\b(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z.]*\s+)?(?:19|20)\d{2}\s*"
    r"(?:-|–|—|\bto\b)\s*"
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z.]*\s+)?((?:19|20)\d{2}|present|current)\b",
    re.IGNORECASE,
)

_AMBIGUOUS_LOWERCASE_TECHS: frozenset[str] = frozenset({"go", "rest", "r"})
_EXTRA_TECH_ALIASES: dict[str, str] = {
    "k8s": "kubernetes",
    "postgres": "postgresql",
    "golang": "go",
    "node": "nodejs",
    "py": "python",
    "ts": "typescript",
    "js": "javascript",
}

_DEGREE_LEVELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("doctorate", ("ph.d", "phd", "doctorate", "doctoral", "d.phil")),
    ("master", ("m.s", "ms", "m.sc", "msc", "m.tech", "mtech", "m.e", "m.a", "ma", "mba", "master")),
    ("bachelor", ("b.s", "bs", "b.sc", "bsc", "b.tech", "btech", "b.e", "be", "b.a", "ba", "bachelor", "undergraduate")),
    ("associate", ("a.s", "a.a", "associate")),
)

_WORK_AUTH_NO_RE = re.compile(
    r"\b(?:no|not authorized|require(?:s)?\s+(?:visa\s+)?sponsorship|need(?:s)?\s+(?:visa\s+)?sponsorship)\b",
    re.IGNORECASE,
)
_WORK_AUTH_YES_RE = re.compile(
    r"\b(?:yes|authorized to work|legally authorized|without\s+(?:visa\s+)?sponsorship|no sponsorship required)\b",
    re.IGNORECASE,
)
_NOTICE_IMMEDIATE_RE = re.compile(
    r"\b(?:immediate(?:ly)?|available\s+immediately|0\s*(?:days?|weeks?)|no\s+notice)\b",
    re.IGNORECASE,
)
_NOTICE_DURATION_RE = re.compile(
    r"\b(\d+)[-\s]*(day|days|week|weeks|month|months)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Optional LLM Verifier Interface
# ---------------------------------------------------------------------------


@runtime_checkable
class OptionalLLMVerifier(Protocol):
    """Protocol for an optional second-pass LLM verifier."""

    def verify(
        self,
        bundle: TailoredDocumentBundle,
        fact_bank: FactBankDocument,
        *,
        profile: ProfileDocument | None = None,
        answer_memory: AnswerMemoryDocument | None = None,
        untrusted_context: dict[str, str] | None = None,
    ) -> bool | tuple[bool, list[VerificationIssue] | list[str] | str] | dict[str, Any] | VerificationReport:
        """Return second-pass verification verdict. Cannot override deterministic errors."""
        ...


LLMVerifyFn = Callable[..., Any]


# ---------------------------------------------------------------------------
# Coercion Helpers (work with Pydantic schemas, dicts, or duck-typed objects)
# ---------------------------------------------------------------------------


def _coerce_bundle(bundle: TailoredDocumentBundle | dict[str, Any]) -> tuple[TailoredDocumentBundle, list[str]]:
    """Coerce *bundle* to TailoredDocumentBundle and extract optional answer_refs."""
    extra_answer_refs: list[str] = []
    if isinstance(bundle, TailoredDocumentBundle):
        meta_extra = getattr(bundle.metadata, "model_extra", None) or {}
        if isinstance(meta_extra.get("answer_refs"), list):
            extra_answer_refs = [str(x) for x in meta_extra["answer_refs"]]
        return bundle, extra_answer_refs

    if isinstance(bundle, dict):
        raw_meta = bundle.get("metadata") or {}
        if isinstance(raw_meta, dict) and isinstance(raw_meta.get("answer_refs"), list):
            extra_answer_refs = [str(x) for x in raw_meta["answer_refs"]]
        if isinstance(bundle.get("answer_refs"), list):
            extra_answer_refs.extend(str(x) for x in bundle["answer_refs"])
        return TailoredDocumentBundle.model_validate(bundle), extra_answer_refs

    raise TypeError(f"Unsupported bundle type: {type(bundle).__name__}")


def _obj_to_fact_dict(item: Any) -> tuple[dict[str, Any], bool]:
    """Convert a FactItem, dict, or duck-typed object to a dict plus explicit verified flag."""
    if isinstance(item, FactItem):
        return item.model_dump(), False
    if hasattr(item, "model_dump"):
        dumped = item.model_dump()
        return dumped, getattr(item, "verified", False) is True
    if isinstance(item, dict):
        return item, item.get("verified") is True
    if hasattr(item, "id") and hasattr(item, "category") and hasattr(item, "title"):
        raw_claims = getattr(item, "claims", []) or []
        claims_list: list[Any] = []
        for c in raw_claims:
            if isinstance(c, FactClaim):
                claims_list.append(c.model_dump())
            elif hasattr(c, "model_dump"):
                claims_list.append(c.model_dump())
            elif isinstance(c, dict):
                claims_list.append(c)
            else:
                claims_list.append({
                    "id": getattr(c, "id", ""),
                    "text": getattr(c, "text", ""),
                    "evidence": getattr(c, "evidence", []),
                    "verified": bool(getattr(c, "verified", False)),
                })
        return {
            "id": getattr(item, "id"),
            "category": getattr(item, "category"),
            "title": getattr(item, "title"),
            "company": getattr(item, "company", ""),
            "institution": getattr(item, "institution", ""),
            "location": getattr(item, "location", ""),
            "dates": getattr(item, "dates", ""),
            "technologies": list(getattr(item, "technologies", []) or []),
            "claims": claims_list,
        }, getattr(item, "verified", False) is True
    raise TypeError(f"Unsupported fact item type: {type(item).__name__}")


def _coerce_fact_bank(fact_bank: Any) -> tuple[FactBankDocument, set[str], list[str]]:
    """Coerce *fact_bank* into FactBankDocument, explicit verified IDs, and extra verified techs."""
    explicit_verified_fact_ids: set[str] = set()
    extra_techs: list[str] = []

    if isinstance(fact_bank, FactBankDocument):
        return fact_bank, explicit_verified_fact_ids, extra_techs

    if hasattr(fact_bank, "document") and isinstance(fact_bank.document, FactBankDocument):
        return fact_bank.document, explicit_verified_fact_ids, extra_techs

    raw_facts: list[Any]
    if isinstance(fact_bank, dict):
        raw_facts = list(fact_bank.get("facts") or [])
        extra_techs = [str(t) for t in (fact_bank.get("verified_technologies") or [])]
    elif hasattr(fact_bank, "facts"):
        raw_facts = list(fact_bank.facts)
        extra_techs = [str(t) for t in (getattr(fact_bank, "verified_technologies", None) or [])]
    else:
        raise TypeError(f"Unsupported fact_bank type: {type(fact_bank).__name__}")

    normalized_facts: list[dict[str, Any]] = []
    for item in raw_facts:
        fact_dict, is_explicit_verified = _obj_to_fact_dict(item)
        if is_explicit_verified and fact_dict.get("id"):
            explicit_verified_fact_ids.add(str(fact_dict["id"]))
        normalized_facts.append(fact_dict)

    return FactBankDocument.model_validate({"facts": normalized_facts}), explicit_verified_fact_ids, extra_techs


def _coerce_profile(profile: ProfileDocument | dict[str, Any] | None) -> ProfileDocument | None:
    """Coerce full or partial profile dict into ProfileDocument."""
    if profile is None:
        return None
    if isinstance(profile, ProfileDocument):
        return profile
    if isinstance(profile, dict):
        personal_raw = profile.get("personal")
        if personal_raw is None:
            personal_obj = PersonalInfo(full_name="Candidate", email="")
        elif isinstance(personal_raw, PersonalInfo):
            personal_obj = personal_raw
        else:
            personal_obj = PersonalInfo.model_validate(personal_raw)

        edu_raw = profile.get("education") or {}
        edu_obj = edu_raw if isinstance(edu_raw, EducationSummary) else EducationSummary.model_validate(edu_raw)
        return ProfileDocument(personal=personal_obj, education=edu_obj)
    raise TypeError(f"Unsupported profile type: {type(profile).__name__}")


def _coerce_answer_memory(
    answer_memory: AnswerMemoryDocument | dict[str, Any] | list[Any] | None,
) -> AnswerMemoryDocument | None:
    """Coerce AnswerMemoryDocument, dict, or list of entries."""
    if answer_memory is None:
        return None
    if isinstance(answer_memory, AnswerMemoryDocument):
        return answer_memory
    if isinstance(answer_memory, dict):
        return AnswerMemoryDocument.model_validate(answer_memory)
    if isinstance(answer_memory, list):
        return AnswerMemoryDocument.model_validate({"answers": answer_memory})
    raise TypeError(f"Unsupported answer_memory type: {type(answer_memory).__name__}")


# ---------------------------------------------------------------------------
# Text & Section Parsing Helpers
# ---------------------------------------------------------------------------


def _split_markdown_sections(markdown: str) -> dict[str, str]:
    """Split markdown text into lowercase section_heading -> body text."""
    sections: dict[str, list[str]] = {"_preamble": []}
    current = "_preamble"
    for line in markdown.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            heading = m.group(1).strip().lower()
            current = heading
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _find_section_text(sections: dict[str, str], keywords: tuple[str, ...]) -> str:
    """Concatenate bodies of all sections whose heading contains any keyword."""
    parts = [body for heading, body in sections.items() if any(kw in heading for kw in keywords) and body]
    return "\n".join(parts).strip()


def _normalize_tech(term: str) -> str:
    """Normalize technology string via repo synonym map and aliases."""
    lowered = term.strip().lower()
    if lowered in _EXTRA_TECH_ALIASES:
        lowered = _EXTRA_TECH_ALIASES[lowered]
    return normalize_term(lowered)


def _extract_technologies(text: str, *, strict_prose: bool = True) -> list[str]:
    """Extract recognized technology names from *text*, guarding English words in prose."""
    if not text or not text.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    lowered = text.lower()

    for term in TECH_TERMS:
        if " " in term and re.search(rf"\b{re.escape(term)}\b", lowered):
            norm = _normalize_tech(term)
            if norm not in seen:
                seen.add(norm)
                found.append(norm)

    # Check multi-word synonyms too (e.g. "spring boot", "ruby on rails")
    for alias, canonical in SYNONYM_MAP.items():
        if " " in alias and re.search(rf"\b{re.escape(alias)}\b", lowered):
            if canonical not in seen:
                seen.add(canonical)
                found.append(canonical)

    token_re = re.compile(r"[A-Za-z][A-Za-z0-9+#./-]*")
    for raw_tok in token_re.findall(text):
        stripped = raw_tok.strip(".,;:()")
        if not stripped:
            continue
        norm = _normalize_tech(stripped)
        if norm not in TECH_TERMS:
            continue
        if strict_prose and norm in _AMBIGUOUS_LOWERCASE_TECHS:
            # Guard English words ("go", "rest", "r") in prose unless explicitly cased
            if norm == "go" and stripped not in ("Go", "Golang", "GOLANG"):
                continue
            if norm == "rest" and not (stripped.isupper() or stripped.startswith("REST")):
                continue
            if norm == "r" and stripped != "R":
                continue
        if norm not in seen:
            seen.add(norm)
            found.append(norm)

    return sorted(found)


# ---------------------------------------------------------------------------
# Metric Extraction & Normalization
# ---------------------------------------------------------------------------


def _scale_factor(suffix: str | None) -> float:
    if not suffix:
        return 1.0
    return {"k": 1_000.0, "m": 1_000_000.0, "b": 1_000_000_000.0, "t": 1_000_000_000_000.0}.get(
        suffix.lower(), 1.0
    )


def _format_num(val: float) -> str:
    if val.is_integer():
        return str(int(val))
    return f"{val:g}"


def _clean_text_for_metrics(text: str, extra_phone: str = "") -> str:
    """Strip URLs, emails, phone numbers, tech versions, and notice phrases before scanning metrics."""
    cleaned = text
    if extra_phone:
        cleaned = cleaned.replace(extra_phone, " ")
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    cleaned = _PHONE_RE.sub(" ", cleaned)
    cleaned = _TECH_VERSION_RE.sub(" ", cleaned)
    cleaned = _COMMON_TECH_IDENTIFIERS_RE.sub(" ", cleaned)
    cleaned = re.sub(
        r"\b\d+[-\s]*(?:days?|weeks?|months?)\s+notice(?:\s+period)?\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
        r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _extract_metrics(text: str, *, extra_phone: str = "") -> list[tuple[str, str]]:
    """Extract normalized metric tokens as (canonical_key, display_text) pairs."""
    if not text or not text.strip():
        return []

    cleaned = _clean_text_for_metrics(text, extra_phone=extra_phone)
    metrics: list[tuple[str, str]] = []
    seen_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in seen_spans)

    def _record(start: int, end: int, key: str, display: str) -> None:
        seen_spans.append((start, end))
        metrics.append((key, display))

    # 1. Percentages
    for m in _PERCENT_RE.finditer(cleaned):
        val = abs(float(m.group(1)))
        _record(m.start(), m.end(), f"pct:{_format_num(val)}", m.group(0).strip())

    # 2. Currency amounts
    for m in _CURRENCY_RE.finditer(cleaned):
        if _overlaps(m.start(), m.end()):
            continue
        num_str = (m.group(2) or m.group(5) or "0").replace(",", "")
        suffix = m.group(3) or m.group(6)
        val = float(num_str) * _scale_factor(suffix)
        _record(m.start(), m.end(), f"num:{_format_num(val)}", m.group(0).strip())

    # 3. Scaled quantities & multipliers (3x, 100K, 2M+, 50+)
    for m in _SCALED_OR_PLUS_RE.finditer(cleaned):
        if _overlaps(m.start(), m.end()):
            continue
        if m.group(1) and m.group(2):  # 3x
            val = float(m.group(1))
            _record(m.start(), m.end(), f"mult:{_format_num(val)}", m.group(0).strip())
        elif m.group(3) and m.group(4):  # 100K / 2M+
            val = float(m.group(3).replace(",", "")) * _scale_factor(m.group(4))
            _record(m.start(), m.end(), f"num:{_format_num(val)}", m.group(0).strip())
        elif m.group(6):  # 50+
            val = float(m.group(6).replace(",", ""))
            _record(m.start(), m.end(), f"num:{_format_num(val)}", m.group(0).strip())

    # 4. Unit-suffixed metrics (200ms, 12 engineers, 5 years)
    for m in _UNIT_METRIC_RE.finditer(cleaned):
        if _overlaps(m.start(), m.end()):
            continue
        val = float(m.group(1).replace(",", ""))
        _record(m.start(), m.end(), f"num:{_format_num(val)}", m.group(0).strip())

    # 5. Remaining standalone numbers (skipping 4-digit years 1900-2099 and GPA scale denominators)
    for m in _STANDALONE_NUM_RE.finditer(cleaned):
        if _overlaps(m.start(), m.end()):
            continue
        raw = m.group(0).replace(",", "")
        if _YEAR_RE.fullmatch(raw):
            continue
        val = float(raw)
        _record(m.start(), m.end(), f"num:{_format_num(val)}", m.group(0).strip())

    return metrics


def _collect_allowed_metric_keys(
    texts: Iterable[str],
    *,
    profile: ProfileDocument | None = None,
    answer_memory: AnswerMemoryDocument | None = None,
) -> set[str]:
    """Build set of canonical metric keys present in verified supporting texts/profile."""
    keys: set[str] = set()
    for text in texts:
        for key, _ in _extract_metrics(text):
            keys.add(key)
    if profile and profile.education.gpa:
        for key, _ in _extract_metrics(profile.education.gpa):
            keys.add(key)
        # Standard GPA scales like /4.0 or /10.0 when profile GPA is provided
        keys.update({"num:4", "num:10"})
    if answer_memory:
        for entry in answer_memory.answers:
            if entry.status != "rejected" and entry.answer is not None:
                for key, _ in _extract_metrics(str(entry.answer)):
                    keys.add(key)
    return keys


# ---------------------------------------------------------------------------
# Deterministic Verification Checks
# ---------------------------------------------------------------------------


def _index_fact_bank(
    fact_bank: FactBankDocument,
    explicit_verified_fact_ids: set[str],
) -> tuple[dict[str, FactItem], dict[str, tuple[FactClaim, FactItem]], set[str]]:
    """Index facts and claims, and determine which facts are verified."""
    facts_by_id: dict[str, FactItem] = {}
    claims_by_id: dict[str, tuple[FactClaim, FactItem]] = {}
    verified_fact_ids: set[str] = set(explicit_verified_fact_ids)

    for fact in fact_bank.facts:
        facts_by_id[fact.id] = fact
        if any(c.verified for c in fact.claims):
            verified_fact_ids.add(fact.id)
        for claim in fact.claims:
            claims_by_id[claim.id] = (claim, fact)

    return facts_by_id, claims_by_id, verified_fact_ids


def _check_claim_references(
    bundle: TailoredDocumentBundle,
    facts_by_id: dict[str, FactItem],
    claims_by_id: dict[str, tuple[FactClaim, FactItem]],
    verified_fact_ids: set[str],
) -> list[VerificationIssue]:
    """Verify every tailored bullet and metadata ref points to verified fact bank claims."""
    issues: list[VerificationIssue] = []

    if not bundle.bullets:
        has_md_bullets = bool(_BULLET_LINE_RE.search(bundle.resume_markdown))
        if has_md_bullets and not bundle.metadata.claim_refs_used and not bundle.metadata.fact_ids_used:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="claim",
                    message="Resume contains bullet points without claim or fact provenance",
                    detail="bundle.bullets and metadata references are empty",
                )
            )

    for idx, bullet in enumerate(bundle.bullets, start=1):
        if not bullet.claim_refs and not bullet.fact_ids:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="claim",
                    message=f"Bullet #{idx} has no claim_refs or fact_ids",
                    detail=bullet.text[:120],
                )
            )
            continue

        for cid in bullet.claim_refs:
            entry = claims_by_id.get(cid)
            if entry is None:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="claim",
                        message=f"Bullet #{idx} references unknown claim_ref '{cid}'",
                        detail=bullet.text[:120],
                    )
                )
            elif not entry[0].verified:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="claim",
                        message=f"Bullet #{idx} references unverified claim '{cid}'",
                        detail=bullet.text[:120],
                    )
                )

        for fid in bullet.fact_ids:
            if fid not in facts_by_id:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="claim",
                        message=f"Bullet #{idx} references unknown fact_id '{fid}'",
                        detail=bullet.text[:120],
                    )
                )
            elif not bullet.claim_refs and fid not in verified_fact_ids:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="claim",
                        message=f"Bullet #{idx} references fact '{fid}' with no verified claims",
                        detail=bullet.text[:120],
                    )
                )

    for cid in bundle.metadata.claim_refs_used:
        entry = claims_by_id.get(cid)
        if entry is None:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="claim",
                    message=f"Metadata references unknown claim_ref '{cid}'",
                )
            )
        elif not entry[0].verified:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="claim",
                    message=f"Metadata references unverified claim '{cid}'",
                )
            )

    for fid in bundle.metadata.fact_ids_used:
        if fid not in facts_by_id:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="claim",
                    message=f"Metadata references unknown fact_id '{fid}'",
                )
            )

    return issues


def _supporting_texts_for_bullet(
    bullet: TailoredBullet,
    facts_by_id: dict[str, FactItem],
    claims_by_id: dict[str, tuple[FactClaim, FactItem]],
) -> list[str]:
    """Return verified claim texts (and dates) referenced by *bullet*."""
    texts: list[str] = []
    for cid in bullet.claim_refs:
        entry = claims_by_id.get(cid)
        if entry and entry[0].verified:
            texts.append(entry[0].text)
            if entry[1].dates:
                texts.append(entry[1].dates)
    for fid in bullet.fact_ids:
        fact = facts_by_id.get(fid)
        if fact:
            if fact.dates:
                texts.append(fact.dates)
            for claim in fact.claims:
                if claim.verified:
                    texts.append(claim.text)
    return texts


def _check_metrics(
    bundle: TailoredDocumentBundle,
    facts_by_id: dict[str, FactItem],
    claims_by_id: dict[str, tuple[FactClaim, FactItem]],
    verified_fact_ids: set[str],
    profile: ProfileDocument | None,
    answer_memory: AnswerMemoryDocument | None = None,
) -> list[VerificationIssue]:
    """Ensure all metrics/percentages/currencies trace to verified claims or profile."""
    issues: list[VerificationIssue] = []
    phone = profile.personal.phone if profile else ""

    all_verified_texts: list[str] = []
    for fact in facts_by_id.values():
        if fact.id in verified_fact_ids and fact.dates:
            all_verified_texts.append(fact.dates)
        for claim in fact.claims:
            if claim.verified:
                all_verified_texts.append(claim.text)

    global_allowed = _collect_allowed_metric_keys(
        all_verified_texts, profile=profile, answer_memory=answer_memory
    )

    # 1. Bullet-level strict metric grounding
    for idx, bullet in enumerate(bundle.bullets, start=1):
        bullet_metrics = _extract_metrics(bullet.text, extra_phone=phone)
        if not bullet_metrics:
            continue
        supporting_texts = _supporting_texts_for_bullet(bullet, facts_by_id, claims_by_id)
        if not supporting_texts:
            # Already flagged by claim reference check if refs are missing/unverified,
            # but still record metric grounding failure for unbacked numbers.
            for _, display in bullet_metrics:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="metric",
                        message=f"Unsupported metric '{display}' in bullet #{idx}",
                        detail="No verified supporting claims referenced by bullet",
                    )
                )
            continue
        bullet_allowed = _collect_allowed_metric_keys(supporting_texts, profile=profile)
        for key, display in bullet_metrics:
            if key not in bullet_allowed:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="metric",
                        message=f"Invented or unbacked metric '{display}' in bullet #{idx}",
                        detail=bullet.text[:120],
                    )
                )

    # 2. Resume & cover-letter level metric grounding
    for doc_label, doc_text in (
        ("resume", bundle.resume_markdown),
        ("cover letter", bundle.cover_letter_text),
    ):
        if not doc_text.strip():
            continue
        # Remove explicit GPA mentions if matching profile.education.gpa
        scan_text = doc_text
        if profile and profile.education.gpa:
            scan_text = _GPA_RE.sub(
                lambda m: " " if m.group(1) == profile.education.gpa.split("/")[0].strip() else m.group(0),
                scan_text,
            )
        doc_metrics = _extract_metrics(scan_text, extra_phone=phone)
        reported: set[str] = set()
        for key, display in doc_metrics:
            if key not in global_allowed and key not in reported:
                reported.add(key)
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="metric",
                        message=f"Unverified metric '{display}' in {doc_label}",
                        detail="Metric does not trace to any verified claim or profile entry",
                    )
                )

    return issues


def _check_technologies(
    bundle: TailoredDocumentBundle,
    facts_by_id: dict[str, FactItem],
    verified_fact_ids: set[str],
    extra_verified_techs: Iterable[str] = (),
) -> list[VerificationIssue]:
    """Ensure technologies in resume/skills/bullets exist in verified fact bank."""
    issues: list[VerificationIssue] = []
    verified_techs: set[str] = {_normalize_tech(t) for t in extra_verified_techs if t}

    for fact in facts_by_id.values():
        if fact.id in verified_fact_ids:
            for tech in fact.technologies:
                if tech.strip():
                    verified_techs.add(_normalize_tech(tech))
                    verified_techs.update(_extract_technologies(tech, strict_prose=False))
        for claim in fact.claims:
            if claim.verified:
                for tech in _extract_technologies(claim.text, strict_prose=False):
                    verified_techs.add(tech)

    # 1. Explicit technologies_used on TailoredBullet
    flagged_bullet_techs: set[tuple[int, str]] = set()
    for idx, bullet in enumerate(bundle.bullets, start=1):
        for raw_tech in bullet.technologies_used:
            norm = _normalize_tech(raw_tech)
            if norm and norm not in verified_techs and (idx, norm) not in flagged_bullet_techs:
                flagged_bullet_techs.add((idx, norm))
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="technology",
                        message=f"Unverified technology '{raw_tech}' in bullet #{idx}",
                        detail="Technology not found in verified fact bank technologies or claims",
                    )
                )

    # 2. Technologies mentioned in Skills section vs general prose
    sections = _split_markdown_sections(bundle.resume_markdown)
    skills_text = _find_section_text(sections, ("skill", "technolog", "stack", "tool"))

    mentioned_techs: set[str] = set()
    if skills_text:
        mentioned_techs.update(_extract_technologies(skills_text, strict_prose=False))
    mentioned_techs.update(_extract_technologies(bundle.resume_markdown, strict_prose=True))
    if bundle.cover_letter_text.strip():
        mentioned_techs.update(_extract_technologies(bundle.cover_letter_text, strict_prose=True))

    for tech in sorted(mentioned_techs):
        if tech not in verified_techs:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="technology",
                    message=f"Invented or unverified technology '{tech}' in application documents",
                    detail="Technology is absent from verified fact bank entries and claims",
                )
            )

    return issues


def _extract_degree_info(text: str) -> tuple[set[str], set[str]]:
    """Return (degree_levels, raw_degree_tokens) found in *text*."""
    lowered = text.lower()
    levels: set[str] = set()
    tokens: set[str] = set()
    for level, patterns in _DEGREE_LEVELS:
        for pat in patterns:
            if re.search(rf"(?<![a-z]){re.escape(pat)}(?![a-z])", lowered):
                levels.add(level)
                tokens.add(pat.replace(".", ""))
    return levels, tokens


def _check_education_consistency(
    bundle: TailoredDocumentBundle,
    profile: ProfileDocument | None,
    answer_memory: AnswerMemoryDocument | None,
) -> list[VerificationIssue]:
    """Check graduation year and degree consistency across profile, docs, and answer memory."""
    issues: list[VerificationIssue] = []

    profile_grad_year = ""
    if profile and profile.education.graduation_year:
        m = _YEAR_RE.search(profile.education.graduation_year)
        if m:
            profile_grad_year = m.group(1)

    sections = _split_markdown_sections(bundle.resume_markdown)
    edu_section = _find_section_text(sections, ("education", "academic"))

    # Collect graduation years from resume education section and explicit phrases
    resume_grad_years: set[str] = set()
    if edu_section:
        edu_lines = [ln for ln in edu_section.splitlines() if ln.strip()]
        primary_edu = "\n".join(
            ln for ln in edu_lines if not re.search(r"\b(?:exchange|visiting|study abroad)\b", ln, re.I)
        )
        scan_edu = primary_edu or edu_section
        for m in _GRAD_PHRASE_RE.finditer(scan_edu):
            resume_grad_years.add(m.group(1))
        for m in _DATE_RANGE_RE.finditer(scan_edu):
            end_tok = m.group(1)
            if _YEAR_RE.fullmatch(end_tok):
                resume_grad_years.add(end_tok)
        if not resume_grad_years:
            for m in _YEAR_RE.finditer(scan_edu):
                resume_grad_years.add(m.group(1))
    for m in _GRAD_PHRASE_RE.finditer(bundle.resume_markdown):
        resume_grad_years.add(m.group(1))

    cover_grad_years: set[str] = {m.group(1) for m in _GRAD_PHRASE_RE.finditer(bundle.cover_letter_text)}

    if profile_grad_year:
        for yr in sorted(resume_grad_years):
            if yr != profile_grad_year:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="education",
                        message=f"Resume graduation year '{yr}' does not match profile '{profile_grad_year}'",
                    )
                )
        for yr in sorted(cover_grad_years):
            if yr != profile_grad_year:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="education",
                        message=f"Cover letter graduation year '{yr}' does not match profile '{profile_grad_year}'",
                    )
                )
    elif resume_grad_years and cover_grad_years and not (resume_grad_years & cover_grad_years):
        issues.append(
            VerificationIssue(
                severity="error",
                category="education",
                message=(
                    f"Graduation year mismatch between resume ({sorted(resume_grad_years)}) "
                    f"and cover letter ({sorted(cover_grad_years)})"
                ),
            )
        )

    # Check degree consistency between profile and resume education section
    if profile and profile.education.degree and edu_section:
        prof_levels, prof_tokens = _extract_degree_info(profile.education.degree)
        res_levels, res_tokens = _extract_degree_info(edu_section)
        if prof_levels and res_levels:
            if not (prof_levels & res_levels):
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="education",
                        message=(
                            f"Resume degree level {sorted(res_levels)} conflicts with "
                            f"profile degree '{profile.education.degree}'"
                        ),
                    )
                )
            elif prof_tokens and res_tokens and not (prof_tokens & res_tokens):
                # Same level (e.g. bachelor), check explicit conflicting BA vs BS/BTech
                if ("ba" in prof_tokens and "ba" not in res_tokens) or (
                    "ba" in res_tokens and "ba" not in prof_tokens
                ):
                    issues.append(
                        VerificationIssue(
                            severity="error",
                            category="education",
                            message=(
                                f"Resume degree conflicts with profile degree '{profile.education.degree}'"
                            ),
                        )
                    )

    # Check answer-memory graduation year against profile & resume
    if answer_memory:
        for entry in answer_memory.answers:
            if entry.status == "rejected" or entry.answer is None:
                continue
            is_grad = (
                "graduation" in entry.semantic_type.lower()
                or "graduation" in entry.question_id.lower()
                or "graduation" in entry.question.lower()
            )
            if not is_grad:
                continue
            m = _YEAR_RE.search(str(entry.answer))
            if not m:
                continue
            ans_year = m.group(1)
            if profile_grad_year and ans_year != profile_grad_year:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="education",
                        message=(
                            f"Answer memory '{entry.question_id}' graduation year '{ans_year}' "
                            f"does not match profile '{profile_grad_year}'"
                        ),
                    )
                )
            elif not profile_grad_year and resume_grad_years and ans_year not in resume_grad_years:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="education",
                        message=(
                            f"Answer memory '{entry.question_id}' graduation year '{ans_year}' "
                            f"conflicts with resume {sorted(resume_grad_years)}"
                        ),
                    )
                )

    return issues


def _normalize_work_auth(value: Any) -> str | None:
    """Normalize work authorization answer to 'yes', 'no', or None if indeterminate."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = str(value).strip()
    if not text:
        return None
    if _WORK_AUTH_NO_RE.search(text):
        return "no"
    if _WORK_AUTH_YES_RE.search(text):
        return "yes"
    return None


def _normalize_notice_period(value: Any) -> str | None:
    """Normalize notice period text to canonical string (e.g. '0 days', '30 days')."""
    text = str(value).strip()
    if not text:
        return None
    if _NOTICE_IMMEDIATE_RE.search(text):
        return "0 days"
    m = _NOTICE_DURATION_RE.search(text)
    if m:
        num = int(m.group(1))
        unit = m.group(2).lower().rstrip("s")
        if unit == "week":
            return f"{num * 7} days"
        if unit == "month":
            return f"{num * 30} days"
        return f"{num} days"
    return text.lower()


def _check_consistency_and_answer_memory(
    bundle: TailoredDocumentBundle,
    profile: ProfileDocument | None,
    answer_memory: AnswerMemoryDocument | None,
    proposed_answers: dict[str, Any] | list[Any] | None,
    extra_answer_refs: list[str],
) -> list[VerificationIssue]:
    """Check resume/cover-letter consistency and answer-memory references/values."""
    issues: list[VerificationIssue] = []

    # 1. Email consistency with profile
    if profile and profile.personal.email:
        expected_email = profile.personal.email.strip().lower()
        for label, doc_text in (
            ("resume", bundle.resume_markdown),
            ("cover letter", bundle.cover_letter_text),
        ):
            for found_email in _EMAIL_RE.findall(doc_text):
                if found_email.lower() != expected_email:
                    issues.append(
                        VerificationIssue(
                            severity="error",
                            category="consistency",
                            message=f"Email '{found_email}' in {label} does not match profile email",
                        )
                    )

    if not answer_memory:
        if extra_answer_refs or proposed_answers:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="consistency",
                    message="Answer references or proposed answers provided without answer_memory",
                )
            )
        return issues

    by_qid: dict[str, AnswerEntry] = {e.question_id: e for e in answer_memory.answers}
    by_semantic: dict[str, list[AnswerEntry]] = {}
    for entry in answer_memory.answers:
        if entry.status != "rejected" and entry.answer is not None:
            by_semantic.setdefault(entry.semantic_type.lower(), []).append(entry)

    # 2. Internal answer-memory semantic consistency (e.g. conflicting approved values)
    for sem_type, entries in by_semantic.items():
        if sem_type in ("work_authorization", "notice_period", "graduation_year") and len(entries) > 1:
            normalized_vals: set[str] = set()
            for e in entries:
                if sem_type == "work_authorization":
                    norm = _normalize_work_auth(e.answer) or str(e.answer).strip().lower()
                elif sem_type == "notice_period":
                    norm = _normalize_notice_period(e.answer) or str(e.answer).strip().lower()
                else:
                    norm = str(e.answer).strip().lower()
                normalized_vals.add(norm)
            if len(normalized_vals) > 1:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="consistency",
                        message=f"Conflicting answer-memory entries for '{sem_type}': {sorted(normalized_vals)}",
                    )
                )

    # 3. Validate explicit bundle answer_refs
    for ref in extra_answer_refs:
        if ref not in by_qid:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="consistency",
                    message=f"Invalid answer-memory reference '{ref}'",
                )
            )
        else:
            entry = by_qid[ref]
            if entry.status == "rejected" or entry.answer is None:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="consistency",
                        message=f"Answer-memory reference '{ref}' is {entry.status} or empty",
                    )
                )

    # 4. Validate proposed_answers against answer_memory
    if proposed_answers is not None:
        items_to_check: list[tuple[str, str, Any, str]] = []
        if isinstance(proposed_answers, dict):
            for key, val in proposed_answers.items():
                items_to_check.append((str(key), str(key).lower(), val, ""))
        elif isinstance(proposed_answers, list):
            for item in proposed_answers:
                if isinstance(item, FormAnswerDraft):
                    items_to_check.append(
                        (item.field_id, item.semantic_type.lower(), item.proposed_value, item.source)
                    )
                elif isinstance(item, dict):
                    qid = str(item.get("question_id") or item.get("field_id") or "")
                    sem = str(item.get("semantic_type") or qid).lower()
                    val = item.get("proposed_value") if "proposed_value" in item else item.get("answer")
                    if val is None and "value" in item:
                        val = item.get("value")
                    src = str(item.get("source") or "")
                    items_to_check.append((qid, sem, val, src))

        for qid, sem_type, val, source in items_to_check:
            # Check explicit source reference like "answer_memory:some_id"
            if source.startswith("answer_memory:"):
                ref_id = source.split(":", 1)[1].strip()
                if ref_id not in by_qid:
                    issues.append(
                        VerificationIssue(
                            severity="error",
                            category="consistency",
                            message=f"Invalid answer-memory source reference '{source}'",
                        )
                    )
                    continue
                entry = by_qid[ref_id]
                if entry.status == "rejected" or entry.answer is None:
                    issues.append(
                        VerificationIssue(
                            severity="error",
                            category="consistency",
                            message=f"Referenced answer-memory entry '{ref_id}' is not usable (status={entry.status})",
                        )
                    )
                    continue

            matched_entry = by_qid.get(qid)
            if matched_entry is None and sem_type not in by_semantic:
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="consistency",
                        message=f"Proposed answer '{qid or sem_type}' has no matching answer-memory entry",
                    )
                )
                continue

            ref_entries = [matched_entry] if matched_entry else by_semantic.get(sem_type, [])
            for ref_entry in ref_entries:
                if ref_entry.status == "rejected":
                    issues.append(
                        VerificationIssue(
                            severity="error",
                            category="consistency",
                            message=f"Proposed answer uses rejected answer-memory entry '{ref_entry.question_id}'",
                        )
                    )
                    continue
                if ref_entry.answer is None or val is None:
                    continue
                eff_sem = ref_entry.semantic_type.lower()
                if eff_sem == "work_authorization":
                    expected_auth = _normalize_work_auth(ref_entry.answer)
                    actual_auth = _normalize_work_auth(val)
                    if expected_auth and actual_auth and expected_auth != actual_auth:
                        issues.append(
                            VerificationIssue(
                                severity="error",
                                category="consistency",
                                message=(
                                    f"Work authorization mismatch for '{ref_entry.question_id}': "
                                    f"proposed '{val}' vs memory '{ref_entry.answer}'"
                                ),
                            )
                        )
                elif eff_sem == "notice_period":
                    expected_notice = _normalize_notice_period(ref_entry.answer)
                    actual_notice = _normalize_notice_period(val)
                    if expected_notice and actual_notice and expected_notice != actual_notice:
                        issues.append(
                            VerificationIssue(
                                severity="error",
                                category="consistency",
                                message=(
                                    f"Notice period mismatch for '{ref_entry.question_id}': "
                                    f"proposed '{val}' vs memory '{ref_entry.answer}'"
                                ),
                            )
                        )
                elif eff_sem == "graduation_year":
                    m_exp = _YEAR_RE.search(str(ref_entry.answer))
                    m_act = _YEAR_RE.search(str(val))
                    if m_exp and m_act and m_exp.group(1) != m_act.group(1):
                        issues.append(
                            VerificationIssue(
                                severity="error",
                                category="consistency",
                                message=(
                                    f"Graduation year mismatch for '{ref_entry.question_id}': "
                                    f"proposed '{val}' vs memory '{ref_entry.answer}'"
                                ),
                            )
                        )

    # 5. Cross-check cover letter / resume text against work_authorization & notice_period memory
    combined_docs = f"{bundle.resume_markdown}\n{bundle.cover_letter_text}".strip()
    if combined_docs:
        auth_entries = by_semantic.get("work_authorization", [])
        for auth_entry in auth_entries:
            mem_auth = _normalize_work_auth(auth_entry.answer)
            if mem_auth == "no" and _WORK_AUTH_YES_RE.search(combined_docs):
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="consistency",
                        message="Document claims work authorization without sponsorship, contradicting answer memory",
                    )
                )
            elif mem_auth == "yes" and re.search(
                r"\brequire(?:s)?\s+(?:visa\s+)?sponsorship\b", combined_docs, re.IGNORECASE
            ):
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="consistency",
                        message="Document states sponsorship is required, contradicting answer memory",
                    )
                )

        notice_entries = by_semantic.get("notice_period", [])
        for notice_entry in notice_entries:
            mem_notice = _normalize_notice_period(notice_entry.answer)
            if not mem_notice:
                continue
            if mem_notice != "0 days" and _NOTICE_IMMEDIATE_RE.search(combined_docs):
                issues.append(
                    VerificationIssue(
                        severity="error",
                        category="consistency",
                        message=(
                            f"Document claims immediate availability, contradicting answer memory notice period '{notice_entry.answer}'"
                        ),
                    )
                )
            else:
                for m in re.finditer(
                    r"(?:notice(?:\s+period)?\s+(?:of\s+)?|available\s+(?:in|after)\s+(?:a\s+)?)(\d+\s*(?:days?|weeks?|months?))|"
                    r"(\d+[-\s]*(?:days?|weeks?|months?))\s+notice(?:\s+period)?\b",
                    combined_docs,
                    re.IGNORECASE,
                ):
                    raw_duration = m.group(1) or m.group(2)
                    doc_notice = _normalize_notice_period(raw_duration)
                    if doc_notice and doc_notice != mem_notice:
                        issues.append(
                            VerificationIssue(
                                severity="error",
                                category="consistency",
                                message=(
                                    f"Document notice period '{raw_duration}' conflicts with answer memory '{notice_entry.answer}'"
                                ),
                            )
                        )

    return issues


# ---------------------------------------------------------------------------
# Optional LLM Verifier Runner
# ---------------------------------------------------------------------------


def _run_optional_llm_verifier(
    llm_verifier: OptionalLLMVerifier | LLMVerifyFn | None,
    llm_verify_fn: LLMVerifyFn | None,
    bundle: TailoredDocumentBundle,
    fact_bank: FactBankDocument,
    profile: ProfileDocument | None,
    answer_memory: AnswerMemoryDocument | None,
    ats_report: ATSExtractionReport | None,
) -> tuple[bool | None, list[VerificationIssue]]:
    """Invoke optional second-pass LLM verifier; never overrides deterministic failures."""
    verifier = llm_verifier or llm_verify_fn
    if verifier is None:
        return None, []

    untrusted_context = {
        "resume_markdown": wrap_untrusted_content("resume_markdown", bundle.resume_markdown).wrapped_text,
        "cover_letter_text": wrap_untrusted_content("cover_letter_text", bundle.cover_letter_text).wrapped_text,
    }
    if ats_report and ats_report.extracted_preview:
        untrusted_context["ats_preview"] = wrap_untrusted_content(
            "ats_pdf_preview", ats_report.extracted_preview
        ).wrapped_text

    raw_result: Any
    if isinstance(verifier, OptionalLLMVerifier) or hasattr(verifier, "verify"):
        raw_result = verifier.verify(  # type: ignore[union-attr]
            bundle,
            fact_bank,
            profile=profile,
            answer_memory=answer_memory,
            untrusted_context=untrusted_context,
        )
    elif callable(verifier):
        try:
            raw_result = verifier(
                bundle,
                fact_bank,
                profile=profile,
                answer_memory=answer_memory,
            )
        except TypeError:
            raw_result = verifier(bundle, fact_bank)
    else:
        raise TypeError(f"Unsupported llm_verifier type: {type(verifier).__name__}")

    extra_issues: list[VerificationIssue] = []
    if raw_result is None:
        return None, extra_issues
    if isinstance(raw_result, bool):
        if not raw_result:
            extra_issues.append(
                VerificationIssue(
                    severity="error",
                    category="consistency",
                    message="Optional LLM verifier flagged the application package",
                )
            )
        return raw_result, extra_issues
    if isinstance(raw_result, VerificationReport):
        extra_issues.extend(raw_result.issues)
        if not raw_result.passed and not any(i.severity == "error" for i in extra_issues):
            extra_issues.append(
                VerificationIssue(
                    severity="error",
                    category="consistency",
                    message="Optional LLM verifier reported failure",
                )
            )
        return raw_result.passed, extra_issues
    if isinstance(raw_result, tuple) and len(raw_result) == 2:
        ok, payload = raw_result
        if isinstance(payload, str) and payload.strip():
            extra_issues.append(
                VerificationIssue(
                    severity="error" if not ok else "warning",
                    category="consistency",
                    message=payload.strip(),
                )
            )
        elif isinstance(payload, list):
            for item in payload:
                if isinstance(item, VerificationIssue):
                    extra_issues.append(item)
                else:
                    extra_issues.append(
                        VerificationIssue(
                            severity="error" if not ok else "warning",
                            category="consistency",
                            message=str(item),
                        )
                    )
        return bool(ok), extra_issues
    if isinstance(raw_result, dict):
        ok = bool(raw_result.get("passed", True))
        for item in raw_result.get("issues") or []:
            if isinstance(item, VerificationIssue):
                extra_issues.append(item)
            elif isinstance(item, dict):
                extra_issues.append(VerificationIssue.model_validate(item))
            else:
                extra_issues.append(
                    VerificationIssue(
                        severity="error" if not ok else "warning",
                        category="consistency",
                        message=str(item),
                    )
                )
        return ok, extra_issues

    raise TypeError(f"Unsupported LLM verifier return type: {type(raw_result).__name__}")


# ---------------------------------------------------------------------------
# Public Entry Point
# ---------------------------------------------------------------------------


def verify_application_package(
    bundle: TailoredDocumentBundle | dict[str, Any],
    fact_bank: FactBankDocument | dict[str, Any] | Any,
    profile: ProfileDocument | dict[str, Any] | None = None,
    answer_memory: AnswerMemoryDocument | dict[str, Any] | list[Any] | None = None,
    *,
    proposed_answers: dict[str, Any] | list[Any] | None = None,
    pdf_bytes_or_path: PDFInput | None = None,
    cover_letter_pdf: PDFInput | None = None,
    extra_verified_technologies: Iterable[str] = (),
    llm_verifier: OptionalLLMVerifier | LLMVerifyFn | None = None,
    llm_verify_fn: LLMVerifyFn | None = None,
) -> VerificationReport:
    """Deterministically verify a tailored application package against the fact bank.

    Runs 100% offline with zero external LLM API keys. An optional second-pass LLM
    verifier may flag additional issues, but can never override a deterministic failure.
    """
    coerced_bundle, extra_answer_refs = _coerce_bundle(bundle)
    coerced_fact_bank, explicit_verified_fact_ids, fb_extra_techs = _coerce_fact_bank(fact_bank)
    coerced_profile = _coerce_profile(profile)
    coerced_memory = _coerce_answer_memory(answer_memory)

    facts_by_id, claims_by_id, verified_fact_ids = _index_fact_bank(
        coerced_fact_bank, explicit_verified_fact_ids
    )

    issues: list[VerificationIssue] = []
    issues.extend(
        _check_claim_references(coerced_bundle, facts_by_id, claims_by_id, verified_fact_ids)
    )
    issues.extend(
        _check_metrics(
            coerced_bundle,
            facts_by_id,
            claims_by_id,
            verified_fact_ids,
            coerced_profile,
            coerced_memory,
        )
    )
    issues.extend(
        _check_technologies(
            coerced_bundle,
            facts_by_id,
            verified_fact_ids,
            extra_verified_techs=[*fb_extra_techs, *extra_verified_technologies],
        )
    )
    issues.extend(_check_education_consistency(coerced_bundle, coerced_profile, coerced_memory))
    issues.extend(
        _check_consistency_and_answer_memory(
            coerced_bundle,
            coerced_profile,
            coerced_memory,
            proposed_answers,
            extra_answer_refs,
        )
    )

    ats_report: ATSExtractionReport | None = None
    if pdf_bytes_or_path is not None:
        ats_report = validate_pdf_ats_readability(pdf_bytes_or_path)
        if not ats_report.readable:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="ats_pdf",
                    message="Resume PDF failed ATS readability validation",
                    detail="; ".join(ats_report.warnings),
                )
            )
        elif ats_report.warnings:
            issues.append(
                VerificationIssue(
                    severity="warning",
                    category="ats_pdf",
                    message="Resume PDF ATS readability warning",
                    detail="; ".join(ats_report.warnings),
                )
            )

    if cover_letter_pdf is not None:
        cl_ats = validate_pdf_ats_readability(cover_letter_pdf)
        if not cl_ats.readable:
            issues.append(
                VerificationIssue(
                    severity="error",
                    category="ats_pdf",
                    message="Cover letter PDF failed ATS readability validation",
                    detail="; ".join(cl_ats.warnings),
                )
            )

    issues.extend(
        validate_resume_format(coerced_bundle.resume_markdown, ats_report=ats_report)
    )
    issues.extend(validate_typography_and_dates(coerced_bundle.resume_markdown, doc_label="Resume"))
    issues.extend(lint_human_voice(coerced_bundle.resume_markdown, doc_type="resume"))
    issues.extend(validate_cover_letter_format(coerced_bundle.cover_letter_text))
    issues.extend(validate_typography_and_dates(coerced_bundle.cover_letter_text, doc_label="Cover letter"))
    issues.extend(lint_human_voice(coerced_bundle.cover_letter_text, doc_type="cover_letter"))

    deterministic_passed = not any(issue.severity == "error" for issue in issues)

    llm_ok, llm_issues = _run_optional_llm_verifier(
        llm_verifier,
        llm_verify_fn,
        coerced_bundle,
        coerced_fact_bank,
        coerced_profile,
        coerced_memory,
        ats_report,
    )
    issues.extend(llm_issues)

    # Second-pass LLM pass can NEVER override a deterministic failure.
    passed = deterministic_passed and (llm_ok is not False)

    error_count = sum(1 for i in issues if i.severity == "error")
    warning_count = sum(1 for i in issues if i.severity == "warning")
    summary = (
        f"Verification {'PASSED' if passed else 'FAILED'} "
        f"(deterministic={'passed' if deterministic_passed else 'failed'}, "
        f"errors={error_count}, warnings={warning_count})"
    )

    return VerificationReport(
        passed=passed,
        deterministic_passed=deterministic_passed,
        llm_verifier_passed=llm_ok,
        issues=issues,
        ats_report=ats_report,
        summary=summary,
    )
