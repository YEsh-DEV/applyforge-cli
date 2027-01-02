#![forbid(unsafe_code)]

use applyforge_domain::FactBankDocument;
use applyforge_profile::{all_technologies, redact_sensitive_data};
use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::time::Duration;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum LlmError {
    #[error(
        "remote llm disabled by privacy setting (set APPLYFORGE_ALLOW_REMOTE_LLM=true to enable)"
    )]
    RemoteDisabled,
    #[error(
        "no remote llm api key configured (set NVIDIA_API_KEY, GEMINI_API_KEY, OPENAI_API_KEY, or ANTHROPIC_API_KEY)"
    )]
    NoProviderKey,
    #[error("all llm providers failed: {0}")]
    AllFailed(String),
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct RemoteLlmConsent {
    pub allow_remote_llm: bool,
    pub strip_contact_pii: bool,
}

impl RemoteLlmConsent {
    #[must_use]
    pub fn from_env() -> Self {
        let allowed = std::env::var("APPLYFORGE_ALLOW_REMOTE_LLM")
            .map(|v| matches!(v.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
            .unwrap_or(false);
        Self {
            allow_remote_llm: allowed,
            strip_contact_pii: true,
        }
    }
}

/// Sanitized payload guaranteed to contain zero email, phone, street address,
/// secrets, or sensitive screening answers.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SanitizedLlmPayload {
    pub role_title: String,
    pub company: String,
    pub job_description: String,
    pub candidate_placeholder_name: String,
    pub verified_facts: Vec<String>,
    pub verified_technologies: Vec<String>,
}

impl SanitizedLlmPayload {
    #[must_use]
    pub fn from_grounded(
        role_title: &str,
        company: &str,
        jd: &str,
        facts: &FactBankDocument,
    ) -> Self {
        let verified_facts: Vec<String> = facts
            .facts
            .iter()
            .filter(|f| !matches!(f.category.as_str(), "education"))
            .flat_map(|f| {
                f.claims.iter().filter(|c| c.verified).map(move |c| {
                    format!("[{}] {}: {}", c.id, f.title, redact_sensitive_data(&c.text))
                })
            })
            .collect();
        Self {
            role_title: role_title.to_owned(),
            company: company.to_owned(),
            job_description: redact_sensitive_data(jd),
            candidate_placeholder_name: "[CANDIDATE_NAME]".to_owned(),
            verified_facts,
            verified_technologies: all_technologies(facts),
        }
    }
}

#[derive(Debug, Clone)]
pub struct ProviderCandidate {
    pub provider: String,
    pub model: String,
    api_key: String,
}

#[must_use]
pub fn resolve_providers_from_lookup<F>(lookup: F) -> Vec<ProviderCandidate>
where
    F: Fn(&str) -> Option<String>,
{
    let non_empty = |key: &str| {
        lookup(key)
            .map(|v| v.trim().to_owned())
            .filter(|v| !v.is_empty())
    };
    let mut out = Vec::new();
    if let Some(api_key) = non_empty("NVIDIA_API_KEY") {
        let model = non_empty("NVIDIA_MODEL").unwrap_or_else(|| "qwen/qwen4-35b-a3b".to_owned());
        out.push(ProviderCandidate {
            provider: "nvidia".to_owned(),
            model,
            api_key,
        });
    }
    if let Some(api_key) = non_empty("GEMINI_API_KEY") {
        out.push(ProviderCandidate {
            provider: "google".to_owned(),
            model: "gemini-2.5-flash".to_owned(),
            api_key,
        });
    }
    if let Some(api_key) = non_empty("OPENAI_API_KEY") {
        out.push(ProviderCandidate {
            provider: "openai".to_owned(),
            model: "gpt-4o-mini".to_owned(),
            api_key,
        });
    }
    out
}

#[must_use]
pub fn resolve_providers_from_env() -> Vec<ProviderCandidate> {
    resolve_providers_from_lookup(|key| std::env::var(key).ok())
}

pub fn generate_with_sanitized_fallback(
    payload: &SanitizedLlmPayload,
    instruction: &str,
    consent: RemoteLlmConsent,
) -> Result<(String, String, String), LlmError> {
    if !consent.allow_remote_llm {
        return Err(LlmError::RemoteDisabled);
    }
    let providers = resolve_providers_from_env();
    if providers.is_empty() {
        return Err(LlmError::NoProviderKey);
    }
    let serialized = serde_json::to_string_pretty(payload).unwrap_or_default();
    let prompt = format!(
        "{instruction}\n\nKeep [CANDIDATE_NAME] placeholder. Use ONLY verified_facts.\n\n{serialized}"
    );
    let client = Client::builder()
        .timeout(Duration::from_secs(45))
        .build()
        .map_err(|e| LlmError::AllFailed(redact_sensitive_data(&e.to_string())))?;

    let mut errs = Vec::new();
    for cand in providers {
        let res = match cand.provider.as_str() {
            "nvidia" | "openai" => {
                let endpoint = if cand.provider == "nvidia" {
                    "https://integrate.api.nvidia.com/v1/chat/completions"
                } else {
                    "https://api.openai.com/v1/chat/completions"
                };
                client
                    .post(endpoint)
                    .bearer_auth(&cand.api_key)
                    .json(&json!({
                        "model": cand.model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.2
                    }))
                    .send()
                    .and_then(|r| r.error_for_status())
                    .and_then(|r| r.json::<Value>())
                    .map(|v| {
                        v.pointer("/choices/0/message/content")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_owned()
                    })
            }
            _ => {
                let url = format!(
                    "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent",
                    cand.model
                );
                client
                    .post(&url)
                    .header("x-goog-api-key", &cand.api_key)
                    .json(&json!({
                        "contents": [{"parts": [{"text": prompt}]}]
                    }))
                    .send()
                    .and_then(|r| r.error_for_status())
                    .and_then(|r| r.json::<Value>())
                    .map(|v| {
                        v.pointer("/candidates/0/content/parts/0/text")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_owned()
                    })
            }
        };

        match res {
            Ok(txt) if !txt.trim().is_empty() => return Ok((txt, cand.provider, cand.model)),
            Ok(_) => errs.push(format!("{} returned empty text", cand.provider)),
            Err(e) => errs.push(format!(
                "{}: {}",
                cand.provider,
                redact_sensitive_data(&e.to_string())
            )),
        }
    }
    Err(LlmError::AllFailed(errs.join(" | ")))
}

#[cfg(test)]
mod tests {
    use super::*;
    use applyforge_domain::{FactClaim, FactItem};

    #[test]
    fn sanitized_payload_excludes_contact_pii_and_respects_consent() {
        let fb = FactBankDocument {
            facts: vec![FactItem {
                id: "PROJ_1".into(),
                category: "project".into(),
                title: "Queue".into(),
                company: String::new(),
                institution: String::new(),
                location: String::new(),
                dates: "2026".into(),
                technologies: vec!["Rust".into()],
                claims: vec![FactClaim {
                    id: "C1".into(),
                    text: "Reach candidate at secret@example.com or +91 9876543210".into(),
                    evidence: vec![],
                    verified: true,
                }],
            }],
        };
        let payload = SanitizedLlmPayload::from_grounded("SWE", "Acme", "JD", &fb);
        let serialized = serde_json::to_string(&payload).expect("json");
        assert!(!serialized.contains("secret@example.com"));
        assert!(!serialized.contains("9876543210"));
        let err = generate_with_sanitized_fallback(
            &payload,
            "Draft",
            RemoteLlmConsent {
                allow_remote_llm: false,
                strip_contact_pii: true,
            },
        )
        .expect_err("must block without consent");
        assert!(matches!(err, LlmError::RemoteDisabled));
    }

    #[test]
    fn resolves_provider_priority_and_nvidia_model_override() {
        let providers = resolve_providers_from_lookup(|k| match k {
            "NVIDIA_API_KEY" => Some("  nvapi-fake-test-key  ".into()),
            "NVIDIA_MODEL" => Some("meta/llama-3.1-70b-instruct".into()),
            "GEMINI_API_KEY" => Some("gemini-fake-test-key".into()),
            "OPENAI_API_KEY" => Some("   ".into()),
            _ => None,
        });
        assert_eq!(providers.len(), 2);
        assert_eq!(providers[0].provider, "nvidia");
        assert_eq!(providers[0].model, "meta/llama-3.1-70b-instruct");
        assert_eq!(providers[1].provider, "google");
        assert_eq!(providers[1].model, "gemini-2.5-flash");
    }
}
