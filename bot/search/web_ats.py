"""Public Web ATS searcher & direct job URL fetcher.

Queries official unauthenticated public JSON board APIs for Greenhouse,
Lever, and Ashby company career pages, plus best-effort accessible URL import
without bypassing anti-bot or Cloudflare gates.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from typing import TYPE_CHECKING, Iterator
from urllib.parse import urlparse

import requests

from bot.search.base import BaseSearcher, RawJob

if TYPE_CHECKING:
    from config.settings import SearchCriteria

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 20
_USER_AGENT = "AutoApply-CLI/2.4 (+local-job-assistant)"


def _strip_html(text: str) -> str:
    """Convert HTML snippet to readable plain text."""
    unescaped = html.unescape(text or "")
    cleaned = re.sub(r"<(br|p|li|div|h[1-6])[^>]*>", "\n", unescaped, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    lines = [" ".join(ln.split()) for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse_ats_board_spec(spec: str) -> tuple[str, str] | None:
    """Parse a board spec into ``(ats_type, company_slug)``.

    Accepts forms like:
      - ``greenhouse:stripe`` / ``lever:netflix`` / ``ashby:linear``
      - ``https://boards.greenhouse.io/stripe``
      - ``https://job-boards.greenhouse.io/stripe``
      - ``https://jobs.lever.co/netflix``
      - ``https://jobs.ashbyhq.com/linear``
    """
    raw = (spec or "").strip()
    if not raw:
        return None

    for prefix in ("greenhouse:", "lever:", "ashby:"):
        if raw.lower().startswith(prefix):
            slug = raw[len(prefix):].strip().strip("/")
            return (prefix[:-1], slug) if slug else None

    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        return None

    if "greenhouse.io" in host:
        return ("greenhouse", parts[0])
    if "lever.co" in host:
        return ("lever", parts[0])
    if "ashbyhq.com" in host:
        return ("ashby", parts[0])
    return None


def _matches_criteria(title: str, location: str, criteria: SearchCriteria) -> bool:
    """Check whether a public ATS job roughly matches search titles/location."""
    title_l = title.lower()
    if criteria.job_titles:
        title_ok = False
        for wanted in criteria.job_titles:
            tokens = [t for t in wanted.lower().split() if len(t) > 2]
            if wanted.lower() in title_l or (tokens and all(t in title_l for t in tokens)):
                title_ok = True
                break
        if not title_ok:
            return False

    loc_l = location.lower()
    if getattr(criteria, "remote_only", False) and "remote" not in loc_l:
        return False

    if criteria.locations and not getattr(criteria, "remote_only", False):
        loc_ok = False
        for wanted_loc in criteria.locations:
            wl = wanted_loc.lower().strip()
            if not wl or wl in ("any", "all") or wl in loc_l or "remote" in loc_l:
                loc_ok = True
                break
        if not loc_ok:
            return False

    return True


def fetch_greenhouse_board(slug: str) -> list[RawJob]:
    """Fetch public postings from a Greenhouse job board."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = requests.get(url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
    resp.raise_for_status()
    jobs: list[RawJob] = []
    for item in resp.json().get("jobs", []):
        job_id = str(item.get("id", ""))
        loc = (item.get("location") or {}).get("name", "")
        desc = _strip_html(item.get("content", ""))
        apply_url = item.get("absolute_url") or f"https://boards.greenhouse.io/{slug}/jobs/{job_id}"
        jobs.append(
            RawJob(
                title=item.get("title", ""),
                company=slug.replace("-", " ").title(),
                location=loc,
                salary=None,
                description=desc or item.get("title", ""),
                apply_url=apply_url,
                platform="greenhouse",
                external_id=f"gh-{slug}-{job_id}",
                posted_at=item.get("updated_at"),
            )
        )
    return jobs


def fetch_lever_board(slug: str) -> list[RawJob]:
    """Fetch public postings from a Lever job board."""
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = requests.get(url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
    resp.raise_for_status()
    jobs: list[RawJob] = []
    for item in resp.json():
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("id", ""))
        cats = item.get("categories") or {}
        loc = cats.get("location", "")
        desc = _strip_html(item.get("description", "") or item.get("descriptionPlain", ""))
        apply_url = item.get("hostedUrl") or f"https://jobs.lever.co/{slug}/{job_id}"
        jobs.append(
            RawJob(
                title=item.get("text", ""),
                company=slug.replace("-", " ").title(),
                location=loc,
                salary=None,
                description=desc or item.get("text", ""),
                apply_url=apply_url,
                platform="lever",
                external_id=f"lever-{slug}-{job_id}",
                posted_at=str(item.get("createdAt")) if item.get("createdAt") else None,
            )
        )
    return jobs


def fetch_ashby_board(slug: str) -> list[RawJob]:
    """Fetch public postings from an Ashby job board."""
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp = requests.get(url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
    resp.raise_for_status()
    jobs: list[RawJob] = []
    for item in resp.json().get("jobs", []):
        job_id = str(item.get("id", ""))
        loc = item.get("location", "") or ("Remote" if item.get("isRemote") else "")
        desc = _strip_html(item.get("descriptionHtml", "") or item.get("descriptionPlain", ""))
        apply_url = item.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{job_id}"
        jobs.append(
            RawJob(
                title=item.get("title", ""),
                company=slug.replace("-", " ").title(),
                location=loc,
                salary=None,
                description=desc or item.get("title", ""),
                apply_url=apply_url,
                platform="ashby",
                external_id=f"ashby-{slug}-{job_id}",
                posted_at=item.get("publishedAt"),
            )
        )
    return jobs


def fetch_job_from_url(url: str) -> RawJob:
    """Fetch a single job posting from a public ATS or accessible career webpage.

    Raises RuntimeError if the page is gated by anti-bot/Cloudflare or unreachable.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]

    # Direct Greenhouse job URL: boards.greenhouse.io/{slug}/jobs/{id}
    if "greenhouse.io" in host and len(parts) >= 3 and parts[1] == "jobs":
        slug, job_id = parts[0], parts[2]
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}"
        resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        return RawJob(
            title=data.get("title", ""),
            company=slug.replace("-", " ").title(),
            location=(data.get("location") or {}).get("name", ""),
            salary=None,
            description=_strip_html(data.get("content", "")),
            apply_url=url,
            platform="greenhouse",
            external_id=f"gh-{slug}-{job_id}",
            posted_at=data.get("updated_at"),
        )

    # Direct Lever job URL: jobs.lever.co/{slug}/{id}
    if "lever.co" in host and len(parts) >= 2:
        slug, job_id = parts[0], parts[1]
        api_url = f"https://api.lever.co/v0/postings/{slug}/{job_id}"
        resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        return RawJob(
            title=data.get("text", ""),
            company=slug.replace("-", " ").title(),
            location=(data.get("categories") or {}).get("location", ""),
            salary=None,
            description=_strip_html(data.get("description", "") or data.get("descriptionPlain", "")),
            apply_url=url,
            platform="lever",
            external_id=f"lever-{slug}-{job_id}",
            posted_at=None,
        )

    # Generic accessible web page (no anti-bot bypass)
    resp = requests.get(url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
    if resp.status_code in (401, 403, 429):
        raise RuntimeError(
            f"Portal returned HTTP {resp.status_code} (login or verification gate). "
            "Open the URL in your normal browser and pass --jd-file to tailor documents."
        )
    resp.raise_for_status()
    body = resp.text
    lower = body.lower()
    if any(marker in lower for marker in ("cf-browser-verification", "just a moment...", "g-recaptcha", "turnstile")):
        raise RuntimeError(
            "Page is protected by an anti-bot/CAPTCHA gate. "
            "Open it in your browser and supply the job description via --jd-file."
        )

    title_match = re.search(r"<title[^>]*>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
    page_title = html.unescape(title_match.group(1)).strip() if title_match else "Job Posting"
    company = host.removeprefix("www.").removeprefix("careers.").split(".")[0].title() or "Company"
    text_body = _strip_html(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body, flags=re.I | re.S))
    ext_id = f"web-{hashlib.sha1(url.encode()).hexdigest()[:12]}"

    return RawJob(
        title=page_title[:120],
        company=company,
        location="",
        salary=None,
        description=text_body[:12000],
        apply_url=url,
        platform="web_ats",
        external_id=ext_id,
        posted_at=None,
    )


class WebATSSearcher(BaseSearcher):
    """Search public Greenhouse, Lever, and Ashby company boards without Playwright."""

    _FETCHERS = {
        "greenhouse": fetch_greenhouse_board,
        "lever": fetch_lever_board,
        "ashby": fetch_ashby_board,
    }

    def search(self, criteria: SearchCriteria, page=None) -> Iterator[RawJob]:
        boards = getattr(criteria, "ats_boards", []) or []
        if not boards:
            logger.info("WebATSSearcher: no ats_boards configured in SearchCriteria")
            return

        max_results = getattr(criteria, "max_results_per_search", 50)
        found = 0

        for spec in boards:
            if found >= max_results:
                return
            parsed = parse_ats_board_spec(spec)
            if not parsed:
                logger.warning("Unrecognized ATS board spec: %s", spec)
                continue
            ats_type, slug = parsed
            fetcher = self._FETCHERS.get(ats_type)
            if not fetcher:
                continue
            try:
                for job in fetcher(slug):
                    if found >= max_results:
                        return
                    if _matches_criteria(job.title, job.location, criteria):
                        found += 1
                        yield job
            except Exception as exc:
                logger.error("WebATSSearcher failed for %s (%s): %s", ats_type, slug, exc)
