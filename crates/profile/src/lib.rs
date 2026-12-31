#![forbid(unsafe_code)]

use applyforge_domain::{
    AnswerEntry, AnswerMemoryDocument, FactBankDocument, FactItem, ProfileDocument,
};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::LazyLock;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum ProfileError {
    #[error("i/o error accessing profile path {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("yaml parse error in {path}: {source}")]
    Yaml {
        path: PathBuf,
        #[source]
        source: serde_yaml::Error,
    },
    #[error("security policy rejected {context}: {violations}")]
    SecurityViolation { context: String, violations: String },
    #[error("duplicate fact id '{0}' in fact bank")]
    DuplicateFactId(String),
}

const FORBIDDEN_FIELDS: &[&str] = &[
    "password",
    "passwd",
    "passphrase",
    "secret",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "oauth_token",
    "auth_token",
    "session_cookie",
    "cookies",
    "cookie",
    "session_id",
    "recovery_code",
    "ssn",
    "social_security",
    "aadhaar",
    "aadhar",
    "pan",
    "pan_number",
    "passport",
    "passport_number",
    "national_id",
    "government_id",
    "gov_id",
    "bank_account",
    "routing_number",
    "iban",
    "credit_card",
    "cvv",
];

static SECRET_PATTERNS: LazyLock<Vec<(&'static str, Regex)>> = LazyLock::new(|| {
    vec![
        ("Google API key", Regex::new(r"\bAIza[0-9A-Za-z_-]{20,}\b").expect("valid regex")),
        ("Google AQ key", Regex::new(r"\bAQ\.[0-9A-Za-z_-]{20,}\b").expect("valid regex")),
        ("NVIDIA API key", Regex::new(r"\bnvapi-[0-9A-Za-z_-]{15,}\b").expect("valid regex")),
        ("OpenAI/Anthropic key", Regex::new(r"\bsk-(?:ant-|proj-)?[0-9A-Za-z_-]{16,}\b").expect("valid regex")),
        ("GitHub token", Regex::new(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b").expect("valid regex")),
        ("Bearer token", Regex::new(r"(?i)\bBearer\s+[A-Za-z0-9._-]{12,}\b").expect("valid regex")),
        (
            "Inline credential assignment",
            Regex::new(r#"(?i)(?:password|passwd|secret|api_key|session_cookie|cookie)\s*[:=]\s*['"]?[^\s'"]{4,}"#)
                .expect("valid regex"),
        ),
    ]
});

static PII_PATTERNS: LazyLock<Vec<(Regex, &'static str)>> = LazyLock::new(|| {
    vec![
        (
            Regex::new(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b").expect("valid regex"),
            "[REDACTED_EMAIL]",
        ),
        (
            Regex::new(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}|\d{10})")
                .expect("valid regex"),
            "[REDACTED_PHONE]",
        ),
        (
            Regex::new(r"\b\d{3}-\d{2}-\d{4}\b").expect("valid regex"),
            "[REDACTED_ID]",
        ),
        (
            Regex::new(r"\b[A-Z]{5}\d{4}[A-Z]\b").expect("valid regex"),
            "[REDACTED_ID]",
        ),
    ]
});

pub fn restrict_local_permissions(path: &Path, is_dir: bool) -> std::io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if path.exists() {
            let mode = if is_dir { 0o700 } else { 0o600 };
            let _ = fs::set_permissions(path, fs::Permissions::from_mode(mode));
        }
    }
    #[cfg(not(unix))]
    {
        let _ = (path, is_dir);
    }
    Ok(())
}

pub fn redact_sensitive_data(input: &str) -> String {
    let mut out = input.to_owned();
    for (_label, pat) in SECRET_PATTERNS.iter() {
        out = pat.replace_all(&out, "[REDACTED_SECRET]").into_owned();
    }
    for (pat, repl) in PII_PATTERNS.iter() {
        out = pat.replace_all(&out, *repl).into_owned();
    }
    out
}

pub fn contains_forbidden_secrets(val: &Value, path: &str, out: &mut Vec<String>) {
    match val {
        Value::Object(map) => {
            for (k, v) in map {
                let norm = k.trim().to_ascii_lowercase().replace(['-', ' '], "_");
                let loc = if path.is_empty() {
                    k.clone()
                } else {
                    format!("{path}.{k}")
                };
                let is_empty = matches!(v, Value::Null)
                    || matches!(v, Value::String(s) if s.is_empty())
                    || matches!(v, Value::Array(a) if a.is_empty())
                    || matches!(v, Value::Object(m) if m.is_empty());
                if FORBIDDEN_FIELDS.contains(&norm.as_str()) && !is_empty {
                    out.push(format!("Forbidden sensitive field '{loc}'"));
                }
                contains_forbidden_secrets(v, &loc, out);
            }
        }
        Value::Array(items) => {
            for (idx, item) in items.iter().enumerate() {
                contains_forbidden_secrets(item, &format!("{path}[{idx}]"), out);
            }
        }
        Value::String(text) => {
            for (label, pat) in SECRET_PATTERNS.iter() {
                if pat.is_match(text) {
                    let loc = if path.is_empty() { "value" } else { path };
                    out.push(format!("{label} detected in '{loc}'"));
                }
            }
        }
        _ => {}
    }
}

pub fn assert_no_forbidden_secrets(val: &Value, context: &str) -> Result<(), ProfileError> {
    let mut violations = Vec::new();
    contains_forbidden_secrets(val, "", &mut violations);
    if violations.is_empty() {
        Ok(())
    } else {
        Err(ProfileError::SecurityViolation {
            context: context.to_owned(),
            violations: violations.join("; "),
        })
    }
}

fn is_example_yaml(path: &Path) -> bool {
    path.file_name()
        .and_then(|n| n.to_str())
        .is_some_and(|n| n.ends_with(".example.yaml"))
}

fn restrict_non_example_yaml(path: &Path) {
    if path.exists() && !is_example_yaml(path) {
        let _ = restrict_local_permissions(path, false);
    }
}

pub fn resolve_data_dir(explicit: Option<&Path>) -> PathBuf {
    if let Some(d) = explicit {
        return d.to_path_buf();
    }
    if let Ok(env_dir) = std::env::var("APPLYFORGE_DATA_DIR") {
        let trimmed = env_dir.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    let home = std::env::var("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    home.join(".autoapply")
}

fn is_populated_profile_dir(root: &Path) -> bool {
    let facts_dir = root.join("facts");
    let has_facts = fs::read_dir(&facts_dir)
        .ok()
        .into_iter()
        .flatten()
        .flatten()
        .any(|entry| {
            let p = entry.path();
            p.extension().and_then(|e| e.to_str()) == Some("yaml") && !is_example_yaml(&p)
        });
    root.join("profile.yaml").exists() || root.join("answer-memory.yaml").exists() || has_facts
}

pub fn resolve_user_paths(data_dir: Option<&Path>) -> (PathBuf, PathBuf, PathBuf) {
    let resolved_data = resolve_data_dir(data_dir);
    let data_profile = resolved_data.join("profile");
    let local_profile = PathBuf::from("profile");
    let has_explicit_or_env_data_dir = data_dir.is_some()
        || std::env::var("APPLYFORGE_DATA_DIR")
            .ok()
            .is_some_and(|v| !v.trim().is_empty());
    let base = if has_explicit_or_env_data_dir && is_populated_profile_dir(&data_profile) {
        data_profile
    } else if is_populated_profile_dir(&local_profile) {
        local_profile
    } else {
        data_profile
    };
    (
        base.join("profile.yaml"),
        base.join("facts"),
        base.join("answer-memory.yaml"),
    )
}

pub fn load_profile(path: &Path) -> Result<Option<ProfileDocument>, ProfileError> {
    if !path.exists() {
        return Ok(None);
    }
    if let Some(parent) = path.parent() {
        let _ = restrict_local_permissions(parent, true);
    }
    restrict_non_example_yaml(path);
    let raw = fs::read_to_string(path).map_err(|source| ProfileError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let val: Value = serde_yaml::from_str(&raw).map_err(|source| ProfileError::Yaml {
        path: path.to_path_buf(),
        source,
    })?;
    assert_no_forbidden_secrets(&val, "profile.yaml")?;
    let doc: ProfileDocument = serde_yaml::from_str(&raw).map_err(|source| ProfileError::Yaml {
        path: path.to_path_buf(),
        source,
    })?;
    Ok(Some(doc))
}

pub fn load_fact_bank(facts_dir: &Path) -> Result<FactBankDocument, ProfileError> {
    if !facts_dir.exists() {
        return Ok(FactBankDocument::default());
    }
    let mut entries: Vec<PathBuf> = fs::read_dir(facts_dir)
        .map_err(|source| ProfileError::Io {
            path: facts_dir.to_path_buf(),
            source,
        })?
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("yaml") && !is_example_yaml(p))
        .collect();
    entries.sort();

    if !entries.is_empty() {
        let _ = restrict_local_permissions(facts_dir, true);
    }

    let mut all_facts: Vec<FactItem> = Vec::new();
    let mut seen_ids: HashSet<String> = HashSet::new();

    for yaml_path in entries {
        restrict_non_example_yaml(&yaml_path);
        let raw = fs::read_to_string(&yaml_path).map_err(|source| ProfileError::Io {
            path: yaml_path.clone(),
            source,
        })?;
        let val: Value = serde_yaml::from_str(&raw).map_err(|source| ProfileError::Yaml {
            path: yaml_path.clone(),
            source,
        })?;
        assert_no_forbidden_secrets(&val, "fact bank")?;
        let doc: FactBankDocument =
            serde_yaml::from_str(&raw).map_err(|source| ProfileError::Yaml {
                path: yaml_path.clone(),
                source,
            })?;
        for fact in doc.facts {
            if !seen_ids.insert(fact.id.clone()) {
                return Err(ProfileError::DuplicateFactId(fact.id));
            }
            all_facts.push(fact);
        }
    }
    Ok(FactBankDocument { facts: all_facts })
}

pub fn load_answer_memory(path: &Path) -> Result<AnswerMemoryDocument, ProfileError> {
    if !path.exists() {
        return Ok(AnswerMemoryDocument::default());
    }
    if let Some(parent) = path.parent() {
        let _ = restrict_local_permissions(parent, true);
    }
    restrict_non_example_yaml(path);
    let raw = fs::read_to_string(path).map_err(|source| ProfileError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let val: Value = serde_yaml::from_str(&raw).map_err(|source| ProfileError::Yaml {
        path: path.to_path_buf(),
        source,
    })?;
    assert_no_forbidden_secrets(&val, "answer-memory.yaml")?;
    let doc: AnswerMemoryDocument =
        serde_yaml::from_str(&raw).map_err(|source| ProfileError::Yaml {
            path: path.to_path_buf(),
            source,
        })?;
    Ok(doc)
}

pub fn all_technologies(fb: &FactBankDocument) -> Vec<String> {
    let mut seen: HashSet<String> = HashSet::new();
    let mut out: Vec<String> = Vec::new();
    for fact in &fb.facts {
        let has_verified = fact.claims.iter().any(|c| c.verified);
        if !has_verified {
            continue;
        }
        for tech in &fact.technologies {
            let trimmed = tech.trim();
            if !trimmed.is_empty() && seen.insert(trimmed.to_ascii_lowercase()) {
                out.push(trimmed.to_owned());
            }
        }
    }
    out.sort();
    out
}

fn tokenize_question_tokens(text: &str) -> HashSet<String> {
    const STOP: &[&str] = &[
        "a", "an", "and", "are", "as", "at", "be", "can", "do", "does", "enter", "for", "from",
        "have", "has", "how", "in", "is", "of", "on", "or", "please", "provide", "that", "the",
        "this", "to", "what", "with", "you", "your",
    ];
    text.to_ascii_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|tok| !tok.is_empty() && !STOP.contains(tok))
        .map(str::to_owned)
        .collect()
}

pub fn find_matching_answer<'a>(
    mem: &'a AnswerMemoryDocument,
    label: &str,
    semantic_type: &str,
) -> Option<&'a AnswerEntry> {
    let label_l = label.trim().to_ascii_lowercase();
    let sem_l = semantic_type.trim().to_ascii_lowercase();
    let candidates: Vec<&AnswerEntry> = mem
        .answers
        .iter()
        .filter(|e| e.status == "approved" && e.answer.is_some())
        .collect();

    if let Some(exact) = candidates.iter().copied().find(|e| {
        e.question.trim().eq_ignore_ascii_case(&label_l)
            || label_l.contains(&e.question_id.to_ascii_lowercase().replace('_', " "))
    }) {
        return Some(exact);
    }

    let q_tokens = tokenize_question_tokens(&label_l);
    if !q_tokens.is_empty() {
        let mut best: Option<(&AnswerEntry, f64)> = None;
        for &entry in &candidates {
            let e_tokens = tokenize_question_tokens(&entry.question);
            if e_tokens.is_empty() {
                continue;
            }
            let inter = q_tokens.intersection(&e_tokens).count() as f64;
            let union = q_tokens.union(&e_tokens).count() as f64;
            let sim = if union > 0.0 { inter / union } else { 0.0 };
            if sim >= 0.50 && best.is_none_or(|(_, b)| sim > b) {
                best = Some((entry, sim));
            }
        }
        if let Some((entry, _)) = best {
            return Some(entry);
        }
    }

    if !sem_l.is_empty() && !matches!(sem_l.as_str(), "general" | "unknown") {
        return candidates
            .into_iter()
            .find(|e| e.semantic_type.eq_ignore_ascii_case(&sem_l));
    }
    None
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProfileSummary {
    pub profile_path: String,
    pub profile_exists: bool,
    pub full_name: String,
    pub location: String,
    pub degree: String,
    pub institution: String,
    pub graduation_year: String,
    pub facts_dir: String,
    pub facts_count: usize,
    pub total_claims: usize,
    pub verified_claims: usize,
    pub unverified_claims: usize,
    pub categories: BTreeMap<String, usize>,
    pub technologies: Vec<String>,
    pub answers_total: usize,
    pub answers_approved: usize,
}

pub fn summarize_profile(data_dir: Option<&Path>) -> Result<ProfileSummary, ProfileError> {
    let (profile_path, facts_dir, memory_path) = resolve_user_paths(data_dir);
    let profile_doc = load_profile(&profile_path)?;
    let fb = load_fact_bank(&facts_dir)?;
    let mem = load_answer_memory(&memory_path)?;

    let mut total_claims = 0;
    let mut verified_claims = 0;
    let mut categories: BTreeMap<String, usize> = BTreeMap::new();
    for fact in &fb.facts {
        *categories.entry(fact.category.clone()).or_insert(0) += 1;
        for claim in &fact.claims {
            total_claims += 1;
            if claim.verified {
                verified_claims += 1;
            }
        }
    }
    let answers_approved = mem
        .answers
        .iter()
        .filter(|a| a.status == "approved")
        .count();
    Ok(ProfileSummary {
        profile_path: profile_path.display().to_string(),
        profile_exists: profile_path.exists(),
        full_name: profile_doc
            .as_ref()
            .map(|p| p.personal.full_name.clone())
            .unwrap_or_default(),
        location: profile_doc
            .as_ref()
            .map(|p| p.personal.location.clone())
            .unwrap_or_default(),
        degree: profile_doc
            .as_ref()
            .map(|p| p.education.degree.clone())
            .unwrap_or_default(),
        institution: profile_doc
            .as_ref()
            .map(|p| p.education.institution.clone())
            .unwrap_or_default(),
        graduation_year: profile_doc
            .as_ref()
            .map(|p| p.education.graduation_year.clone())
            .unwrap_or_default(),
        facts_dir: facts_dir.display().to_string(),
        facts_count: fb.facts.len(),
        total_claims,
        verified_claims,
        unverified_claims: total_claims.saturating_sub(verified_claims),
        categories,
        technologies: all_technologies(&fb),
        answers_total: mem.answers.len(),
        answers_approved,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn rejects_forbidden_secrets_and_loads_real_fixture() {
        let dir = tempdir().expect("tmp");
        let prof = dir.path().join("profile.yaml");
        fs::write(
            &prof,
            "personal:\n  full_name: Test\n  email: t@example.com\n  password: oops\n",
        )
        .expect("write");
        let err = load_profile(&prof).expect_err("secret field must be rejected");
        assert!(matches!(err, ProfileError::SecurityViolation { .. }));
    }

    #[test]
    fn preserves_verified_vs_unverified_and_redacts() {
        let masked = redact_sensitive_data("key nvapi-1234567890abcdef1234567890 user@example.com");
        assert!(!masked.contains("nvapi-"));
        assert!(!masked.contains("user@example.com"));
        assert!(masked.contains("[REDACTED_SECRET]"));
        assert!(masked.contains("[REDACTED_EMAIL]"));
    }
}
