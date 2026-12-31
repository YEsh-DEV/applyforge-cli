# ApplyForge Performance Benchmark Plan

**Purpose:** Measurable, non-speculative methodology to benchmark Python (`applyforge-cli`) against future hybrid/Rust components (`RUST_MIGRATION_BLUEPRINT.md`) using reproducible local fixtures rather than live portals.

---

## 1. Established Reference Baselines (Observed)

Measured on reference Linux `x86_64` host (`PUBLIC_RELEASE_READINESS.md` & local tests):
- **HTTP-first GET (local ATS fixture):** `3.21 ms` average.
- **Playwright Chromium headless startup / cold DOM extract / warm reload:** `1,259.16 ms` launch, `91.22 ms` cold extract, `28.91 ms` warm reload (5 fields extracted).
- **Google Chrome headless startup / cold DOM extract / warm reload:** `1,230.55 ms` launch, `85.63 ms` cold extract, `43.81 ms` warm reload.
- **Brave:** Not installed on reference host; unbenchmarked at runtime (covered via mocked unit tests only).

---

## 2. Benchmark Suite Matrix

All benchmarks run against a local deterministic HTTP fixture server (`127.0.0.1`), an isolated SQLite DB in a temp directory, and fixed synthetic corpora of `N = 100`, `1,000`, and `10,000` postings.

| ID | Workload | Primary Metric(s) | Target Budget (p95) | Notes |
|---|---|---|---|---|
| **B1** | Cold CLI / MCP STDIO startup (`--help`, `initialize`) | Wall latency (ms), peak RSS (MB) | Python `< 400 ms`; Rust `< 25 ms` | Separates interpreter import overhead from real command work. |
| **B2** | Multi-source ATS JSON ingest (`100` boards synthetic local HTTP) | Throughput (jobs/s), peak RSS, socket reuse rate | `< 2.5 s` @ 8 concurrent workers | Tests HTTP keep-alive & bounded concurrency (`Semaphore` / `JoinSet`). |
| **B3** | HTML description stripping + canonical URL dedup (`N = 1k, 10k`) | Items/sec, duplicate false-negative/positive rate | `< 150 ms` @ 1k; `< 1.5 s` @ 10k | Isolates CPU parsing speed (Python `bs4`/regex vs Rust `scraper`). |
| **B4** | SQLite dedup + lookup (`N = 10k, 50k` rows, WAL mode) | Query p95 (ms), index hit verification via `EXPLAIN QUERY PLAN` | `< 5 ms` per lookup | Verifies composite indexes & FTS5 vs linear scans. |
| **B5** | Deterministic fit gate + scam detector (`N = 1k` postings) | Postings/sec | `< 50 ms` per 1k postings | Pure deterministic scoring (`core/fit_gate.py`, `core/scam_detector.py`). |
| **B6** | Claim provenance + verifier + form answer validation | Wall latency per application (ms) | `< 30 ms` per package | Excludes optional external LLM verifier calls. |
| **B7** | Browser acquisition & form inspect (`chromium` vs `chrome` vs `brave` when installed) | Launch ms, cold extract ms, warm extract ms, fields extracted | HTTP-first `< 10 ms`; warm context reuse `< 100 ms` | Never benchmark headless stealth evasion; compare cold-launch vs reused isolated context cleanly. |
| **B8** | Document compile + PDF visual inspect (`pdflatex` when present vs ReportLab + `pdftoppm`) | Compile ms, PNG rasterize ms | `< 2.0 s` end-to-end | Measures external binary/I/O cost independently of Python/Rust. |
| **B9** | Full offline preparation E2E (`analyze -> score -> prepare -> verify -> form_plan`) | End-to-end wall ms (excluding external LLM & human review wait) | `< 3.0 s` deterministic path | Confirms no hidden browser launches during text-only stages. |

---

## 3. Bottlenecks That Migrating to Rust Will NOT Fix

Claims of "10x speedup from Rust" are misleading without isolating external I/O wait. Migrating core Python logic to Rust will **not** materially speed up:

1. **External LLM API Round-Trips:** NVIDIA NIM / Gemini API generation takes `1–15+ seconds` per call regardless of caller language. Better prompt scoping, fit-gate pre-filtering (`assess_fit`), and caching eliminate far more wall time than switching HTTP clients.
2. **External Server & Rate-Limit Delays:** Remotive's cooldowns, ATS API server RTT (`50–400 ms`), and HTTP `429` backoffs are network/policy bound.
3. **Browser Launch & DOM Layout:** Chromium initialization (`~1.2 s`) and JavaScript hydration inside Workday/Ashby pages execute in Chromium's renderer process, whether invoked from Python Playwright or a Node sidecar driven by Rust.
4. **TeX Typesetting & PDF Rasterization:** `pdflatex` and `pdftoppm` dominate document build latency (`~0.5–1.5 s`).
5. **Mandatory Human Approval Gates:** ApplyForge intentionally blocks on user confirmation for `HUMAN_REVIEW`, unknown/sensitive form answers, and `HUMAN_SUBMISSION_APPROVAL`.

---

## 4. Reporting Rules

- Never cite engine comparisons (e.g., Brave vs Chromium) without measured outputs from the same host, viewport, and local fixture URL (`B7`).
- Always record software versions (`python`, `playwright`, Chromium revision, Rust toolchain when applicable), warm vs cold state, and exact RSS measurements alongside latency percentiles.
