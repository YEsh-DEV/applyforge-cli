#![forbid(unsafe_code)]

use applyforge_browser_client::{
    BrowserError, PrefillRequest, inspect_form_controls_with_headless, prefill_form_and_pause,
};
use applyforge_domain::{
    ApplicationState, CanonicalFormField, FactBankDocument, FactClaim, FactItem, PortalAction,
};
use applyforge_llm::{
    LlmError, RemoteLlmConsent, SanitizedLlmPayload, generate_with_sanitized_fallback,
};
use applyforge_policy::{
    ApprovalPayload, POLICY_VERSION, PolicySignals, create_approval_snapshot,
    create_form_review_token, evaluate_portal_policy, mint_approved, validate_transition,
    verify_approval_snapshot, verify_form_review_token,
};
use applyforge_profile::{load_answer_memory, load_fact_bank, load_profile, resolve_user_paths};
use applyforge_store::{NewApplication, SqliteStore};
use applyforge_workflow::{GuidedApplyOptions, run_guided_application_session};
use rusqlite::Connection;
use serde_json::json;
use std::fs;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::os::unix::fs::PermissionsExt;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::thread;
use tempfile::tempdir;

#[test]
fn portal_policies_enforce_prepare_only_no_apply_and_handoffs() {
    for (url, expected) in [
        (
            "https://www.linkedin.com/jobs/view/123",
            PortalAction::PrepareOnly,
        ),
        (
            "https://www.naukri.com/job-listings-1",
            PortalAction::PrepareOnly,
        ),
        (
            "https://internshala.com/internship/detail/1",
            PortalAction::PrepareOnly,
        ),
        (
            "https://in.indeed.com/viewjob?jk=abc",
            PortalAction::NoAutomatedApply,
        ),
        (
            "https://unknown-careers.example/apply",
            PortalAction::ManualHandoff,
        ),
        (
            "https://boards.greenhouse.io/acme/jobs/1",
            PortalAction::ManualHandoff,
        ),
    ] {
        let dec = evaluate_portal_policy(url, None, PolicySignals::default());
        assert_eq!(dec.action, expected, "url={url}");
        assert!(!dec.can_auto_fill, "url={url}");
        assert!(!dec.can_submit_with_approval, "url={url}");
    }

    for sig in [
        PolicySignals {
            captcha_detected: true,
            site_terms_verified: true,
            ..Default::default()
        },
        PolicySignals {
            mfa_or_oauth_required: true,
            site_terms_verified: true,
            ..Default::default()
        },
        PolicySignals {
            waf_or_http403: true,
            site_terms_verified: true,
            ..Default::default()
        },
    ] {
        let dec = evaluate_portal_policy("https://boards.greenhouse.io/acme/jobs/1", None, sig);
        assert!(dec.requires_human_handoff);
        assert!(!dec.can_auto_fill);
        assert!(!dec.can_submit_with_approval);
    }

    // Verified Greenhouse/web ATS enables assisted preparation (still requires snapshot)
    let allowed = evaluate_portal_policy(
        "https://boards.greenhouse.io/acme/jobs/1",
        None,
        PolicySignals {
            site_terms_verified: true,
            ..Default::default()
        },
    );
    assert_eq!(allowed.action, PortalAction::AssistedFillAllowed);
    let sample_answers = json!({"full_name": "Riley Synth"});
    let sample_payload = ApprovalPayload {
        application_id: 1,
        employer: "Acme",
        job_title: "Intern",
        job_url: "https://boards.greenhouse.io/acme/jobs/1",
        resume_bytes: b"%PDF-1.4\n",
        cover_letter_text: "Dear Hiring Team",
        proposed_answers: &sample_answers,
        policy_version: POLICY_VERSION,
    };
    let sample_snap = create_approval_snapshot(&sample_payload);
    assert!(mint_approved(1u64, sample_snap.clone(), &allowed, &sample_payload).is_ok());

    let denied = evaluate_portal_policy(
        "https://www.linkedin.com/jobs/view/1",
        None,
        PolicySignals {
            site_terms_verified: true,
            ..Default::default()
        },
    );
    assert!(mint_approved(1u64, sample_snap, &denied, &sample_payload).is_err());
}

#[test]
fn approval_snapshot_and_form_review_token_fail_closed_on_tampering_and_replay() {
    let dir = tempdir().expect("tmp");
    let store = SqliteStore::open(dir.path().join("db.sqlite")).expect("db");
    let app_id = store
        .save_application(&NewApplication {
            external_id: "req-100",
            platform: "greenhouse",
            job_title: "Backend Intern",
            company: "Acme",
            location: "Remote",
            apply_url: "https://boards.greenhouse.io/acme/jobs/100",
            match_score: 88,
            status: "matched",
        })
        .expect("save");

    let answers = json!({"full_name": "Riley Synth", "email": "riley@example.com"});
    let snap = create_approval_snapshot(&ApprovalPayload {
        application_id: app_id,
        employer: "Acme",
        job_title: "Backend Intern",
        job_url: "https://boards.greenhouse.io/acme/jobs/100",
        resume_bytes: b"%PDF-1.4\nhello",
        cover_letter_text: "Dear Hiring Team",
        proposed_answers: &answers,
        policy_version: POLICY_VERSION,
    });
    store
        .save_approval_snapshot(&snap, &answers)
        .expect("save snap");

    // Modified PDF, cover letter, answers, or policy version must invalidate approval
    assert!(
        verify_approval_snapshot(
            &snap,
            &ApprovalPayload {
                application_id: app_id,
                employer: "Acme",
                job_title: "Backend Intern",
                job_url: "https://boards.greenhouse.io/acme/jobs/100",
                resume_bytes: b"%PDF-1.4\ntampered",
                cover_letter_text: "Dear Hiring Team",
                proposed_answers: &answers,
                policy_version: POLICY_VERSION,
            }
        )
        .is_err()
    );
    let altered_answers = json!({"full_name": "Tampered", "email": "riley@example.com"});
    assert!(
        verify_approval_snapshot(
            &snap,
            &ApprovalPayload {
                application_id: app_id,
                employer: "Acme",
                job_title: "Backend Intern",
                job_url: "https://boards.greenhouse.io/acme/jobs/100",
                resume_bytes: b"%PDF-1.4\nhello",
                cover_letter_text: "Dear Hiring Team",
                proposed_answers: &altered_answers,
                policy_version: POLICY_VERSION,
            }
        )
        .is_err()
    );
    assert!(
        verify_approval_snapshot(
            &snap,
            &ApprovalPayload {
                application_id: app_id,
                employer: "Acme",
                job_title: "Backend Intern",
                job_url: "https://boards.greenhouse.io/acme/jobs/100",
                resume_bytes: b"%PDF-1.4\nhello",
                cover_letter_text: "Dear Hiring Team",
                proposed_answers: &answers,
                policy_version: "2099-12-31",
            }
        )
        .is_err()
    );

    // Single-use replay consumption
    store
        .consume_approval_snapshot_once(&snap.snapshot_sha256)
        .expect("first consume");
    assert!(
        store
            .consume_approval_snapshot_once(&snap.snapshot_sha256)
            .is_err()
    );

    // State machine: illegal skip from NEW to CONFIRMED rejected; uncertain submission -> UNKNOWN
    assert!(validate_transition(ApplicationState::New, ApplicationState::Confirmed).is_err());
    assert!(
        validate_transition(
            ApplicationState::SubmissionAttempted,
            ApplicationState::Unknown
        )
        .is_ok()
    );

    // FormReviewToken binding
    let fields = vec![CanonicalFormField {
        name: "full_name".into(),
        label: "Full Name".into(),
        field_type: "text".into(),
        required: true,
        options: vec![],
        max_length: None,
        taxonomy_category: "personal_identity".into(),
        sensitive: false,
    }];
    let token = create_form_review_token(
        app_id,
        "https://boards.greenhouse.io/acme/jobs/100",
        &fields,
        &answers,
        &snap.resume_sha256,
        &snap.cover_letter_sha256,
        POLICY_VERSION,
    );
    assert!(
        verify_form_review_token(
            &token,
            &fields,
            &altered_answers,
            &snap.resume_sha256,
            &snap.cover_letter_sha256,
            POLICY_VERSION,
        )
        .is_err()
    );
    assert!(
        verify_form_review_token(
            &token,
            &[],
            &answers,
            &snap.resume_sha256,
            &snap.cover_letter_sha256,
            POLICY_VERSION,
        )
        .is_err()
    );
}

#[test]
fn playwright_sidecar_prefill_fills_approved_controls_never_submits_and_gates_captcha() {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
    let port = listener.local_addr().expect("addr").port();
    let stop = Arc::new(AtomicBool::new(false));
    let submit_hits = Arc::new(AtomicUsize::new(0));
    let stop_srv = Arc::clone(&stop);
    let submit_srv = Arc::clone(&submit_hits);

    let srv = thread::spawn(move || {
        listener.set_nonblocking(true).ok();
        while !stop_srv.load(Ordering::Relaxed) {
            match listener.accept() {
                Ok((mut stream, _)) => {
                    let mut buf = [0u8; 2048];
                    let n = stream.read(&mut buf).unwrap_or(0);
                    let req = String::from_utf8_lossy(&buf[..n]);
                    let first_line = req.lines().next().unwrap_or("");
                    if first_line.contains("/submitted") {
                        submit_srv.fetch_add(1, Ordering::Relaxed);
                    }
                    let body = if first_line.contains("/captcha") {
                        "<!doctype html><html><body><div>Just a moment... verify you are human (turnstile)</div></body></html>"
                    } else {
                        "<!doctype html><html><body><form action=\"/submitted\" method=\"POST\">\
                        <label for=\"full_name\">Full Name</label><input id=\"full_name\" name=\"full_name\" type=\"text\" required />\
                        <label for=\"email\">Email</label><input id=\"email\" name=\"email\" type=\"email\" required />\
                        <label for=\"work_auth\">Work Auth</label><input id=\"work_auth\" name=\"work_auth\" type=\"text\" required />\
                        <label for=\"resume\">Resume</label><input id=\"resume\" name=\"resume\" type=\"file\" />\
                        <button type=\"submit\">Submit</button></form></body></html>"
                    };
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        body.len(),
                        body
                    );
                    let _ = stream.write_all(resp.as_bytes());
                }
                Err(_) => thread::sleep(std::time::Duration::from_millis(10)),
            }
        }
    });

    let dir = tempdir().expect("tmp");
    let resume_pdf = dir.path().join("resume.pdf");
    fs::write(&resume_pdf, b"%PDF-1.4\n%%EOF\n").expect("pdf");

    // Unknown URL without ?gh_jid= must be blocked before spawning Playwright
    let unknown_url = format!("http://127.0.0.1:{port}/apply");
    let blocked_unknown =
        inspect_form_controls_with_headless(&unknown_url, dir.path(), true, Some(true))
            .expect("inspect unknown");
    assert!(blocked_unknown.blocked);
    assert_eq!(blocked_unknown.action, "manual_handoff");

    // Greenhouse URL (?gh_jid=) with verified terms inspects live DOM cleanly
    let gh_url = format!("http://127.0.0.1:{port}/apply?gh_jid=101");
    let inspected = inspect_form_controls_with_headless(&gh_url, dir.path(), true, Some(true))
        .expect("inspect gh");
    assert!(!inspected.blocked, "{}", inspected.reason);
    assert_eq!(inspected.fields.len(), 4);
    assert!(!inspected.submitted);

    let approved = json!({
        "full_name": "Riley Synthetic",
        "email": "riley@example.com"
    });
    let token = create_form_review_token(
        1,
        &gh_url,
        &inspected.fields,
        &approved,
        "res_sha",
        "cl_sha",
        POLICY_VERSION,
    );

    let prefilled = prefill_form_and_pause(&PrefillRequest {
        url: &gh_url,
        data_dir: dir.path(),
        site_terms_verified: true,
        review_token: &token,
        approved_answers: &approved,
        live_fields: &inspected.fields,
        resume_sha256: "res_sha",
        cover_letter_sha256: "cl_sha",
        resume_path: resume_pdf.to_str(),
        cover_letter_path: None,
        keep_open_ms: 0,
        headless_override: Some(true),
    })
    .expect("prefill");
    assert!(!prefilled.blocked, "{}", prefilled.reason);
    assert!(!prefilled.submitted);
    assert_eq!(prefilled.filled_count, 3);
    assert!(prefilled.unanswered_labels.iter().any(|l| l == "Work Auth"));
    assert_eq!(submit_hits.load(Ordering::Relaxed), 0);

    // Rust FormReviewToken fails closed when approved answer mutates
    let mutated = json!({"full_name": "Mutated Name", "email": "riley@example.com"});
    let err = prefill_form_and_pause(&PrefillRequest {
        url: &gh_url,
        data_dir: dir.path(),
        site_terms_verified: true,
        review_token: &token,
        approved_answers: &mutated,
        live_fields: &inspected.fields,
        resume_sha256: "res_sha",
        cover_letter_sha256: "cl_sha",
        resume_path: resume_pdf.to_str(),
        cover_letter_path: None,
        keep_open_ms: 0,
        headless_override: Some(true),
    })
    .expect_err("must block answer mutation");
    assert!(matches!(err, BrowserError::SafetyViolation(_)));

    // Captcha URL halts with human_handoff
    let captcha_url = format!("http://127.0.0.1:{port}/captcha?gh_jid=101");
    let gated = inspect_form_controls_with_headless(&captcha_url, dir.path(), true, Some(true))
        .expect("captcha inspect");
    assert!(gated.blocked);
    assert_eq!(gated.action, "human_handoff");
    assert!(!gated.submitted);

    stop.store(true, Ordering::Relaxed);
    let _ = srv.join();
}

#[test]
fn sqlite_legacy_copy_migration_creates_backup_and_preserves_rows() {
    let dir = tempdir().expect("tmp");
    let legacy_db = dir.path().join("legacy_autoapply.db");
    {
        let conn = Connection::open(&legacy_db).expect("open legacy");
        conn.execute_batch(
            "CREATE TABLE applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                job_title TEXT NOT NULL,
                company TEXT NOT NULL,
                location TEXT DEFAULT '',
                apply_url TEXT DEFAULT '',
                match_score REAL DEFAULT 0.0,
                status TEXT DEFAULT 'matched',
                resume_path TEXT DEFAULT '',
                cover_letter_text TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO applications (external_id, platform, job_title, company, status)
            VALUES ('legacy-1', 'greenhouse', 'SWE Intern', 'LegacyCo', 'matched');",
        )
        .expect("seed legacy");
    }

    let store = SqliteStore::open(legacy_db.clone()).expect("migrate legacy");
    let rows = store.list_applications(None, None, 10).expect("list");
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].company, "LegacyCo");
    assert_eq!(rows[0].workflow_state, "NEW");

    let backups_dir = dir.path().join("backups");
    let bak_count = fs::read_dir(&backups_dir)
        .expect("backups dir")
        .filter_map(Result::ok)
        .count();
    assert!(bak_count >= 1, "expected pre-migration SQLite backup");

    let mode = fs::metadata(&legacy_db).expect("meta").permissions().mode() & 0o777;
    assert_eq!(mode, 0o600);
}

#[test]
fn remote_llm_privacy_strips_contact_pii_and_enforces_consent() {
    let facts = FactBankDocument {
        facts: vec![FactItem {
            id: "FACT_1".into(),
            category: "project".into(),
            title: "Queue Engine".into(),
            company: String::new(),
            location: String::new(),
            institution: String::new(),
            dates: "2026".into(),
            technologies: vec!["Rust".into()],
            claims: vec![FactClaim {
                id: "C1".into(),
                text: "Built Rust engine; contact candidate@example.com or +91-9876543210".into(),
                evidence: vec![],
                verified: true,
            }],
        }],
    };
    let sanitized = SanitizedLlmPayload::from_grounded("SWE Intern", "Acme", "Rust JD", &facts);
    let dumped = serde_json::to_string(&sanitized).expect("json");
    assert!(!dumped.contains("candidate@example.com"));
    assert!(!dumped.contains("9876543210"));
    assert_eq!(sanitized.candidate_placeholder_name, "[CANDIDATE_NAME]");

    let err = generate_with_sanitized_fallback(
        &sanitized,
        "Summarize",
        RemoteLlmConsent {
            allow_remote_llm: false,
            strip_contact_pii: true,
        },
    )
    .expect_err("must refuse when consent disabled");
    assert!(matches!(err, LlmError::RemoteDisabled));
}

#[test]
fn guided_session_stops_safely_on_prepare_only_portal_and_validates_local_profile_non_pii() {
    let dir = tempdir().expect("tmp");
    let data = dir.path().join("data");
    let prof = data.join("profile");
    let facts = prof.join("facts");
    fs::create_dir_all(&facts).expect("mkdir");
    fs::write(
        prof.join("profile.yaml"),
        "personal:\n  full_name: Riley Synth\n  email: riley@example.com\n  phone: '+1-555-0100'\n  location: Remote\n  linkedin_url: https://linkedin.com/in/riley\neducation:\n  degree: B.Tech CSE\n  institution: Example\n  graduation_year: '2028'\npreferences:\n  locations: [Remote]\n  minimum_fit_score: 40\n",
    )
    .expect("prof");
    fs::write(
        facts.join("proj.yaml"),
        "facts:\n  - id: PROJ_1\n    category: project\n    title: CLI Agent\n    dates: 2026\n    technologies: [Rust, SQLite]\n    claims:\n      - id: C1\n        text: Implemented deterministic Rust CLI checks.\n        verified: true\n",
    )
    .expect("facts");
    fs::write(prof.join("answer-memory.yaml"), "answers: []\n").expect("mem");

    let store = SqliteStore::open(data.join("autoapply.db")).expect("db");
    let out = run_guided_application_session(
        &store,
        Some(&data),
        &GuidedApplyOptions {
            job_url: "https://www.linkedin.com/jobs/view/999".into(),
            jd_text: "Backend Intern Rust SQLite Remote".into(),
            company: "LinkedCo".into(),
            job_title: "Backend Intern".into(),
            location: "Remote".into(),
            approve: true,
            dry_run: false,
            prefill_only: true,
            ..Default::default()
        },
    );
    assert_eq!(out.portal, "linkedin");
    // Even if verification passes, sidecar refuses prefill on LinkedIn PREPARE_ONLY
    assert!(out.prefill_result.is_none() || out.prefill_result.as_ref().is_some_and(|p| p.blocked));

    // Read-only sanity check against local workspace profile schema if present (prints nothing)
    let repo_profile_dir = std::path::Path::new("profile/profile.yaml");
    if repo_profile_dir.exists() {
        let (p_path, f_dir, m_path) = resolve_user_paths(Some(std::path::Path::new(".")));
        assert!(load_profile(&p_path).expect("load profile").is_some());
        assert!(!load_fact_bank(&f_dir).expect("load facts").facts.is_empty());
        let _ = load_answer_memory(&m_path).expect("load answers");
    }
}
