"""Company research with strict source-tier provenance and prompt-injection isolation."""

from __future__ import annotations

import html
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlparse

import requests

from core.contracts import (
    CompanyResearchReport,
    ReferralSuggestion,
    ResearchClaim,
    SourceTier,
)
from core.security_guard import detect_prompt_injection, wrap_untrusted_content

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 8.0
_USER_AGENT = "ApplyForge-CLI/2.4 (+company-research)"
_OFFICIAL_PATHS: tuple[str, ...] = ("/about", "/careers", "/")

_EMPLOYEE_OPINION_DOMAINS: frozenset[str] = frozenset({
    "glassdoor.com",
    "glassdoor.co.in",
    "ambitionbox.com",
    "teamblind.com",
    "blind.com",
    "reddit.com",
    "old.reddit.com",
    "levels.fyi",
    "indeed.com",
    "comparably.com",
    "kununu.com",
    "quora.com",
    "fishbowlapp.com",
    "news.ycombinator.com",
})

_EMPLOYEE_OPINION_KEYWORDS: frozenset[str] = frozenset({
    "glassdoor",
    "reddit",
    "teamblind",
    "blind",
    "ambitionbox",
    "forum",
    "fishbowl",
    "levels.fyi",
})

_INDEPENDENT_NEWS_DOMAINS: frozenset[str] = frozenset({
    "reuters.com",
    "bloomberg.com",
    "techcrunch.com",
    "wired.com",
    "theverge.com",
    "arstechnica.com",
    "cnbc.com",
    "forbes.com",
    "ft.com",
    "wsj.com",
    "nytimes.com",
    "bbc.com",
    "bbc.co.uk",
    "apnews.com",
    "businessinsider.com",
    "venturebeat.com",
    "zdnet.com",
    "theregister.com",
    "economist.com",
    "sec.gov",
    "wikipedia.org",
    "crunchbase.com",
    "inc42.com",
    "yourstory.com",
    "livemint.com",
    "moneycontrol.com",
})

_INDEPENDENT_KEYWORDS: frozenset[str] = frozenset({
    "reuters",
    "bloomberg",
    "techcrunch",
    "wikipedia",
    "sec.gov",
    "forbes",
    "cnbc",
    "apnews",
    "news",
})

_SCAM_KEYWORDS: tuple[str, ...] = (
    "registration fee",
    "training fee",
    "security deposit",
    "wire transfer",
    "crypto payment",
    "telegram interview",
    "whatsapp interview only",
)

_PRODUCT_MARKERS: tuple[str, ...] = (
    "product",
    "platform",
    "api",
    "sdk",
    "cloud",
    "engine",
    "suite",
    "software",
    "service",
    "marketplace",
    "payments",
    "database",
)

_CULTURE_MARKERS: tuple[str, ...] = (
    "engineering",
    "culture",
    "open source",
    "remote",
    "hybrid",
    "architecture",
    "distributed",
    "reliability",
    "mentorship",
    "autonomy",
    "ownership",
    "collaboration",
)

_SCRIPT_STYLE_RE = re.compile(
    r"<(?:script|style|noscript|nav|header|footer)\b[^>]*>.*?</(?:script|style|noscript|nav|header|footer)>",
    re.I | re.S,
)
_BLOCK_TAG_RE = re.compile(r"</?(?:p|div|li|br|h[1-6]|tr|section|article)\b[^>]*>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_NAV_CHROME_RE = re.compile(
    r"(?:^skip to (?:main )?content$|^toggle navigation$|\bprivacy policy\b|\bterms of service\b"
    r"|\bcookie (?:policy|settings)\b|\ball rights reserved\b|\b\d+\s+of\s+\d+\b)",
    re.I,
)


def _normalize_domain(domain_or_url: str) -> str:
    raw = (domain_or_url or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        host = urlparse(raw).hostname or ""
    else:
        host = raw.split("/")[0].split(":")[0]
    return host.removeprefix("www.")


def _host_matches(host: str, domains: frozenset[str]) -> bool:
    if not host:
        return False
    return any(host == dom or host.endswith(f".{dom}") for dom in domains)


def classify_source_tier(source: str, official_domain: str = "") -> SourceTier:
    """Classify a source URL or identifier into a strict provenance SourceTier."""
    raw = (source or "").strip()
    if not raw:
        return SourceTier.UNVERIFIED

    norm_official = _normalize_domain(official_domain)
    lower = raw.lower()

    host = ""
    if "://" in lower:
        host = (urlparse(lower).hostname or "").removeprefix("www.")
    elif "." in lower.split("/")[0] and " " not in lower.split("/")[0]:
        host = (urlparse(f"https://{lower}").hostname or "").removeprefix("www.")

    if norm_official and host and (host == norm_official or host.endswith(f".{norm_official}")):
        return SourceTier.OFFICIAL

    if _host_matches(host, _EMPLOYEE_OPINION_DOMAINS):
        return SourceTier.EMPLOYEE_OPINION
    if any(tok in lower for tok in _EMPLOYEE_OPINION_KEYWORDS):
        return SourceTier.EMPLOYEE_OPINION

    if _host_matches(host, _INDEPENDENT_NEWS_DOMAINS):
        return SourceTier.INDEPENDENT
    if lower.startswith("news:") or any(
        lower == kw or lower.startswith(f"{kw}:") or f"/{kw}" in lower
        for kw in _INDEPENDENT_KEYWORDS
    ):
        return SourceTier.INDEPENDENT

    return SourceTier.UNVERIFIED


def _strip_html_to_lines(raw_content: str) -> list[str]:
    """Strip HTML tags and extract clean non-empty text lines."""
    if not raw_content:
        return []
    text = _SCRIPT_STYLE_RE.sub("\n", raw_content)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines: list[str] = []
    for raw_line in text.splitlines():
        cleaned = " ".join(raw_line.split()).strip()
        if len(cleaned) >= 20 and not _NAV_CHROME_RE.search(cleaned):
            lines.append(cleaned)
    return lines


def _normalize_pages(
    fetched_pages: Sequence[Mapping[str, Any]] | Mapping[str, str] | None,
) -> list[tuple[str, str]]:
    """Normalize dict or list page inputs into (source, content) pairs."""
    if not fetched_pages:
        return []
    if isinstance(fetched_pages, Mapping):
        return [(str(src), str(body or "")) for src, body in fetched_pages.items()]
    pages: list[tuple[str, str]] = []
    for item in fetched_pages:
        source = str(item.get("url") or item.get("source") or "").strip()
        body = str(item.get("content") or item.get("text") or item.get("html") or "")
        pages.append((source, body))
    return pages


def fetch_official_pages(
    official_domain: str,
    timeout: float = _DEFAULT_TIMEOUT,
    paths: tuple[str, ...] = _OFFICIAL_PATHS,
) -> list[dict[str, str]]:
    """Fetch official company about/careers pages with bounded timeout."""
    domain = _normalize_domain(official_domain)
    if not domain:
        return []

    pages: list[dict[str, str]] = []
    headers = {"User-Agent": _USER_AGENT}
    for path in paths:
        url = f"https://{domain}{path}"
        try:
            resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
            if resp.status_code == 200 and resp.text:
                pages.append({"url": resp.url or url, "content": resp.text})
        except requests.RequestException as exc:
            logger.debug("Official page fetch skipped for %s: %s", url, exc)
    return pages


def _build_referral_suggestions(company: str, target_role: str = "") -> list[ReferralSuggestion]:
    """Generate human-reviewed referral outreach drafts (never auto-sent)."""
    role_phrase = f" for the {target_role} role" if target_role else ""
    return [
        ReferralSuggestion(
            role_or_title=f"Engineering Manager / Hiring Manager at {company}",
            relevance="Closest decision-maker for technical team fit and role priorities.",
            source="research_template",
            draft_message=(
                f"Hi <Name>, I noticed {company}'s work{role_phrase} and wanted to connect. "
                f"I have relevant engineering experience and would appreciate any brief perspective "
                f"on the team's priorities before applying."
            ),
            auto_send=False,
        ),
        ReferralSuggestion(
            role_or_title=f"Senior Software Engineer at {company}",
            relevance="Peer engineer who can share day-to-day stack and culture context.",
            source="research_template",
            draft_message=(
                f"Hi <Name>, I'm exploring opportunities at {company}{role_phrase}. "
                f"If you have a moment, I'd love to hear what you enjoy most about the engineering culture."
            ),
            auto_send=False,
        ),
    ]


def research_company(
    company: str,
    official_domain: str = "",
    fetched_pages: Sequence[Mapping[str, Any]] | Mapping[str, str] | None = None,
    *,
    fetch_online: bool = False,
    timeout: float = _DEFAULT_TIMEOUT,
    target_role: str = "",
) -> CompanyResearchReport:
    """Build a provenance-labeled CompanyResearchReport from fetched company pages."""
    clean_company = " ".join((company or "").split()).strip() or "Unknown Company"
    norm_domain = _normalize_domain(official_domain)

    pages = _normalize_pages(fetched_pages)
    if not pages and fetch_online and norm_domain:
        pages = _normalize_pages(fetch_official_pages(norm_domain, timeout=timeout))

    claims: list[ResearchClaim] = []
    products: list[str] = []
    culture: list[str] = []
    scam_signals: list[str] = []
    injection_detected = False

    seen_claims: set[str] = set()

    for source, raw_body in pages:
        isolated = wrap_untrusted_content(source or "external", raw_body)
        if isolated.injection_detected:
            injection_detected = True

        tier = classify_source_tier(source, norm_domain)
        page_claims = 0

        for line in _strip_html_to_lines(raw_body):
            if detect_prompt_injection(line):
                injection_detected = True
                continue

            lower = line.lower()
            for kw in _SCAM_KEYWORDS:
                if kw in lower and kw not in scam_signals:
                    scam_signals.append(kw)

            norm_key = lower[:140]
            if norm_key not in seen_claims and page_claims < 5 and len(claims) < 20:
                seen_claims.add(norm_key)
                claims.append(
                    ResearchClaim(
                        claim=line[:400],
                        source=source,
                        source_tier=tier,
                        verified=(tier == SourceTier.OFFICIAL),
                    )
                )
                page_claims += 1

            if tier in (SourceTier.OFFICIAL, SourceTier.INDEPENDENT):
                if any(m in lower for m in _PRODUCT_MARKERS) and line[:200] not in products and len(products) < 6:
                    products.append(line[:200])
                if any(m in lower for m in _CULTURE_MARKERS) and line[:200] not in culture and len(culture) < 6:
                    culture.append(line[:200])

    return CompanyResearchReport(
        company=clean_company,
        official_domain=norm_domain,
        claims=claims,
        products=products,
        engineering_culture=culture,
        referral_suggestions=_build_referral_suggestions(clean_company, target_role=target_role),
        scam_signals=scam_signals,
        injection_detected=injection_detected,
    )
