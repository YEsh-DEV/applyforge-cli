"""Internshala job & internship search engine using Playwright."""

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

INTERNSHALA_BASE_URL = "https://internshala.com"


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned or "software"


class InternshalaSearcher(BaseSearcher):
    """Search Internshala jobs & internships via Playwright."""

    def search(self, criteria: SearchCriteria, page=None) -> Iterator[RawJob]:
        if page is None:
            logger.warning("InternshalaSearcher requires a Playwright page")
            return

        max_results = getattr(criteria, "max_results_per_search", 50)
        found = 0
        locations = criteria.locations or [""]

        for title in criteria.job_titles:
            for location in locations:
                if found >= max_results:
                    return
                try:
                    for job in self._search_page(
                        page, title, location, getattr(criteria, "remote_only", False), max_results - found
                    ):
                        found += 1
                        yield job
                except Exception as exc:
                    logger.error("Internshala search failed for '%s': %s", title, exc)

    def _build_url(self, title: str, location: str, remote_only: bool) -> str:
        slug = _slugify(title)
        if remote_only or (location and location.lower() == "remote"):
            return f"{INTERNSHALA_BASE_URL}/jobs/work-from-home-{slug}-jobs/"
        if location and location.lower() not in ("any", "all"):
            return f"{INTERNSHALA_BASE_URL}/jobs/{slug}-jobs-in-{_slugify(location)}/"
        return f"{INTERNSHALA_BASE_URL}/jobs/{slug}-jobs/"

    def _search_page(
        self, page, title: str, location: str, remote_only: bool, remaining: int
    ) -> Iterator[RawJob]:
        url = self._build_url(title, location, remote_only)
        logger.info("Internshala: searching '%s' in '%s'", title, location or "all")
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2)

        cur_url = (getattr(page, "url", "") or "").lower()
        if any(tok in cur_url for tok in ("/login", "captcha", "challenge")):
            logger.warning("Internshala requires login or verification — stopping cleanly")
            return

        cards = page.query_selector_all(".individual_internship, .internship_meta")
        if not cards:
            logger.info("Internshala: no listings found for '%s'", title)
            return

        found = 0
        for card in cards:
            if found >= remaining:
                return
            job = self._extract_job(card)
            if job:
                found += 1
                yield job

    def _extract_job(self, card) -> RawJob | None:
        title_el = card.query_selector("h3.job-internship-name a, .heading_4_5 a, a.view_detail_button")
        if not title_el:
            return None
        title = (title_el.inner_text() or "").strip()
        href = title_el.get_attribute("href") or ""
        if not title or not href:
            return None
        if href.startswith("/"):
            href = f"{INTERNSHALA_BASE_URL}{href}"

        comp_el = card.query_selector(".company_name, .heading_6.company_name")
        company = (comp_el.inner_text() or "").strip() if comp_el else "Unknown"

        loc_el = card.query_selector(".location_link, #location_names")
        location = (loc_el.inner_text() or "").strip() if loc_el else ""

        sal_el = card.query_selector(".stipend, .salary")
        salary = (sal_el.inner_text() or "").strip() if sal_el else None

        job_id = card.get_attribute("internshipid") or hashlib.sha1(href.encode()).hexdigest()[:12]

        return RawJob(
            title=title,
            company=company,
            location=location,
            salary=salary,
            description=f"{title} at {company} ({location})",
            apply_url=href,
            platform="internshala",
            external_id=f"internshala-{job_id}",
            posted_at=None,
        )
