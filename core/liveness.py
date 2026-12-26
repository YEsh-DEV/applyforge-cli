"""Pre-apply posting liveness checker for public ATS vendors.

Checks whether a job posting is still open via a fast HTTP request before
spending LLM tokens on tailoring or opening a Playwright browser session.
Only clear closed signals mark a job as 'closed'; ambiguous blocks, 429s,
CAPTCHAs, or unknown vendors return 'unclear' so valid jobs are never dropped.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)

OPEN, CLOSED, UNCLEAR = "open", "closed", "unclear"
_TIMEOUT = 8.0
_USER_AGENT = "AutoApply-CLI/2.4 (+liveness-check)"
_GREENHOUSE_HOSTS = ("boards.greenhouse.io", "job-boards.greenhouse.io")
_WORKDAY_PATH_RE = re.compile(r"^/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)/job/(.+)$")
_WORKDAY_APPLY_RE = re.compile(r"/(?:apply|applyManually)/?$")


@dataclass(frozen=True)
class LivenessResult:
    """Result of checking whether a posting URL is open or closed."""

    status: str  # "open" | "closed" | "unclear"
    vendor: str
    reason: str = ""


def _extract_title(html_text: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html_text[:20000], re.I | re.S)
    return match.group(1).strip() if match else ""


def _greenhouse_api_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    m = re.match(r"^/([^/]+)/jobs/(\d+)", parts.path)
    if not m or host not in _GREENHOUSE_HOSTS:
        return ""
    return f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}"


def _workday_api_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host.endswith(".myworkdayjobs.com"):
        return ""
    clean_path = _WORKDAY_APPLY_RE.sub("", parts.path)
    m = _WORKDAY_PATH_RE.match(clean_path)
    if not m:
        return ""
    tenant = host.split(".")[0]
    return f"https://{host}/wday/cxs/{tenant}/{m.group(1)}/job/{m.group(2)}"


def _bamboohr_api_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    m = re.match(r"^/careers/(\d+)", parts.path)
    if not m or host == "www.bamboohr.com" or not host.endswith(".bamboohr.com"):
        return ""
    return f"https://{host}/careers/{m.group(1)}/detail"


def _detect_vendor(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if "greenhouse.io" in host:
        return "greenhouse"
    if "lever.co" in host:
        return "lever"
    if "ashbyhq.com" in host:
        return "ashby"
    if "myworkdayjobs.com" in host:
        return "workday"
    if "workable.com" in host:
        return "workable"
    if "bamboohr.com" in host:
        return "bamboohr"
    if "paylocity.com" in host:
        return "paylocity"
    return "generic"


def check_job_liveness(url: str, timeout: float = _TIMEOUT) -> LivenessResult:
    """Check whether a job posting *url* is still open, closed, or unclear."""
    if not url or not url.startswith(("http://", "https://")):
        return LivenessResult(UNCLEAR, "generic", "Non-HTTP URL")

    vendor = _detect_vendor(url)
    headers = {"User-Agent": _USER_AGENT}

    try:
        if vendor == "workday":
            api_url = _workday_api_url(url)
            if not api_url:
                return LivenessResult(UNCLEAR, vendor, "Non-standard Workday URL")
            resp = requests.get(api_url, headers=headers, timeout=timeout)
            if resp.status_code == 403 and "S22" in resp.text[:4000]:
                return LivenessResult(CLOSED, vendor, "Workday returned S22 (posting closed)")
            if resp.status_code == 200:
                return LivenessResult(OPEN, vendor, "Workday posting active")
            return LivenessResult(UNCLEAR, vendor, f"Workday HTTP {resp.status_code}")

        if vendor == "bamboohr":
            api_url = _bamboohr_api_url(url)
            if not api_url:
                return LivenessResult(UNCLEAR, vendor, "Non-standard BambooHR URL")
            resp = requests.get(api_url, headers=headers, timeout=timeout, allow_redirects=True)
            if resp.status_code == 404:
                return LivenessResult(CLOSED, vendor, "BambooHR returned 404")
            if resp.status_code == 200:
                return LivenessResult(OPEN, vendor, "BambooHR posting active")
            return LivenessResult(UNCLEAR, vendor, f"BambooHR HTTP {resp.status_code}")

        if vendor == "greenhouse":
            api_url = _greenhouse_api_url(url)
            if api_url:
                api_resp = requests.get(api_url, headers=headers, timeout=timeout)
                if api_resp.status_code == 404:
                    return LivenessResult(CLOSED, vendor, "Greenhouse API returned 404")
                if api_resp.status_code == 200:
                    return LivenessResult(OPEN, vendor, "Greenhouse posting active")

        if vendor not in ("greenhouse", "lever", "ashby", "workable", "paylocity"):
            return LivenessResult(UNCLEAR, vendor, "Vendor requires browser or manual check")

        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        final_url = (resp.url or url).lower()
        status = resp.status_code

        if vendor == "lever":
            if status == 404:
                return LivenessResult(CLOSED, vendor, "Lever returned 404")
            if status == 200:
                return LivenessResult(OPEN, vendor, "Lever posting active")
        elif vendor == "ashby":
            if status == 404 and _extract_title(resp.text) == "Jobs":
                return LivenessResult(CLOSED, vendor, "Ashby returned 404 Jobs page")
            if status == 200:
                return LivenessResult(OPEN, vendor, "Ashby posting active")
        elif vendor == "greenhouse":
            if "error=true" in final_url:
                return LivenessResult(CLOSED, vendor, "Greenhouse redirected with error=true")
            if status == 200:
                return LivenessResult(OPEN, vendor, "Greenhouse posting active")
        elif vendor == "workable":
            if "apply.workable.com/oops" in final_url:
                return LivenessResult(CLOSED, vendor, "Workable redirected to /oops")
            if status == 200:
                return LivenessResult(OPEN, vendor, "Workable posting active")
        elif vendor == "paylocity":
            if "jobnotfound" in final_url:
                return LivenessResult(CLOSED, vendor, "Paylocity JobNotFound")
            if status == 200:
                return LivenessResult(OPEN, vendor, "Paylocity posting active")

        return LivenessResult(UNCLEAR, vendor, f"HTTP {status}")
    except Exception as exc:
        logger.debug("Liveness check inconclusive for %s: %s", url, exc)
        return LivenessResult(UNCLEAR, vendor, f"Check error: {exc}")
