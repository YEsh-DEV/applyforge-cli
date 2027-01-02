# ApplyForge Python-to-Rust Feature Parity Matrix

Verified dynamically by [test_python_rust_parity.py](file:///home/yesh/Projects/JobApplying%20tool/tests/rust_parity/test_python_rust_parity.py) against sanitized synthetic inputs using Python reference modules (`core/*`, `db/database.py`) and compiled `target/release/applyforge-mcp`.

| # | Parity Dimension | Python Reference | Rust Crate / Tool | Parity Status & Notes |
|---|---|---|---|---|
| 1 | Job retrieval & normalization | `bot/search/web_ats.py` | `crates/sources`, `job_analyze` | **Verified** (Greenhouse/Lever/Ashby URLs, `?gh_jid=`, `web_ats` routing) |
| 2 | Fit Gate scoring | `core/fit_gate.py` | `crates/intelligence`, `job_score` | **Verified** (`eligible`, `0.30K+0.25P+0.20E+0.15R+0.10L` bands) |
| 3 | Confirmed blockers vs unknowns | `core/fit_gate.py` | `crates/intelligence::assess_fit` | **Verified** (`confirmed_failures == hard_blockers`) |
| 4 | Two-stage deduplication | `core/dedup.py` | `crates/intelligence::find_duplicate` | **Verified** (`requisition_id`, canonical URL stripping UTM params, fuzzy similarity) |
| 5 | Scam / ghost-job detection | `core/scam_detector.py` | `crates/intelligence::classify_scam` | **Verified** (Critical fee/wire triggers -> `high_risk_scam` + `auto_reject: true`; soft triggers non-fatal) |
| 6 | Research & source tiers | `core/researcher.py` | `crates/intelligence`, `job_research` | **Verified** (`official` vs `employee_opinion` vs `independent`, referral drafts without auto-send) |
| 7 | FactBank `CLAIM_*` resolution | `core/fact_bank.py` | `crates/profile`, `job_get_context` | **Verified** (Exact verified vs unverified claim counts isolated cleanly) |
| 8 | Grounded docs & verifier | `core/package_builder.py`, `core/verifier.py` | `crates/documents`, `job_prepare`, `job_verify` | **Verified** (Both Rust `lopdf` & Python `PyPDF2` read Rust PDF and pass deterministic checks) |
| 9 | 14-class form taxonomy | `core/form_schema.py` | `crates/intelligence`, `job_form` | **Verified** (`personal_identity`, `work_authorization`, `why_this_company`, etc.) |
| 10 | Answer memory & sensitive gating | `core/answer_memory.py` | `crates/profile::find_matching_answer`, `job_answer_question` | **Verified** (Stopword-filtered Jaccard matching + confirmation gate on sensitive fields) |
| 11 | Portal policy enforcement | `core/policy.py` | `crates/policy`, `job_check_policy` | **Verified** (LinkedIn/Naukri `prepare_only`, Indeed `no_automated_apply`, unknown `manual_handoff`, Greenhouse `assisted_fill_allowed` when verified) |
| 12 | Lifecycle state machine | `core/state_machine.py` | `crates/policy`, `crates/store` | **Verified** (Illegal transitions rejected; `CONFIRMED` requires non-empty `confirmation_evidence`) |
| 13 | SHA-256 `ApprovalSnapshot` digest | `core/approval.py` | `crates/policy`, `job_review` | **Verified** (Byte-for-byte identical `resume_sha256`, `proposed_answers_sha256`, and `snapshot_sha256`!) |
| 14 | SQLite WAL compatibility | `db/database.py` | `crates/store` | **Verified** (Python `Database` reads Rust-written DB/events & Python SQLite rows load in `job_list_applications`) |
| 15 | State spoofing / failure safety | `core/submission_controller.py` | `crates/mcp`, `crates/workflow` | **Verified** (`job_track_application` rejects `CONFIRMED`; `FormReviewToken` blocks post-review DOM/answer drift) |
