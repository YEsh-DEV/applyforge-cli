# API-First Job Discovery & Deduplication Architecture

**Scope:** Design specification adapted from `Get-hired`'s `crates/sources` public connector pattern, integrated with ApplyForge's `core/dedup.py`, `core/liveness.py`, `core/scam_detector.py`, and `core/policy.py`.

---

## 1. Architectural Principle: Separate Discovery from Submission

Using a full Chromium browser to discover listings triggers unnecessary anti-bot friction, wastes RAM/CPU, and couples discovery reliability to DOM churn. ApplyForge should retrieve postings through **public ATS JSON endpoints and syndication feeds first**, using Playwright strictly for authorized career-page inspection or form interaction when an endpoint lacks form metadata.

Critically, **discovery permission does not imply submission permission**:
- A job discovered via Greenhouse/Lever/Ashby JSON still passes through `evaluate_portal_policy` (`core/policy.py`), `assess_fit` (`core/fit_gate.py`), and `classify_scam` (`core/scam_detector.py`) before any tailoring or form work starts.
- Any posting whose external apply URL routes to LinkedIn (`PREPARE_ONLY`), Naukri (`PREPARE_ONLY`), Indeed (`NO_AUTOMATED_APPLY`), or an unverified domain (`MANUAL_HANDOFF`) immediately drops out of automated fill eligibility.

```text
  Public ATS JSON & Feeds          Canonicalize & Dedupe           Deterministic Gates
 ┌───────────────────────┐        ┌─────────────────────┐        ┌────────────────────────┐
 │ Greenhouse / Lever    │        │ 1. Req/ATS ID match │        │ core/scam_detector.py  │
 │ Ashby / Workable      ├──HTTP──► 2. Canonical URL    ├──────► │ core/fit_gate.py       │
 │ YC / HN / Remotive/RSS│        │ 3. Fuzzy co+title   │        │ core/liveness.py       │
 └───────────────────────┘        └──────────┬──────────┘        └───────────┬────────────┘
                                             │                               │
                                             ▼                               ▼
                                     SQLite Dedupe Store          core/policy.py Firewall
                                   (skip stale/re-seen jobs)     (PREPARE_ONLY / HANDOFF)
```

---

## 2. Public Source & Endpoint Catalog

Evaluated from `Get-hired` (`crates/sources/src/{ats,hn,yc,remotive,rss}.rs`) plus ApplyForge's existing `core/liveness.py` vendor detection:

| Source | Endpoint / Pattern | Auth | Pagination / Incremental Signal |
|---|---|---|---|
| **Greenhouse** | `https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true` | Public | Single JSON array per board; stable numeric `id` + `updated_at` |
| **Lever** | `https://api.lever.co/v0/postings/{company}?mode=json` | Public | JSON array with `id`, `hostedUrl`, `createdAt`, structured `categories` |
| **Ashby** | `https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | Public | JSON `jobs[]` with `id`, `publishedAt`, `compensation` |
| **Workable** | `https://apply.workable.com/api/v1/widget/accounts/{account}?details=true` | Public widget | `jobs[]` with `shortcode`, `published_on`, `url` |
| **YC Hiring** | `https://yc-oss.github.io/api/companies/hiring.json` | Public | Static/cached index linking company boards |
| **Hacker News** | Algolia HN Search API (`Who is Hiring` thread comments) | Public | Incremental by objectID / timestamp |
| **Remotive** | `https://remotive.com/api/remote-jobs` | Public | Enforce >= 6h per-source cooldown per upstream usage expectations |
| **RSS / Atom** | Employer or curated engineering job feeds | Public | HTTP `ETag` + `Last-Modified` (`304 Not Modified` short-circuit) |

**Explicitly Excluded from API Discovery:** Stealth scraping of LinkedIn/Naukri/Indeed search pages, proxy rotation, and Cloudflare challenge circumvention. Those inputs arrive strictly via user-supplied URLs or exported alert emails/feeds.

---

## 3. Canonical Schema & Deduplication Pipeline

All source adapters normalize into ApplyForge's canonical `JobPosting` contract before storage:

- Required normalized fields: `source_type`, `source_board`, `external_id` (ATS ID / shortcode), `requisition_id` (if distinct in description/URL params), `canonical_url`, `company_normalized`, `title_normalized`, `location_normalized`, `employment_type`, `description_text`, `posted_at`, `fetched_at`, `etag`.
- **URL Canonicalization Fix (Addressing `Get-hired`'s Gap):** Strip known tracking query parameters (`utm_*`, `ref`, `src`, `source`, `gh_src`), lowercase `scheme` and `host`, normalize trailing slashes, and extract stable query identifiers (`gh_jid`, `ashby_jid`) so the same requisition linked from newsletter + board collapses cleanly.
- **4-Stage Deduplication Order (Extending `core/dedup.py` `find_duplicate`):**
  1. Exact `(source_type, source_board, external_id)` key in SQLite unique index.
  2. Exact non-empty `requisition_id` or `canonical_url`.
  3. Exact composite normalized `(company_normalized, title_normalized, location_normalized)`.
  4. Sequence + token similarity fallback (`find_duplicate` in `core/dedup.py`) across active postings within a 60-day sliding window.

---

## 4. Concurrency, Rate Limits, Fault Isolation & Freshness

| Control | Design Rule |
|---|---|
| **Bounded Concurrency** | Global cap (default `8` concurrent source requests) + per-host limit (`2` in-flight) using `asyncio.Semaphore` / Rust `tokio::task::JoinSet`. |
| **Per-Source Cooldowns** | Persist `source_sync_state(source_key, last_fetched_at, etag, last_modified, cooldown_until, consecutive_failures)` in SQLite. Default >= 15 min for ATS boards, >= 6h for Remotive. |
| **Retry & Status Taxonomy** | `200`/`304`: update ETag/cursor. `429` / `502` / `503`: exponential backoff with jitter + honor `Retry-After` (max 2 retries). `401` / `403` / WAF HTML: **immediate stop** for that source, log diagnostic without secrets, set cooldown. `404` / `410`: mark closed via `core/liveness.py` semantics. |
| **HTML Stripping Safety** | Parse descriptions strictly as inert UTF-8 text (strip `<script>`, `<style>`, hidden prompt-injection spans); never pass raw HTML directly to an LLM prompt. |
| **Stale-Listing TTL** | Postings unseen in 2 consecutive full board refreshes or >30 days old without `updated_at` transition to `STALE` and trigger `check_job_liveness` (`core/liveness.py`) before any `prepare_application_package` run. |

---

## 5. Incremental Adoption Path in `applyforge-cli`

1. Keep existing `mcp_server.py` (`job_search_public_ats`) and `core/liveness.py` (`_greenhouse_api_url`, `_workday_api_url`, `_bamboohr_api_url`) as the thin starting surface.
2. Add canonical URL stripping + `source_sync_state` checkpoint table cleanly inside existing `core/dedup.py` and `db/database.py` migrations before adding higher-volume feed polling or migrating connectors to Rust (`applyforge-sources`).
