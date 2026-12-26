"""Naukri job search engine using Playwright.

Searches Naukri listings with conservative delays and stops cleanly if
Naukri requests login or human verification (never bypasses anti-bot gates).
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import TYPE_CHECKING, Iterator

from bot.search.base import BaseSearcher, RawJob

if TYPE_CHECKING:
    from config.settings import SearchCriteria

logger = logging.getLogger(__name__)

NAUKRI_BASE_URL = "https://www.naukri.com"


def _slugify(text: str) -> str:
    """Convert a search phrase into a Naukri URL slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned or "jobs"


def _is_blocked_or_login(page) -> str | None:
    """Return block reason if Naukri presents a login wall or verification gate."""
    url_lower = (getattr(page, "url", "") or "").lower()
    if any(tok in url_lower for tok in ("nlogin", "/login", "captcha", "challenge")):
        return "Naukri login or verification required"
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    if any(tok in title for tok in ("access denied", "just a moment", "captcha", "attention required")):
        return "Naukri blocked automated access (human verification required in regular browser)"
    return None


class NaukriSearcher(BaseSearcher):
    """Search Naukri jobs via Playwright."""

    def search(self, criteria: SearchCriteria, page=None) -> Iterator[RawJob]:
        """Yield RawJob listings from Naukri matching *criteria*."""
        if page is None:
            logger.warning("NaukriSearcher requires a Playwright page")
            return

        max_results = getattr(criteria, "max_results_per_search", 50)
        found = 0
        locations = criteria.locations or [""]

        for title in criteria.job_titles:
            for location in locations:
                if found >= max_results:
                    return
                try:
                    for job in self._search_page(page, title, location, criteria, max_results - found):
                        found += 1
                        yield job
                except Exception as exc:
                    logger.error("Naukri search failed for '%s' in '%s': %s", title, location, exc)

    def _build_search_url(self, title: str, location: str, remote_only: bool) -> str:
        title_slug = _slugify(title)
        if remote_only:
            return f"{NAUKRI_BASE_URL}/{title_slug}-jobs?wfhType=2"
        if location and location.lower() not in ("remote", "anywhere"):
            loc_slug = _slugify(location)
            return f"{NAUKRI_BASE_URL}/{title_slug}-jobs-in-{loc_slug}"
        return f"{NAUKRI_BASE_URL}/{title_slug}-jobs"

    def _search_page(
        self, page, title: str, location: str, criteria: SearchCriteria, remaining: int
    ) -> Iterator[RawJob]:
        url = self._build_search_url(title, location, getattr(criteria, "remote_only", False))
        logger.info("Naukri: searching '%s' in '%s'", title, location or "all")
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2)

        block_reason = _is_blocked_or_login(page)
        if block_reason:
            logger.warning("%s — stopping Naukri search cleanly", block_reason)
            return

        found = 0
        cards = page.query_selector_all(
            ".srp-jobtuple-wrapper, article.jobTuple, .cust-job-tuple"
        )
        if not cards:
            logger.info("Naukri: no job cards found for '%s'", title)
            return

        for card in cards:
            if found >= remaining:
                return
            try:
                job = self._extract_job(card)
                if job:
                    found += 1
                    yield job
            except Exception as exc:
                logger.debug("Naukri: failed to extract job card: %s", exc)

    def _extract_job(self, card) -> RawJob | None:
        title_el = card.query_selector("a.title, .title a, a[title]")
        if not title_el:
            return None
        title = (title_el.inner_text() or "").strip()
        href = title_el.get_attribute("href") or ""
        if not title or not href:
            return None

        if href.startswith("/"):
            href = f"{NAUKRI_BASE_URL}{href}"

        company_el = card.query_selector("a.comp-name, .comp-name, a[class*='subTitle']")
        company = (company_el.inner_text() or "").strip() if company_el else "Unknown"

        loc_el = card.query_selector(".locWdth, .location span, span[class*='loc']")
        location = (loc_el.inner_text() or "").strip() if loc_el else ""

        sal_el = card.query_selector(".sal-wrap span, .salary span, span[class*='sal']")
        salary = (sal_el.inner_text() or "").strip() if sal_el else None

        desc_el = card.query_selector(".job-desc, .job-description")
        description = (desc_el.inner_text() or "").strip() if desc_el else title

        job_id = card.get_attribute("data-job-id") or ""
        if not job_id:
            m = re.search(r"-(\d{6,})(?:\?|$)", href)
            job_id = m.group(1) if m else hashlib.sha1(href.encode()).hexdigest()[:12]

        return RawJob(
            title=title,
            company=company,
            location=location,
            salary=salary,
            description=description,
            apply_url=href,
            platform="naukri",
            external_id=f"naukri-{job_id}",
            posted_at=None,
        )
