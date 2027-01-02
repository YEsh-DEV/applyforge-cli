#![forbid(unsafe_code)]

use applyforge_domain::{CanonicalFormField, RawJob};
use regex::Regex;
use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::sync::LazyLock;
use std::time::Duration;
use thiserror::Error;
use url::Url;

const USER_AGENT: &str = "ApplyForge-Rust/2.5 (+local-job-assistant)";

#[derive(Debug, Error)]
pub enum SourceError {
    #[error("http request error: {0}")]
    Http(#[from] reqwest::Error),
    #[error("invalid url: {0}")]
    Url(#[from] url::ParseError),
    #[error("{0}")]
    Gated(String),
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LivenessResult {
    pub status: String,
    pub vendor: String,
    pub reason: String,
}

#[derive(Debug, Clone, Default)]
pub struct SearchFilter {
    pub titles: Vec<String>,
    pub locations: Vec<String>,
    pub remote_only: bool,
    pub internship_only: bool,
    pub limit: usize,
}

static TAG_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"<[^>]+>").expect("valid regex"));
static BLOCK_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)<(?:br|p|li|div|h[1-6])[^>]*>").expect("valid regex"));
static SCRIPT_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?is)<(?:script|style)[^>]*>.*?</(?:script|style)>").expect("valid regex")
});
static TITLE_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?is)<title[^>]*>(.*?)</title>").expect("valid regex"));

fn http_client() -> Result<Client, SourceError> {
    Client::builder()
        .user_agent(USER_AGENT)
        .timeout(Duration::from_secs(20))
        .build()
        .map_err(SourceError::from)
}

#[must_use]
pub fn strip_html(raw: &str) -> String {
    let unescaped = raw
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&nbsp;", " ");
    let breaks = BLOCK_RE.replace_all(&unescaped, "\n");
    let no_tags = TAG_RE.replace_all(&breaks, " ");
    no_tags
        .lines()
        .map(|ln| ln.split_whitespace().collect::<Vec<_>>().join(" "))
        .filter(|ln| !ln.is_empty())
        .collect::<Vec<_>>()
        .join("\n")
}

#[must_use]
pub fn parse_ats_board_spec(spec: &str) -> Option<(String, String)> {
    let raw = spec.trim();
    if raw.is_empty() {
        return None;
    }
    for prefix in ["greenhouse:", "lever:", "ashby:"] {
        if raw.to_ascii_lowercase().starts_with(prefix) {
            let slug = raw[prefix.len()..].trim().trim_matches('/');
            if !slug.is_empty() {
                return Some((prefix.trim_end_matches(':').to_owned(), slug.to_owned()));
            }
            return None;
        }
    }
    let parsed = Url::parse(raw).ok()?;
    let host = parsed.host_str()?.to_ascii_lowercase();
    let first = parsed.path_segments()?.find(|s| !s.is_empty())?;
    if host.contains("greenhouse.io") {
        return Some(("greenhouse".to_owned(), first.to_owned()));
    }
    if host.contains("lever.co") {
        return Some(("lever".to_owned(), first.to_owned()));
    }
    if host.contains("ashbyhq.com") {
        return Some(("ashby".to_owned(), first.to_owned()));
    }
    None
}

#[must_use]
pub fn is_internship_title(title: &str) -> bool {
    let lower = title.to_ascii_lowercase();
    lower
        .split(|c: char| !c.is_ascii_alphanumeric() && c != '-')
        .filter(|tok| !tok.is_empty())
        .any(|tok| {
            matches!(
                tok,
                "intern" | "interns" | "internship" | "internships" | "co-op" | "coop"
            )
        })
}

#[must_use]
pub fn matches_search_filter(title: &str, location: &str, filter: &SearchFilter) -> bool {
    let title_l = title.to_ascii_lowercase();
    if filter.internship_only && !is_internship_title(title) {
        return false;
    }
    if !filter.titles.is_empty() {
        let title_ok = filter.titles.iter().any(|wanted| {
            let wl = wanted.to_ascii_lowercase();
            let tokens: Vec<&str> = wl.split_whitespace().filter(|t| t.len() > 2).collect();
            title_l.contains(&wl)
                || (!tokens.is_empty() && tokens.iter().all(|t| title_l.contains(t)))
        });
        if !title_ok {
            return false;
        }
    }
    let loc_l = location.to_ascii_lowercase();
    if filter.remote_only && !loc_l.contains("remote") {
        return false;
    }
    if !filter.locations.is_empty() && !filter.remote_only {
        let loc_ok = filter.locations.iter().any(|wanted| {
            let wl = wanted.trim().to_ascii_lowercase();
            wl.is_empty()
                || wl == "any"
                || wl == "all"
                || loc_l.contains(&wl)
                || loc_l.contains("remote")
        });
        if !loc_ok {
            return false;
        }
    }
    true
}

pub fn fetch_greenhouse_board(slug: &str) -> Result<Vec<RawJob>, SourceError> {
    let client = http_client()?;
    let url = format!("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true");
    let data: Value = client.get(&url).send()?.error_for_status()?.json()?;
    let mut jobs = Vec::new();
    if let Some(arr) = data.get("jobs").and_then(Value::as_array) {
        for item in arr {
            let job_id = item
                .get("id")
                .map(|v| v.to_string())
                .unwrap_or_default()
                .trim_matches('"')
                .to_owned();
            let title = item
                .get("title")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned();
            let loc = item
                .pointer("/location/name")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned();
            let desc = strip_html(item.get("content").and_then(Value::as_str).unwrap_or(""));
            let apply_url = item
                .get("absolute_url")
                .and_then(Value::as_str)
                .map(str::to_owned)
                .unwrap_or_else(|| format!("https://boards.greenhouse.io/{slug}/jobs/{job_id}"));
            jobs.push(RawJob {
                title: title.clone(),
                company: slug.replace('-', " "),
                location: loc,
                salary: None,
                description: if desc.is_empty() { title } else { desc },
                apply_url,
                platform: "greenhouse".to_owned(),
                external_id: format!("gh-{slug}-{job_id}"),
                posted_at: item
                    .get("updated_at")
                    .and_then(Value::as_str)
                    .map(str::to_owned),
            });
        }
    }
    Ok(jobs)
}

pub fn fetch_lever_board(slug: &str) -> Result<Vec<RawJob>, SourceError> {
    let client = http_client()?;
    let url = format!("https://api.lever.co/v0/postings/{slug}?mode=json");
    let data: Value = client.get(&url).send()?.error_for_status()?.json()?;
    let mut jobs = Vec::new();
    if let Some(arr) = data.as_array() {
        for item in arr {
            let job_id = item.get("id").and_then(Value::as_str).unwrap_or("");
            let title = item
                .get("text")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned();
            let loc = item
                .pointer("/categories/location")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned();
            let desc = strip_html(
                item.get("description")
                    .and_then(Value::as_str)
                    .or_else(|| item.get("descriptionPlain").and_then(Value::as_str))
                    .unwrap_or(""),
            );
            let apply_url = item
                .get("hostedUrl")
                .and_then(Value::as_str)
                .map(str::to_owned)
                .unwrap_or_else(|| format!("https://jobs.lever.co/{slug}/{job_id}"));
            jobs.push(RawJob {
                title: title.clone(),
                company: slug.replace('-', " "),
                location: loc,
                salary: None,
                description: if desc.is_empty() { title } else { desc },
                apply_url,
                platform: "lever".to_owned(),
                external_id: format!("lever-{slug}-{job_id}"),
                posted_at: item.get("createdAt").map(|v| v.to_string()),
            });
        }
    }
    Ok(jobs)
}

pub fn fetch_ashby_board(slug: &str) -> Result<Vec<RawJob>, SourceError> {
    let client = http_client()?;
    let url = format!("https://api.ashbyhq.com/posting-api/job-board/{slug}");
    let data: Value = client.get(&url).send()?.error_for_status()?.json()?;
    let mut jobs = Vec::new();
    if let Some(arr) = data.get("jobs").and_then(Value::as_array) {
        for item in arr {
            let job_id = item.get("id").and_then(Value::as_str).unwrap_or("");
            let title = item
                .get("title")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned();
            let is_remote = item
                .get("isRemote")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let loc = item
                .get("location")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .map(str::to_owned)
                .unwrap_or_else(|| {
                    if is_remote {
                        "Remote".to_owned()
                    } else {
                        String::new()
                    }
                });
            let desc = strip_html(
                item.get("descriptionHtml")
                    .and_then(Value::as_str)
                    .or_else(|| item.get("descriptionPlain").and_then(Value::as_str))
                    .unwrap_or(""),
            );
            let apply_url = item
                .get("jobUrl")
                .and_then(Value::as_str)
                .map(str::to_owned)
                .unwrap_or_else(|| format!("https://jobs.ashbyhq.com/{slug}/{job_id}"));
            jobs.push(RawJob {
                title: title.clone(),
                company: slug.replace('-', " "),
                location: loc,
                salary: None,
                description: if desc.is_empty() { title } else { desc },
                apply_url,
                platform: "ashby".to_owned(),
                external_id: format!("ashby-{slug}-{job_id}"),
                posted_at: item
                    .get("publishedAt")
                    .and_then(Value::as_str)
                    .map(str::to_owned),
            });
        }
    }
    Ok(jobs)
}

pub fn search_public_ats_boards(boards: &[String], filter: &SearchFilter) -> Vec<RawJob> {
    let mut out = Vec::new();
    let max_n = if filter.limit == 0 { 50 } else { filter.limit };
    for spec in boards {
        if out.len() >= max_n {
            break;
        }
        let Some((ats, slug)) = parse_ats_board_spec(spec) else {
            continue;
        };
        let fetched = match ats.as_str() {
            "greenhouse" => fetch_greenhouse_board(&slug),
            "lever" => fetch_lever_board(&slug),
            "ashby" => fetch_ashby_board(&slug),
            _ => continue,
        };
        if let Ok(list) = fetched {
            for job in list {
                if out.len() >= max_n {
                    break;
                }
                if matches_search_filter(&job.title, &job.location, filter) {
                    out.push(job);
                }
            }
        }
    }
    out
}

fn host_company_slug(host: &str) -> String {
    let stripped = host
        .trim_start_matches("www.")
        .trim_start_matches("careers.")
        .trim_start_matches("jobs.");
    stripped.split('.').next().unwrap_or("company").to_owned()
}

pub fn fetch_job_from_url(url_str: &str) -> Result<RawJob, SourceError> {
    let parsed = Url::parse(url_str)?;
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    let parts: Vec<&str> = parsed
        .path_segments()
        .map(|s| s.filter(|p| !p.is_empty()).collect())
        .unwrap_or_default();
    let client = http_client()?;

    // Direct Greenhouse board URL or custom-domain ?gh_jid=
    let gh_jid = parsed
        .query_pairs()
        .find(|(k, _)| k == "gh_jid")
        .map(|(_, v)| v.into_owned());

    if host.contains("greenhouse.io") && parts.len() >= 3 && parts[1] == "jobs" {
        let (slug, job_id) = (parts[0], parts[2]);
        let api_url = format!("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}");
        let data: Value = client.get(&api_url).send()?.error_for_status()?.json()?;
        return Ok(parse_greenhouse_job_json(&data, slug, job_id, url_str));
    }

    if let Some(jid) = gh_jid.filter(|s| !s.is_empty()) {
        let slug = if host.contains("greenhouse.io") && !parts.is_empty() {
            parts[0].to_owned()
        } else {
            host_company_slug(&host)
        };
        let api_url = format!("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}");
        if let Ok(resp) = client.get(&api_url).send()
            && resp.status().is_success()
            && let Ok(data) = resp.json::<Value>()
        {
            return Ok(parse_greenhouse_job_json(&data, &slug, &jid, url_str));
        }
    }

    // Lever direct job URL
    if host.contains("lever.co") && parts.len() >= 2 {
        let (slug, job_id) = (parts[0], parts[1]);
        let api_url = format!("https://api.lever.co/v0/postings/{slug}/{job_id}");
        let data: Value = client.get(&api_url).send()?.error_for_status()?.json()?;
        let mut sections = Vec::new();
        let base = strip_html(
            data.get("description")
                .and_then(Value::as_str)
                .or_else(|| data.get("descriptionPlain").and_then(Value::as_str))
                .unwrap_or(""),
        );
        if !base.is_empty() {
            sections.push(base);
        }
        if let Some(lists) = data.get("lists").and_then(Value::as_array) {
            for lst in lists {
                let heading = lst.get("text").and_then(Value::as_str).unwrap_or("").trim();
                let content = strip_html(lst.get("content").and_then(Value::as_str).unwrap_or(""));
                if !heading.is_empty() || !content.is_empty() {
                    sections.push(format!("{heading}\n{content}").trim().to_owned());
                }
            }
        }
        return Ok(RawJob {
            title: data
                .get("text")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned(),
            company: slug.replace('-', " "),
            location: data
                .pointer("/categories/location")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned(),
            salary: None,
            description: sections.join("\n\n"),
            apply_url: data
                .get("hostedUrl")
                .and_then(Value::as_str)
                .unwrap_or(url_str)
                .to_owned(),
            platform: "lever".to_owned(),
            external_id: format!("lever-{slug}-{job_id}"),
            posted_at: data.get("createdAt").map(|v| v.to_string()),
        });
    }

    // Ashby direct job URL
    if host.contains("ashbyhq.com") && parts.len() >= 2 {
        let slug = parts[0];
        let job_id = parts[1].trim_end_matches("/application");
        if let Ok(jobs) = fetch_ashby_board(slug)
            && let Some(found) = jobs.into_iter().find(|j| {
                j.external_id.ends_with(&format!("-{job_id}"))
                    || j.apply_url
                        .trim_end_matches('/')
                        .ends_with(&format!("/{job_id}"))
            })
        {
            return Ok(found);
        }
    }

    // Workable direct job/apply URL
    if host.contains("workable.com") && parts.len() >= 3 && parts[1] == "j" {
        let account = parts[0];
        let shortcode = parts[2];
        let api_url =
            format!("https://apply.workable.com/api/v2/accounts/{account}/jobs/{shortcode}");
        let resp = client.get(&api_url).send()?;
        let status = resp.status().as_u16();
        if matches!(status, 401 | 403 | 429) {
            return Err(SourceError::Gated(format!(
                "Workable returned HTTP {status}; open URL manually and pass --jd-file."
            )));
        }
        let data: Value = resp.error_for_status()?.json()?;
        let title = data
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("Job Posting")
            .to_owned();
        let city = data
            .pointer("/location/city")
            .and_then(Value::as_str)
            .unwrap_or("");
        let country = data
            .pointer("/location/country")
            .and_then(Value::as_str)
            .unwrap_or("");
        let loc = match (city.is_empty(), country.is_empty()) {
            (false, false) => format!("{city}, {country}"),
            (false, true) => city.to_owned(),
            (true, false) => country.to_owned(),
            (true, true) => String::new(),
        };
        let sections: Vec<String> = ["description", "requirements", "benefits"]
            .into_iter()
            .filter_map(|k| data.get(k).and_then(Value::as_str))
            .map(strip_html)
            .filter(|s| !s.is_empty())
            .collect();
        let clean_brand = account
            .split("-dot-")
            .next()
            .unwrap_or(account)
            .replace('-', " ");
        let mut chars = clean_brand.chars();
        let brand_name = match chars.next() {
            Some(c) => format!("{}{}", c.to_uppercase(), chars.as_str()),
            None => clean_brand,
        };
        return Ok(RawJob {
            title,
            company: brand_name,
            location: loc,
            salary: None,
            description: sections.join("\n\n"),
            apply_url: format!("https://apply.workable.com/{account}/j/{shortcode}/apply/"),
            platform: "workable".to_owned(),
            external_id: data
                .get("shortcode")
                .and_then(Value::as_str)
                .map(str::to_owned)
                .unwrap_or_else(|| shortcode.to_owned()),
            posted_at: data
                .get("published")
                .and_then(Value::as_str)
                .map(str::to_owned),
        });
    }

    // Generic accessible webpage (no anti-bot bypass)
    let resp = client.get(url_str).send()?;
    let status = resp.status().as_u16();
    if matches!(status, 401 | 403 | 429) {
        return Err(SourceError::Gated(format!(
            "Portal returned HTTP {status} (login or verification gate). Open the URL in your browser and pass --jd-file."
        )));
    }
    let body = resp.error_for_status()?.text()?;
    let lower = body.to_ascii_lowercase();
    if [
        "cf-browser-verification",
        "just a moment...",
        "g-recaptcha",
        "turnstile",
    ]
    .iter()
    .any(|m| lower.contains(m))
    {
        return Err(SourceError::Gated(
            "Page is protected by an anti-bot/CAPTCHA gate. Open it in your browser and supply --jd-file."
                .to_owned(),
        ));
    }

    let title = TITLE_RE
        .captures(&body)
        .and_then(|c| c.get(1))
        .map(|m| strip_html(m.as_str()))
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "Job Posting".to_owned());
    let cleaned_body = strip_html(&SCRIPT_RE.replace_all(&body, " "));
    let mut hasher = Sha256::new();
    hasher.update(url_str.as_bytes());
    let short_hash = &hex::encode(hasher.finalize())[..12];

    Ok(RawJob {
        title: title.chars().take(120).collect(),
        company: host_company_slug(&host),
        location: String::new(),
        salary: None,
        description: cleaned_body.chars().take(12000).collect(),
        apply_url: url_str.to_owned(),
        platform: "web_ats".to_owned(),
        external_id: format!("web-{short_hash}"),
        posted_at: None,
    })
}

fn parse_greenhouse_job_json(data: &Value, slug: &str, job_id: &str, fallback_url: &str) -> RawJob {
    RawJob {
        title: data
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
        company: data
            .get("company_name")
            .and_then(Value::as_str)
            .map(str::to_owned)
            .unwrap_or_else(|| slug.replace('-', " ")),
        location: data
            .pointer("/location/name")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
        salary: None,
        description: strip_html(data.get("content").and_then(Value::as_str).unwrap_or("")),
        apply_url: data
            .get("absolute_url")
            .and_then(Value::as_str)
            .unwrap_or(fallback_url)
            .to_owned(),
        platform: "greenhouse".to_owned(),
        external_id: format!("gh-{slug}-{job_id}"),
        posted_at: data
            .get("updated_at")
            .and_then(Value::as_str)
            .map(str::to_owned),
    }
}

pub fn fetch_public_ats_questions(url_str: &str) -> Vec<CanonicalFormField> {
    let Ok(parsed) = Url::parse(url_str) else {
        return Vec::new();
    };
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    let parts: Vec<&str> = parsed
        .path_segments()
        .map(|s| s.filter(|p| !p.is_empty()).collect())
        .unwrap_or_default();
    let gh_jid = parsed
        .query_pairs()
        .find(|(k, _)| k == "gh_jid")
        .map(|(_, v)| v.into_owned())
        .unwrap_or_default();

    if (host.contains("greenhouse.io") && !parts.is_empty()) || !gh_jid.is_empty() {
        let slug = if host.contains("greenhouse.io") && !parts.is_empty() {
            parts[0].to_owned()
        } else {
            host_company_slug(&host)
        };
        let job_id = if host.contains("greenhouse.io") && parts.len() >= 3 && parts[1] == "jobs" {
            parts[2].to_owned()
        } else {
            gh_jid
        };
        if !slug.is_empty()
            && !job_id.is_empty()
            && let Ok(client) = http_client()
        {
            let api_url = format!(
                "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}?questions=true"
            );
            if let Ok(resp) = client.get(&api_url).send()
                && resp.status().is_success()
                && let Ok(data) = resp.json::<Value>()
                && let Some(qs) = data.get("questions").and_then(Value::as_array)
            {
                return qs
                    .iter()
                    .enumerate()
                    .map(|(idx, q)| {
                        let label = q
                            .get("label")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .trim()
                            .to_owned();
                        let required = q.get("required").and_then(Value::as_bool).unwrap_or(false);
                        let first = q
                            .get("fields")
                            .and_then(Value::as_array)
                            .and_then(|a| a.first());
                        let raw_type = first
                            .and_then(|f| f.get("type"))
                            .and_then(Value::as_str)
                            .unwrap_or("input_text");
                        let options: Vec<String> = first
                            .and_then(|f| f.get("values"))
                            .and_then(Value::as_array)
                            .into_iter()
                            .flatten()
                            .filter_map(|v| {
                                v.get("label")
                                    .or_else(|| v.get("value"))
                                    .and_then(Value::as_str)
                                    .map(|s| s.trim().to_owned())
                            })
                            .filter(|s| !s.is_empty())
                            .collect();
                        let field_type = if !options.is_empty() {
                            "select"
                        } else if raw_type.contains("file") {
                            "file"
                        } else {
                            "text"
                        };
                        let name = first
                            .and_then(|f| f.get("name"))
                            .and_then(Value::as_str)
                            .map(str::to_owned)
                            .filter(|s| !s.is_empty())
                            .unwrap_or_else(|| format!("q_{}", idx + 1));
                        CanonicalFormField {
                            name,
                            label,
                            field_type: field_type.to_owned(),
                            required,
                            options,
                            max_length: None,
                            taxonomy_category: String::new(),
                            sensitive: false,
                        }
                    })
                    .collect();
            }
        }
    }

    if host.contains("lever.co") && parts.len() >= 2 {
        return vec![
            CanonicalFormField {
                name: "name".to_owned(),
                label: "Full name".to_owned(),
                field_type: "text".to_owned(),
                required: true,
                options: vec![],
                max_length: None,
                taxonomy_category: String::new(),
                sensitive: false,
            },
            CanonicalFormField {
                name: "email".to_owned(),
                label: "Email".to_owned(),
                field_type: "email".to_owned(),
                required: true,
                options: vec![],
                max_length: None,
                taxonomy_category: String::new(),
                sensitive: false,
            },
            CanonicalFormField {
                name: "phone".to_owned(),
                label: "Phone".to_owned(),
                field_type: "text".to_owned(),
                required: false,
                options: vec![],
                max_length: None,
                taxonomy_category: String::new(),
                sensitive: false,
            },
            CanonicalFormField {
                name: "urls[LinkedIn]".to_owned(),
                label: "LinkedIn URL".to_owned(),
                field_type: "url".to_owned(),
                required: false,
                options: vec![],
                max_length: None,
                taxonomy_category: String::new(),
                sensitive: false,
            },
            CanonicalFormField {
                name: "urls[GitHub]".to_owned(),
                label: "GitHub / Portfolio URL".to_owned(),
                field_type: "url".to_owned(),
                required: false,
                options: vec![],
                max_length: None,
                taxonomy_category: String::new(),
                sensitive: false,
            },
            CanonicalFormField {
                name: "comments".to_owned(),
                label: "Additional information".to_owned(),
                field_type: "textarea".to_owned(),
                required: false,
                options: vec![],
                max_length: None,
                taxonomy_category: String::new(),
                sensitive: false,
            },
        ];
    }

    Vec::new()
}

pub fn check_job_liveness(url_str: &str) -> LivenessResult {
    let Ok(parsed) = Url::parse(url_str) else {
        return LivenessResult {
            status: "unclear".to_owned(),
            vendor: "unknown".to_owned(),
            reason: "Invalid URL".to_owned(),
        };
    };
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    let vendor = if host.contains("greenhouse") {
        "greenhouse"
    } else if host.contains("lever.co") {
        "lever"
    } else if host.contains("ashbyhq") {
        "ashby"
    } else if host.contains("workday") {
        "workday"
    } else {
        "generic"
    };

    match http_client().and_then(|c| c.get(url_str).send().map_err(SourceError::from)) {
        Ok(resp) => {
            let code = resp.status().as_u16();
            if matches!(code, 404 | 410) {
                return LivenessResult {
                    status: "closed".to_owned(),
                    vendor: vendor.to_owned(),
                    reason: format!("HTTP {code}"),
                };
            }
            if matches!(code, 401 | 403 | 429) {
                return LivenessResult {
                    status: "unclear".to_owned(),
                    vendor: vendor.to_owned(),
                    reason: format!("HTTP {code} access/rate gate"),
                };
            }
            LivenessResult {
                status: "open".to_owned(),
                vendor: vendor.to_owned(),
                reason: format!("HTTP {code}"),
            }
        }
        Err(e) => LivenessResult {
            status: "unclear".to_owned(),
            vendor: vendor.to_owned(),
            reason: e.to_string(),
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_ats_specs_and_matches_filters() {
        assert_eq!(
            parse_ats_board_spec("greenhouse:cloudflare"),
            Some(("greenhouse".into(), "cloudflare".into()))
        );
        assert_eq!(
            parse_ats_board_spec("https://jobs.ashbyhq.com/notion"),
            Some(("ashby".into(), "notion".into()))
        );
        let filter = SearchFilter {
            titles: vec!["Software Engineer".into()],
            locations: vec!["Remote".into()],
            remote_only: false,
            internship_only: true,
            limit: 10,
        };
        assert!(matches_search_filter(
            "Software Engineer Intern",
            "Remote",
            &filter
        ));
        assert!(matches_search_filter(
            "Software Engineer Internship",
            "Remote",
            &filter
        ));
        assert!(!matches_search_filter(
            "Senior Internal Auditor",
            "Remote",
            &filter
        ));
        assert!(!matches_search_filter(
            "International Software Engineer",
            "Remote",
            &filter
        ));
        assert!(!matches_search_filter(
            "Senior Staff Engineer",
            "Remote",
            &filter
        ));
    }
}
