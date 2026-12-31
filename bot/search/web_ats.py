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
from typing import TYPE_CHECKING, Any, Iterator
from urllib.parse import parse_qs, urlparse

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

    # Direct Greenhouse job URL: boards.greenhouse.io/{slug}/jobs/{id} or job-boards.greenhouse.io/{slug}/jobs/{id}
    if "greenhouse.io" in host and len(parts) >= 3 and parts[1] == "jobs":
        slug, job_id = parts[0], parts[2]
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}"
        resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        return RawJob(
            title=data.get("title", ""),
            company=data.get("company_name") or slug.replace("-", " ").title(),
            location=(data.get("location") or {}).get("name", ""),
            salary=None,
            description=_strip_html(data.get("content", "")),
            apply_url=data.get("absolute_url") or url,
            platform="greenhouse",
            external_id=f"gh-{slug}-{job_id}",
            posted_at=data.get("updated_at"),
        )

    # Embedded Greenhouse URL with ?gh_jid={id} (greenhouse.io or custom career domain like databricks.com)
    gh_jid = (parse_qs(parsed.query).get("gh_jid") or [""])[0].strip()
    if gh_jid:
        if "greenhouse.io" in host and parts:
            slug = parts[0]
        else:
            slug = host.removeprefix("www.").removeprefix("careers.").removeprefix("jobs.").split(".")[0]
        if slug:
            api_url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{gh_jid}"
            resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
            if resp.ok:
                data = resp.json()
                return RawJob(
                    title=data.get("title", ""),
                    company=data.get("company_name") or slug.replace("-", " ").title(),
                    location=(data.get("location") or {}).get("name", ""),
                    salary=None,
                    description=_strip_html(data.get("content", "")),
                    apply_url=data.get("absolute_url") or url,
                    platform="greenhouse",
                    external_id=f"gh-{slug}-{gh_jid}",
                    posted_at=data.get("updated_at"),
                )

    # Direct Lever job URL: jobs.lever.co/{slug}/{id}
    if "lever.co" in host and len(parts) >= 2:
        slug, job_id = parts[0], parts[1]
        api_url = f"https://api.lever.co/v0/postings/{slug}/{job_id}"
        resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        list_sections: list[str] = []
        for lst in data.get("lists") or []:
            if isinstance(lst, dict):
                heading = str(lst.get("text") or "").strip()
                items_txt = _strip_html(str(lst.get("content") or ""))
                if heading or items_txt:
                    list_sections.append(f"{heading}\n{items_txt}".strip())
        base_desc = _strip_html(data.get("description", "") or data.get("descriptionPlain", ""))
        full_desc = "\n\n".join(part for part in [base_desc, *list_sections] if part)
        return RawJob(
            title=data.get("text", ""),
            company=slug.replace("-", " ").title(),
            location=(data.get("categories") or {}).get("location", ""),
            salary=None,
            description=full_desc,
            apply_url=data.get("hostedUrl") or url,
            platform="lever",
            external_id=f"lever-{slug}-{job_id}",
            posted_at=str(data.get("createdAt")) if data.get("createdAt") else None,
        )

    # Direct Ashby job URL: jobs.ashbyhq.com/{slug}/{id}
    if "ashbyhq.com" in host and len(parts) >= 2:
        slug, job_id = parts[0], parts[1].removesuffix("/application")
        api_url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
        if resp.ok:
            for item in resp.json().get("jobs", []):
                item_id = str(item.get("id", ""))
                item_url = str(item.get("jobUrl") or "")
                if item_id == job_id or item_url.rstrip("/").endswith(f"/{job_id}"):
                    loc = item.get("location", "") or ("Remote" if item.get("isRemote") else "")
                    desc = _strip_html(
                        item.get("descriptionHtml", "") or item.get("descriptionPlain", "")
                    )
                    return RawJob(
                        title=item.get("title", ""),
                        company=slug.replace("-", " ").title(),
                        location=loc,
                        salary=None,
                        description=desc or item.get("title", ""),
                        apply_url=item_url or url,
                        platform="ashby",
                        external_id=f"ashby-{slug}-{item_id or job_id}",
                        posted_at=item.get("publishedAt"),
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


def fetch_public_ats_questions(url: str) -> list[dict[str, Any]]:
    """Fetch public structured application form questions when exposed over ATS JSON."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]
    fields: list[dict[str, Any]] = []

    try:
        gh_jid = (parse_qs(parsed.query).get("gh_jid") or [""])[0].strip()
        if ("greenhouse.io" in host and parts) or gh_jid:
            if "greenhouse.io" in host and parts:
                slug = parts[0]
                job_id = parts[2] if len(parts) >= 3 and parts[1] == "jobs" else gh_jid
            else:
                slug = host.removeprefix("www.").removeprefix("careers.").removeprefix("jobs.").split(".")[0]
                job_id = gh_jid
            if slug and job_id:
                api_url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}?questions=true"
                resp = requests.get(api_url, headers={"User-Agent": _USER_AGENT}, timeout=_REQUEST_TIMEOUT)
                if resp.ok:
                    for q in resp.json().get("questions", []):
                        label = str(q.get("label") or "").strip()
                        required = bool(q.get("required", False))
                        sub_fields = q.get("fields") or []
                        first = sub_fields[0] if sub_fields and isinstance(sub_fields[0], dict) else {}
                        raw_type = str(first.get("type") or "input_text")
                        opts = [
                            str(v.get("label") or v.get("value") or "")
                            for v in (first.get("values") or [])
                            if isinstance(v, dict)
                        ]
                        ftype = "select" if opts else ("file" if "file" in raw_type else "text")
                        fields.append({
                            "name": str(first.get("name") or label or f"q_{len(fields) + 1}"),
                            "label": label,
                            "type": ftype,
                            "required": required,
                            "options": [o for o in opts if o],
                        })
                    return fields

        if "lever.co" in host and len(parts) >= 2:
            # Standard Lever application form baseline when JSON posting loads
            return [
                {"name": "name", "label": "Full name", "type": "text", "required": True, "options": []},
                {"name": "email", "label": "Email", "type": "email", "required": True, "options": []},
                {"name": "phone", "label": "Phone", "type": "text", "required": False, "options": []},
                {"name": "urls[LinkedIn]", "label": "LinkedIn URL", "type": "url", "required": False, "options": []},
                {"name": "urls[GitHub]", "label": "GitHub / Portfolio URL", "type": "url", "required": False, "options": []},
                {"name": "comments", "label": "Additional information", "type": "textarea", "required": False, "options": []},
            ]
    except Exception as exc:
        logger.debug("fetch_public_ats_questions skipped for %s: %s", url, exc)

    return fields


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
