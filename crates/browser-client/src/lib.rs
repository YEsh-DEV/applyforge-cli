#![forbid(unsafe_code)]

use applyforge_domain::{CanonicalFormField, FormReviewToken, PolicyDecision, PortalAction};
use applyforge_policy::{
    POLICY_VERSION, PolicySignals, evaluate_portal_policy, verify_form_review_token,
};
use applyforge_profile::restrict_local_permissions;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use thiserror::Error;
use url::Url;

#[derive(Debug, Error)]
pub enum BrowserError {
    #[error("sidecar launch error: {0}")]
    Io(#[from] std::io::Error),
    #[error("invalid sidecar json response: {0}")]
    Json(#[from] serde_json::Error),
    #[error("policy blocked browser action: {0}")]
    PolicyBlocked(String),
    #[error("prefill safety violation: {0}")]
    SafetyViolation(String),
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BrowserInspectResponse {
    pub blocked: bool,
    pub action: String,
    pub reason: String,
    #[serde(default)]
    pub portal_url: String,
    #[serde(default)]
    pub fields: Vec<CanonicalFormField>,
    #[serde(default)]
    pub dom_fingerprint_sha256: String,
    #[serde(default)]
    pub filled_count: usize,
    #[serde(default)]
    pub unanswered_labels: Vec<String>,
    #[serde(default)]
    pub submitted: bool,
}

fn host_matches_domain(host: &str, domain: &str) -> bool {
    host == domain || host.ends_with(&format!(".{domain}"))
}

#[must_use]
pub fn route_form_url(raw_url: &str) -> String {
    let Ok(mut parsed) = Url::parse(raw_url) else {
        return raw_url.to_owned();
    };
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    let path = parsed.path().trim_end_matches('/').to_owned();
    let depth = path.split('/').filter(|s| !s.is_empty()).count();
    if host_matches_domain(&host, "lever.co") && depth >= 2 && !path.ends_with("/apply") {
        parsed.set_path(&format!("{path}/apply"));
        return parsed.to_string();
    }
    if host_matches_domain(&host, "ashbyhq.com") && depth >= 2 && !path.ends_with("/application") {
        parsed.set_path(&format!("{path}/application"));
        return parsed.to_string();
    }
    raw_url.to_owned()
}

#[must_use]
pub fn resolve_sidecar_script() -> PathBuf {
    if let Ok(p) = std::env::var("APPLYFORGE_SIDECAR_PATH")
        && !p.trim().is_empty()
    {
        return PathBuf::from(p.trim());
    }
    for rel in [
        "sidecar/playwright/index.mjs",
        "../../sidecar/playwright/index.mjs",
    ] {
        let p = PathBuf::from(rel);
        if p.exists() {
            return p;
        }
    }
    PathBuf::from("sidecar/playwright/index.mjs")
}

#[must_use]
pub fn detect_browser_settings(data_dir: &Path) -> (String, bool, PathBuf) {
    let engine = std::env::var("APPLYFORGE_BROWSER")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| "chromium".to_owned());
    let headless = std::env::var("APPLYFORGE_BROWSER_HEADLESS")
        .map(|s| matches!(s.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
        .unwrap_or(false);
    let profile_dir = std::env::var("APPLYFORGE_BROWSER_PROFILE")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| data_dir.join("browser_profile"));
    let _ = std::fs::create_dir_all(&profile_dir);
    let _ = restrict_local_permissions(&profile_dir, true);
    (engine, headless, profile_dir)
}

fn check_policy_before_sidecar(
    url: &str,
    site_terms_verified: bool,
) -> Result<PolicyDecision, Box<BrowserInspectResponse>> {
    let decision = evaluate_portal_policy(
        url,
        None,
        PolicySignals {
            site_terms_verified,
            ..Default::default()
        },
    );
    if matches!(
        decision.action,
        PortalAction::PrepareOnly
            | PortalAction::NoAutomatedApply
            | PortalAction::ManualHandoff
            | PortalAction::Stop
    ) {
        return Err(Box::new(BrowserInspectResponse {
            blocked: true,
            action: decision.action.as_str().to_owned(),
            reason: decision.reason,
            portal_url: url.to_owned(),
            fields: Vec::new(),
            dom_fingerprint_sha256: String::new(),
            filled_count: 0,
            unanswered_labels: Vec::new(),
            submitted: false,
        }));
    }
    Ok(decision)
}

fn invoke_sidecar(payload: &Value) -> Result<BrowserInspectResponse, BrowserError> {
    let script = resolve_sidecar_script();
    let mut child = Command::new("node")
        .arg(&script)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    if let Some(mut stdin) = child.stdin.take() {
        writeln!(stdin, "{payload}")?;
    }
    let output = child.wait_with_output()?;
    let line = String::from_utf8_lossy(&output.stdout)
        .lines()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("{}")
        .to_owned();
    let parsed: BrowserInspectResponse = serde_json::from_str(&line)?;
    if parsed.submitted {
        return Err(BrowserError::SafetyViolation(
            "Sidecar violated prefill-only invariant by reporting submitted=true".to_owned(),
        ));
    }
    Ok(parsed)
}

pub fn inspect_form_controls(
    url: &str,
    data_dir: &Path,
    site_terms_verified: bool,
) -> Result<BrowserInspectResponse, BrowserError> {
    inspect_form_controls_with_headless(url, data_dir, site_terms_verified, None)
}

pub fn inspect_form_controls_with_headless(
    url: &str,
    data_dir: &Path,
    site_terms_verified: bool,
    headless_override: Option<bool>,
) -> Result<BrowserInspectResponse, BrowserError> {
    if let Err(blocked) = check_policy_before_sidecar(url, site_terms_verified) {
        return Ok(*blocked);
    }
    let (browser, env_headless, profile_dir) = detect_browser_settings(data_dir);
    let headless = headless_override.unwrap_or(env_headless);
    let target = route_form_url(url);
    invoke_sidecar(&serde_json::json!({
        "command": "inspect",
        "url": target,
        "browser": browser,
        "headless": headless,
        "profile_dir": profile_dir.display().to_string(),
    }))
}

#[derive(Debug, Clone)]
pub struct PrefillRequest<'a> {
    pub url: &'a str,
    pub data_dir: &'a Path,
    pub site_terms_verified: bool,
    pub review_token: &'a FormReviewToken,
    pub approved_answers: &'a Value,
    pub live_fields: &'a [CanonicalFormField],
    pub resume_sha256: &'a str,
    pub cover_letter_sha256: &'a str,
    pub resume_path: Option<&'a str>,
    pub cover_letter_path: Option<&'a str>,
    pub keep_open_ms: u64,
    pub headless_override: Option<bool>,
}

pub fn prefill_form_and_pause(
    req: &PrefillRequest<'_>,
) -> Result<BrowserInspectResponse, BrowserError> {
    if let Err(blocked) = check_policy_before_sidecar(req.url, req.site_terms_verified) {
        return Ok(*blocked);
    }
    verify_form_review_token(
        req.review_token,
        req.live_fields,
        req.approved_answers,
        req.resume_sha256,
        req.cover_letter_sha256,
        POLICY_VERSION,
    )
    .map_err(|e| BrowserError::SafetyViolation(e.to_string()))?;

    let (browser, env_headless, profile_dir) = detect_browser_settings(req.data_dir);
    let headless = req.headless_override.unwrap_or(env_headless);
    let target = route_form_url(req.url);
    let mut file_uploads = serde_json::Map::new();
    if let Some(r) = req.resume_path {
        file_uploads.insert("resume".to_owned(), Value::String(r.to_owned()));
    }
    if let Some(c) = req.cover_letter_path {
        file_uploads.insert("cover_letter".to_owned(), Value::String(c.to_owned()));
    }

    let resp = invoke_sidecar(&serde_json::json!({
        "command": "prefill",
        "url": target,
        "browser": browser,
        "headless": headless,
        "profile_dir": profile_dir.display().to_string(),
        "fields_to_fill": req.approved_answers,
        "file_uploads": Value::Object(file_uploads),
        "expected_fields": req.live_fields,
        "review_token": req.review_token.token_sha256,
        "keep_open_ms": req.keep_open_ms,
        "never_click_submit": true
    }))?;
    Ok(resp)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn blocks_restricted_portals_before_sidecar() {
        let dir = tempdir().expect("tmp");
        let res = inspect_form_controls("https://www.linkedin.com/jobs/view/123", dir.path(), true)
            .expect("resp");
        assert!(res.blocked);
        assert_eq!(res.action, "prepare_only");
        assert!(!res.submitted);
    }

    #[test]
    fn routes_lever_and_ashby_form_urls_by_domain_suffix() {
        assert_eq!(
            route_form_url("https://jobs.lever.co/acme/1234?lever-source=test"),
            "https://jobs.lever.co/acme/1234/apply?lever-source=test"
        );
        assert_eq!(
            route_form_url("https://jobs.lever.co/acme/1234/apply"),
            "https://jobs.lever.co/acme/1234/apply"
        );
        assert_eq!(
            route_form_url("https://jobs.ashbyhq.com/acme/abcd"),
            "https://jobs.ashbyhq.com/acme/abcd/application"
        );
        assert_eq!(
            route_form_url("https://lever.co.evil.example/acme/1234"),
            "https://lever.co.evil.example/acme/1234"
        );
    }
}
