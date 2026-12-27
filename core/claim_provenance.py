"""Bullet-to-claim provenance mapping, validation, and reproducible bundle building."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from core.approval import sha256_bytes, sha256_text
from core.contracts import (
    DocumentBuildMetadata,
    TailoredBullet,
    TailoredDocumentBundle,
)
from core.fact_bank import FactBank, is_claim_approved
from core.package_builder import render_latex_package
from core.schemas import FactClaim, FactItem
from core.security_guard import assert_no_forbidden_secrets

_DEFAULT_TECHNOLOGIES: tuple[str, ...] = (
    "Python",
    "TypeScript",
    "JavaScript",
    "Java",
    "Go",
    "Golang",
    "Rust",
    "C++",
    "C#",
    "SQL",
    "PostgreSQL",
    "MySQL",
    "SQLite",
    "Redis",
    "MongoDB",
    "Docker",
    "Kubernetes",
    "FastAPI",
    "Flask",
    "Django",
    "Spring Boot",
    "React",
    "Next.js",
    "Node.js",
    "AWS",
    "GCP",
    "Azure",
    "Terraform",
    "Kafka",
    "RabbitMQ",
    "GraphQL",
    "gRPC",
    "Git",
    "Linux",
    "PyTorch",
    "TensorFlow",
    "scikit-learn",
    "Pandas",
    "NumPy",
    "Playwright",
    "pytest",
    "CI/CD",
    "HTML",
    "CSS",
    "Tailwind CSS",
    "LaTeX",
    ".NET",
    "Ruby",
    "PHP",
    "Swift",
    "Kotlin",
    "Scala",
    "Spark",
    "Airflow",
    "Prometheus",
    "Grafana",
    "Elasticsearch",
    "Nginx",
)

# Short or ambiguous English words that must match case-sensitively unless explicitly listed.
_CASE_SENSITIVE_TECHS: frozenset[str] = frozenset({"Go", "C", "R", "Swift", "Spark"})

_METRIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Currency amounts e.g. $1.2M, $50,000, €200k
    re.compile(r"[$€£₹]\s*\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[kKmMbBtT]\+?)?"),
    # Percentages e.g. 40%, 99.95%
    re.compile(r"\b\d+(?:\.\d+)?%"),
    # Multipliers e.g. 2x, 10x, 3.5x
    re.compile(r"\b\d+(?:\.\d+)?[xX]\b"),
    # Numbers with scale suffixes or + e.g. 100K+, 1.5M, 10,000+
    re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[kKmMbB]\+?|\+)"),
    # Numbers paired with explicit latency, storage, throughput, or count units
    re.compile(
        r"\b\d+(?:,\d{3})*(?:\.\d+)?\s*"
        r"(?:ms|us|ns|sec|secs|seconds|min|mins|minutes|hr|hrs|hours|"
        r"days|weeks|months|years|rps|qps|tps|req/s|kb|mb|gb|tb|pb|"
        r"users|customers|requests|endpoints|services|microservices|"
        r"engineers|teams|pipelines|tests)\b",
        re.IGNORECASE,
    ),
)

_URL_OR_EMAIL_RE = re.compile(
    r"https?://\S+|\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_WORD_RE = re.compile(r"[a-z0-9]+")


class ProvenanceError(ValueError):
    """Raised when tailored bullets or documents lack valid approved provenance."""


class ProvenanceValidationResult(BaseModel):
    """Structured outcome of validating tailored bullets against a FactBank."""

    valid: bool
    errors: list[str] = Field(default_factory=list)
    fact_ids_used: list[str] = Field(default_factory=list)
    claim_refs_used: list[str] = Field(default_factory=list)
    technologies_used: list[str] = Field(default_factory=list)
    metrics_used: list[str] = Field(default_factory=list)


def _dedupe_preserve_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _build_tech_pattern(term: str, *, case_sensitive: bool) -> re.Pattern[str]:
    escaped = re.escape(term)
    prefix = r"(?<![A-Za-z0-9_.])" if term.startswith(".") else r"(?<![A-Za-z0-9_])"
    suffix = r"(?![A-Za-z0-9_+#])"
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(f"{prefix}{escaped}{suffix}", flags)


def extract_claimed_technologies(
    text: str,
    known_technologies: Iterable[str] | None = None,
) -> list[str]:
    """Extract technology names mentioned in *text* in order of first appearance."""
    if not text or not text.strip():
        return []

    canonical_by_key: dict[str, str] = {}
    for tech in known_technologies or ():
        cleaned = tech.strip()
        if cleaned and cleaned.casefold() not in canonical_by_key:
            canonical_by_key[cleaned.casefold()] = cleaned
    for tech in _DEFAULT_TECHNOLOGIES:
        if tech.casefold() not in canonical_by_key:
            canonical_by_key[tech.casefold()] = tech

    hits: list[tuple[int, str]] = []
    seen_keys: set[str] = set()
    for key, canonical in canonical_by_key.items():
        case_sensitive = canonical in _CASE_SENSITIVE_TECHS
        pat = _build_tech_pattern(canonical, case_sensitive=case_sensitive)
        m = pat.search(text)
        if m and key not in seen_keys:
            seen_keys.add(key)
            hits.append((m.start(), canonical))

    hits.sort(key=lambda pair: (pair[0], pair[1].casefold()))
    return [name for _, name in hits]


def extract_claimed_metrics(text: str) -> list[str]:
    """Extract quantitative metrics (%, x, $, scaled counts, durations/units) from *text*."""
    if not text or not text.strip():
        return []

    matches: list[tuple[int, int, str]] = []
    for pat in _METRIC_PATTERNS:
        for m in pat.finditer(text):
            raw = " ".join(m.group(0).split())
            matches.append((m.start(), m.end(), raw))

    # Sort by start ascending, longer span first to suppress overlapping sub-matches.
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    selected: list[str] = []
    seen_norm: set[str] = set()
    occupied_until = -1
    for start, end, raw in matches:
        if start < occupied_until:
            continue
        occupied_until = end
        norm = _normalize_metric(raw)
        if norm not in seen_norm:
            seen_norm.add(norm)
            selected.append(raw)
    return selected


def _normalize_metric(metric: str) -> str:
    return re.sub(r"\s+", "", metric.replace(",", "")).lower()


def _words(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def _match_approved_claims(bullet_text: str, fact_bank: FactBank) -> list[str]:
    """Conservatively match *bullet_text* to approved CLAIM_IDs when none were provided."""
    bullet_words = _words(bullet_text)
    if not bullet_words:
        return []

    scored: list[tuple[float, str]] = []
    for claim in fact_bank.get_approved_claims():
        claim_words = _words(claim.text)
        if not claim_words:
            continue
        if bullet_text.strip().lower() == claim.text.strip().lower():
            return [claim.id]
        overlap = len(bullet_words & claim_words)
        jaccard = overlap / len(bullet_words | claim_words)
        coverage = overlap / len(bullet_words)
        if jaccard >= 0.45 or coverage >= 0.65:
            scored.append((max(jaccard, coverage), claim.id))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [scored[0][1]] if scored else []


def attach_provenance(
    bullet: str | TailoredBullet,
    fact_bank: FactBank,
    *,
    claim_refs: Iterable[str] | None = None,
    fact_ids: Iterable[str] | None = None,
    technologies_used: Iterable[str] | None = None,
) -> TailoredBullet:
    """Attach FACT_IDs, CLAIM_IDs, and extracted technologies to a tailored bullet."""
    if isinstance(bullet, TailoredBullet):
        text = bullet.text
        merged_claims = _dedupe_preserve_order([*bullet.claim_refs, *(claim_refs or ())])
        merged_facts = _dedupe_preserve_order([*bullet.fact_ids, *(fact_ids or ())])
        explicit_techs = _dedupe_preserve_order([*bullet.technologies_used, *(technologies_used or ())])
    else:
        text = bullet
        merged_claims = _dedupe_preserve_order(claim_refs or ())
        merged_facts = _dedupe_preserve_order(fact_ids or ())
        explicit_techs = _dedupe_preserve_order(technologies_used or ())

    if not merged_claims and not merged_facts:
        merged_claims = _match_approved_claims(text, fact_bank)

    resolved_facts = list(merged_facts)
    for claim_id in merged_claims:
        parent_fact_id = fact_bank.get_claim_fact_id(claim_id)
        if parent_fact_id is not None and parent_fact_id not in resolved_facts:
            resolved_facts.append(parent_fact_id)

    extracted_techs = extract_claimed_technologies(
        text, known_technologies=fact_bank.all_technologies()
    )
    all_techs = _dedupe_preserve_order([*extracted_techs, *explicit_techs])

    return TailoredBullet(
        text=text,
        claim_refs=merged_claims,
        fact_ids=resolved_facts,
        technologies_used=all_techs,
    )


def _allowed_technologies_for_refs(
    facts: Iterable[FactItem],
    claims: Iterable[FactClaim],
    known_technologies: Iterable[str],
) -> set[str]:
    allowed: set[str] = set()
    for fact in facts:
        for tech in fact.technologies:
            if tech.strip():
                allowed.add(tech.strip().casefold())
    for claim in claims:
        for tech in extract_claimed_technologies(claim.text, known_technologies=known_technologies):
            allowed.add(tech.casefold())
    return allowed


def validate_bullet_provenance(bullet: TailoredBullet, fact_bank: FactBank) -> list[str]:
    """Validate one TailoredBullet against approved facts/claims in *fact_bank*."""
    errors: list[str] = []
    if not bullet.text.strip():
        errors.append("Bullet text cannot be empty")
        return errors

    if not bullet.claim_refs:
        errors.append(
            f"Bullet '{bullet.text[:60]}' has no claim_refs; every bullet must cite at least one approved CLAIM_ID"
        )
        return errors

    approved_claims: list[FactClaim] = []
    referenced_facts: dict[str, FactItem] = {}
    claim_parent_ids: dict[str, str] = {}

    for claim_id in bullet.claim_refs:
        claim = fact_bank.get_claim(claim_id)
        if claim is None:
            errors.append(f"Unknown CLAIM_ID '{claim_id}'")
            continue
        if not is_claim_approved(claim):
            errors.append(
                f"Unapproved CLAIM_ID '{claim_id}' (requires verified=True and non-empty evidence)"
            )
            continue
        approved_claims.append(claim)
        parent_fact = fact_bank.get_fact_for_claim(claim_id)
        if parent_fact is not None:
            referenced_facts[parent_fact.id] = parent_fact
            claim_parent_ids[claim_id] = parent_fact.id

    for fact_id in bullet.fact_ids:
        fact = fact_bank.get_fact(fact_id)
        if fact is None:
            errors.append(f"Unknown FACT_ID '{fact_id}'")
            continue
        if not fact_bank.is_fact_approved(fact_id):
            errors.append(f"Unapproved FACT_ID '{fact_id}'")
            continue
        if referenced_facts and fact_id not in referenced_facts:
            errors.append(
                f"FACT_ID '{fact_id}' does not match any referenced claim_refs"
            )
        referenced_facts.setdefault(fact_id, fact)

    if bullet.fact_ids:
        declared_facts = set(bullet.fact_ids)
        for claim_id, parent_id in claim_parent_ids.items():
            if parent_id not in declared_facts:
                errors.append(
                    f"CLAIM_ID '{claim_id}' belongs to FACT_ID '{parent_id}', which is missing from bullet.fact_ids"
                )

    if not approved_claims:
        return errors

    all_known_techs = fact_bank.all_technologies()
    allowed_tech_keys = _allowed_technologies_for_refs(
        referenced_facts.values(), approved_claims, all_known_techs
    )
    claimed_techs = _dedupe_preserve_order(
        [
            *extract_claimed_technologies(bullet.text, known_technologies=all_known_techs),
            *bullet.technologies_used,
        ]
    )
    for tech in claimed_techs:
        if tech.casefold() not in allowed_tech_keys:
            errors.append(
                f"Unapproved or invented technology '{tech}' not backed by referenced facts"
            )

    allowed_metrics = {
        _normalize_metric(metric)
        for claim in approved_claims
        for metric in extract_claimed_metrics(claim.text)
    }
    for metric in extract_claimed_metrics(bullet.text):
        if _normalize_metric(metric) not in allowed_metrics:
            errors.append(
                f"Unapproved or invented metric '{metric}' not backed by referenced claims"
            )

    return errors


def validate_provenance(
    bullets: Iterable[TailoredBullet],
    fact_bank: FactBank,
    *,
    raise_on_error: bool = False,
) -> ProvenanceValidationResult:
    """Validate all *bullets* against *fact_bank* and aggregate provenance summary."""
    bullet_list = list(bullets)
    errors: list[str] = []
    fact_ids: set[str] = set()
    claim_refs: set[str] = set()
    techs: list[str] = []
    metrics: list[str] = []

    known_techs = fact_bank.all_technologies()
    for bullet in bullet_list:
        bullet_errors = validate_bullet_provenance(bullet, fact_bank)
        errors.extend(bullet_errors)
        for cid in bullet.claim_refs:
            claim_refs.add(cid)
            parent_id = fact_bank.get_claim_fact_id(cid)
            if parent_id is not None:
                fact_ids.add(parent_id)
        for fid in bullet.fact_ids:
            fact_ids.add(fid)
        techs.extend(extract_claimed_technologies(bullet.text, known_technologies=known_techs))
        techs.extend(bullet.technologies_used)
        metrics.extend(extract_claimed_metrics(bullet.text))

    if raise_on_error and errors:
        raise ProvenanceError("; ".join(errors))

    return ProvenanceValidationResult(
        valid=not errors,
        errors=errors,
        fact_ids_used=sorted(fact_ids),
        claim_refs_used=sorted(claim_refs),
        technologies_used=_dedupe_preserve_order(techs),
        metrics_used=_dedupe_preserve_order(metrics),
    )


def build_document_metadata(
    *,
    bullets: Iterable[TailoredBullet],
    resume_markdown: str,
    cover_letter_text: str = "",
    template_name: str = "classic",
    provider: str = "cli_brain",
    model: str = "",
    resume_bytes: bytes | None = None,
    cover_letter_bytes: bytes | None = None,
) -> DocumentBuildMetadata:
    """Build deterministic DocumentBuildMetadata with sorted IDs and SHA-256 hashes."""
    fact_ids: set[str] = set()
    claim_refs: set[str] = set()
    for bullet in bullets:
        fact_ids.update(fid.strip() for fid in bullet.fact_ids if fid.strip())
        claim_refs.update(cid.strip() for cid in bullet.claim_refs if cid.strip())

    resume_sha = (
        sha256_bytes(resume_bytes)
        if resume_bytes is not None
        else sha256_text(resume_markdown)
    )
    if cover_letter_bytes is not None:
        cl_sha = sha256_bytes(cover_letter_bytes)
    elif cover_letter_text.strip():
        cl_sha = sha256_text(cover_letter_text)
    else:
        cl_sha = ""

    return DocumentBuildMetadata(
        fact_ids_used=sorted(fact_ids),
        claim_refs_used=sorted(claim_refs),
        template_name=template_name,
        resume_sha256=resume_sha,
        cover_letter_sha256=cl_sha,
        provider=provider,
        model=model,
    )


def _validate_document_surface(
    *,
    resume_markdown: str,
    cover_letter_text: str,
    fact_bank: FactBank,
    approved_claim_ids: set[str],
) -> None:
    """Ensure full document text introduces no unapproved technologies or metrics."""
    approved_facts = [fact for fact in fact_bank.facts if fact_bank.is_fact_approved(fact.id)]
    approved_claims = [
        claim
        for cid in approved_claim_ids
        if (claim := fact_bank.get_claim(cid)) is not None and is_claim_approved(claim)
    ]
    all_bank_claims = fact_bank.get_approved_claims()
    known_techs = fact_bank.all_technologies()

    allowed_techs = _allowed_technologies_for_refs(
        approved_facts, all_bank_claims, known_techs
    )
    allowed_metrics = {
        _normalize_metric(metric)
        for claim in approved_claims
        for metric in extract_claimed_metrics(claim.text)
    }

    combined = _URL_OR_EMAIL_RE.sub(" ", f"{resume_markdown}\n{cover_letter_text}")
    errors: list[str] = []
    for tech in extract_claimed_technologies(combined, known_technologies=known_techs):
        if tech.casefold() not in allowed_techs:
            errors.append(
                f"Document mentions unapproved technology '{tech}' outside approved fact bank"
            )
    for metric in extract_claimed_metrics(combined):
        if _normalize_metric(metric) not in allowed_metrics:
            errors.append(
                f"Document mentions unapproved metric '{metric}' outside referenced approved claims"
            )
    if errors:
        raise ProvenanceError("; ".join(errors))


def _resolve_bullet_fact_ids(
    bullets: Sequence[TailoredBullet], fact_bank: FactBank
) -> list[TailoredBullet]:
    resolved: list[TailoredBullet] = []
    for bullet in bullets:
        fids = list(bullet.fact_ids)
        for cid in bullet.claim_refs:
            pid = fact_bank.get_claim_fact_id(cid)
            if pid is not None and pid not in fids:
                fids.append(pid)
        resolved.append(
            TailoredBullet(
                text=bullet.text,
                claim_refs=_dedupe_preserve_order(bullet.claim_refs),
                fact_ids=_dedupe_preserve_order(fids),
                technologies_used=_dedupe_preserve_order(bullet.technologies_used),
            )
        )
    return resolved


def _prepare_verified_inputs(
    *,
    fact_bank: FactBank,
    resume_markdown: str,
    bullets: Sequence[TailoredBullet],
    cover_letter_text: str,
) -> list[TailoredBullet]:
    if not resume_markdown.strip():
        raise ProvenanceError("resume_markdown cannot be empty")
    if not bullets:
        raise ProvenanceError("At least one TailoredBullet with approved provenance is required")

    assert_no_forbidden_secrets(
        {"resume_markdown": resume_markdown, "cover_letter_text": cover_letter_text},
        context="verified_bundle",
    )

    normalized_bullets = _resolve_bullet_fact_ids(bullets, fact_bank)
    validation = validate_provenance(normalized_bullets, fact_bank, raise_on_error=True)
    _validate_document_surface(
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        fact_bank=fact_bank,
        approved_claim_ids=set(validation.claim_refs_used),
    )
    return normalized_bullets


def render_verified_package(
    *,
    fact_bank: FactBank,
    resume_markdown: str,
    bullets: Sequence[TailoredBullet],
    company: str,
    job_title: str,
    cover_letter_text: str = "",
    template_name: str = "classic",
    provider: str = "cli_brain",
    model: str = "",
    job_id: int | None = None,
    data_dir: Path | None = None,
) -> tuple[TailoredDocumentBundle, dict[str, Any]]:
    """Validate provenance, render LaTeX/PDF package, and return bundle + artifact paths."""
    normalized_bullets = _prepare_verified_inputs(
        fact_bank=fact_bank,
        resume_markdown=resume_markdown,
        bullets=bullets,
        cover_letter_text=cover_letter_text,
    )

    rendered = render_latex_package(
        company=company,
        job_title=job_title,
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        template=template_name,
        job_id=job_id,
        data_dir=data_dir,
    )
    resume_pdf_bytes = Path(rendered["resume_pdf_path"]).read_bytes()
    metadata = build_document_metadata(
        bullets=normalized_bullets,
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        template_name=template_name,
        provider=provider,
        model=model,
        resume_bytes=resume_pdf_bytes,
    )
    bundle = TailoredDocumentBundle(
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        bullets=normalized_bullets,
        metadata=metadata,
    )
    return bundle, rendered


def build_verified_bundle(
    *,
    fact_bank: FactBank,
    resume_markdown: str,
    bullets: Sequence[TailoredBullet],
    cover_letter_text: str = "",
    template_name: str = "classic",
    provider: str = "cli_brain",
    model: str = "",
    render: bool = False,
    company: str = "",
    job_title: str = "",
    job_id: int | None = None,
    data_dir: Path | None = None,
) -> TailoredDocumentBundle:
    """Validate provenance and build a TailoredDocumentBundle (optionally rendering LaTeX/PDF)."""
    if render:
        bundle, _ = render_verified_package(
            fact_bank=fact_bank,
            resume_markdown=resume_markdown,
            bullets=bullets,
            company=company or "Target Company",
            job_title=job_title or "Target Role",
            cover_letter_text=cover_letter_text,
            template_name=template_name,
            provider=provider,
            model=model,
            job_id=job_id,
            data_dir=data_dir,
        )
        return bundle

    normalized_bullets = _prepare_verified_inputs(
        fact_bank=fact_bank,
        resume_markdown=resume_markdown,
        bullets=bullets,
        cover_letter_text=cover_letter_text,
    )
    metadata = build_document_metadata(
        bullets=normalized_bullets,
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        template_name=template_name,
        provider=provider,
        model=model,
    )
    return TailoredDocumentBundle(
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        bullets=normalized_bullets,
        metadata=metadata,
    )
