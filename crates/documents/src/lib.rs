#![forbid(unsafe_code)]

use applyforge_domain::{
    AnswerMemoryDocument, CompanyResearchReport, FactBankDocument, FactItem, ProfileDocument,
    TailoredBullet, TailoredDocumentBundle, VerificationIssue, VerificationReport, VisualQAReport,
};
use applyforge_policy::sha256_bytes;
use applyforge_profile::{all_technologies, restrict_local_permissions};
use chrono::Local;
use image::GenericImageView;
use lopdf::Document as LopdfDocument;
use minijinja::syntax::SyntaxConfig;
use minijinja::{Environment, context};
use regex::Regex;
use serde::Serialize;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::LazyLock;
use tempfile::tempdir;
use thiserror::Error;

pub const AVAILABLE_TEMPLATES: &[&str] = &["classic", "modern", "academic", "minimal"];

#[derive(Debug, Error)]
pub enum DocumentError {
    #[error("unknown LaTeX template '{0}'")]
    UnknownTemplate(String),
    #[error("i/o error: {0}")]
    Io(#[from] std::io::Error),
    #[error("template error: {0}")]
    Template(#[from] minijinja::Error),
}

static YEAR_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b(19\d{2}|20\d{2})\b").expect("regex"));
static HTML_COMMENT_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"<!--.*?-->").expect("regex"));
static GRAD_PHRASE_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)(?:class of|expected(?:\s+graduation)?|graduat(?:ing|ed|ion)?(?:\s+in)?)\s*[:\-]?\s*(20\d{2})")
        .expect("regex")
});
static DATE_RANGE_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)(?:19\d{2}|20\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},?\s+)?20\d{2})\s*[-–—]+\s*(present|current|expected|(?:19|20)\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4})")
        .expect("regex")
});
static LETTER_DATE_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2},?\s+\d{4}\b")
        .expect("regex")
});
static URL_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"https?://\S+").expect("regex"));
static EMAIL_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b").expect("regex")
});
static PHONE_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}|\d{10})")
        .expect("regex")
});
static TECH_VER_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\bv?\d+(?:\.\d+)+\b").expect("regex"));
static PERCENT_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b(\d+(?:\.\d+)?)\s*%").expect("regex"));
static PLACEHOLDER_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"(?i)\[(?:company|role|position|your name|hiring manager|x|metric|date)\]|(?:TODO|TBD)\b",
    )
    .expect("regex")
});
static TECH_TOK_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"[A-Za-z][A-Za-z0-9+#./-]*").expect("regex"));

const KNOWN_TECHS: &[&str] = &[
    "python",
    "java",
    "c++",
    "sql",
    "javascript",
    "typescript",
    "spring boot",
    "springboot",
    "fastapi",
    "rest",
    "rest apis",
    "kafka",
    "redis",
    "jwt",
    "microservices",
    "postgresql",
    "sqlite",
    "neo4j",
    "chromadb",
    "aws",
    "ec2",
    "s3",
    "docker",
    "git",
    "github actions",
    "ci/cd",
    "junit",
    "testcontainers",
    "k6",
    "react",
    "webrtc",
    "sse",
    "pytorch",
    "onnx",
    "scikit-learn",
    "rag",
    "graphrag",
    "lightrag",
    "livekit",
    "mediapipe",
    "opencv",
    "bm25",
    "sentencetransformers",
    "deepgram",
    "gemini",
    "sarvam ai",
    "raspberry pi 5",
    "html",
    "css",
];

fn month_num(tok: &str) -> u32 {
    match &tok.to_ascii_lowercase()[..tok.len().min(3)] {
        "jan" => 1,
        "feb" => 2,
        "mar" => 3,
        "apr" => 4,
        "may" => 5,
        "jun" => 6,
        "jul" => 7,
        "aug" => 8,
        "sep" => 9,
        "oct" => 10,
        "nov" => 11,
        "dec" => 12,
        _ => 1,
    }
}

fn date_sort_key(dates: &str) -> (u32, u32) {
    let lower = dates.to_ascii_lowercase();
    if lower.contains("present") || lower.contains("current") {
        return (9999, 12);
    }
    let last_year = YEAR_RE
        .find_iter(dates)
        .filter_map(|m| m.as_str().parse::<u32>().ok())
        .last()
        .unwrap_or(0);
    let mut last_month = 12;
    for tok in dates.split(|c: char| !c.is_ascii_alphabetic()) {
        if tok.len() >= 3
            && matches!(
                &tok.to_ascii_lowercase()[..3],
                "jan"
                    | "feb"
                    | "mar"
                    | "apr"
                    | "may"
                    | "jun"
                    | "jul"
                    | "aug"
                    | "sep"
                    | "oct"
                    | "nov"
                    | "dec"
            )
        {
            last_month = month_num(tok);
        }
    }
    (last_year, last_month)
}

#[derive(Debug, Clone, Serialize)]
struct EduCtx {
    institution: String,
    location: String,
    degree: String,
    dates: String,
}

#[derive(Debug, Clone, Serialize)]
struct SkillCtx {
    category: String,
    entries: String,
}

#[derive(Debug, Clone, Serialize)]
struct RoleCtx {
    title: String,
    dates: String,
    bullets: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
struct ExpCtx {
    company: String,
    location: String,
    roles: Vec<RoleCtx>,
}

#[derive(Debug, Clone, Serialize)]
struct ProjCtx {
    name: String,
    dates: String,
    bullets: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
struct CertCtx {
    text: String,
}

#[derive(Debug, Clone)]
pub struct GeneratedPackagePaths {
    pub resume_md_path: PathBuf,
    pub resume_tex_path: PathBuf,
    pub resume_pdf_path: PathBuf,
    pub resume_compiler: String,
    pub cover_letter_txt_path: Option<PathBuf>,
    pub cover_letter_tex_path: Option<PathBuf>,
    pub cover_letter_pdf_path: Option<PathBuf>,
    pub cover_letter_compiler: Option<String>,
    pub resume_sha256: String,
    pub cover_letter_sha256: String,
}

#[must_use]
pub fn detect_latex_compiler() -> Option<String> {
    for bin in ["pdflatex", "tectonic", "xelatex", "lualatex"] {
        if Command::new("which")
            .arg(bin)
            .output()
            .is_ok_and(|o| o.status.success())
        {
            return Some(bin.to_owned());
        }
    }
    if let Ok(home) = std::env::var("HOME") {
        let local_tex = PathBuf::from(home).join(".local/bin/tectonic");
        if local_tex.is_file() {
            return Some(local_tex.display().to_string());
        }
    }
    None
}

fn latex_escape(s: &str) -> String {
    s.replace('\\', r"\textbackslash{}")
        .replace('&', r"\&")
        .replace('%', r"\%")
        .replace('$', r"\$")
        .replace('#', r"\#")
        .replace('_', r"\_")
        .replace('{', r"\{")
        .replace('}', r"\}")
        .replace('–', "--")
        .replace('—', "---")
        .replace('·', r"$\cdot$")
}

pub fn build_grounded_resume_and_cover_letter(
    profile: Option<&ProfileDocument>,
    fact_bank: &FactBankDocument,
    company: &str,
    job_title: &str,
    description: &str,
    research: Option<&CompanyResearchReport>,
) -> (String, String, Vec<TailoredBullet>) {
    let name = profile
        .map(|p| p.personal.full_name.as_str())
        .filter(|s| !s.is_empty())
        .unwrap_or("Candidate");
    let email = profile.map(|p| p.personal.email.as_str()).unwrap_or("");
    let phone = profile.map(|p| p.personal.phone.as_str()).unwrap_or("");
    let location = profile.map(|p| p.personal.location.as_str()).unwrap_or("");
    let linkedin = profile
        .map(|p| p.personal.linkedin_url.as_str())
        .unwrap_or("");
    let portfolio = profile
        .map(|p| p.personal.portfolio_url.as_str())
        .unwrap_or("");

    let contacts: Vec<&str> = [email, phone, location, linkedin, portfolio]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect();

    let desc_l = description.to_ascii_lowercase();
    let verified_facts: Vec<&FactItem> = fact_bank
        .facts
        .iter()
        .filter(|f| f.claims.iter().any(|c| c.verified))
        .collect();

    let mut exp_facts: Vec<&FactItem> = verified_facts
        .iter()
        .copied()
        .filter(|f| f.category == "experience")
        .collect();
    exp_facts.sort_by(|a, b| {
        date_sort_key(&b.dates)
            .cmp(&date_sort_key(&a.dates))
            .then(a.id.cmp(&b.id))
    });
    exp_facts.truncate(3);

    let mut proj_facts: Vec<&FactItem> = verified_facts
        .iter()
        .copied()
        .filter(|f| f.category == "project")
        .collect();
    proj_facts.sort_by(|a, b| {
        let hits_b = b
            .technologies
            .iter()
            .filter(|t| desc_l.contains(&t.to_ascii_lowercase()))
            .count();
        let hits_a = a
            .technologies
            .iter()
            .filter(|t| desc_l.contains(&t.to_ascii_lowercase()))
            .count();
        date_sort_key(&b.dates)
            .cmp(&date_sort_key(&a.dates))
            .then(hits_b.cmp(&hits_a))
            .then(a.id.cmp(&b.id))
    });
    proj_facts.truncate(3);

    let edu_facts: Vec<&FactItem> = verified_facts
        .iter()
        .copied()
        .filter(|f| f.category == "education")
        .collect();

    let all_tech = all_technologies(fact_bank);
    let mut prioritized_tech: Vec<String> = all_tech
        .iter()
        .filter(|t| desc_l.contains(&t.to_ascii_lowercase()))
        .cloned()
        .collect();
    for t in &all_tech {
        if !prioritized_tech.contains(t) {
            prioritized_tech.push(t.clone());
        }
    }
    prioritized_tech.truncate(14);

    let role_line = if job_title.is_empty() {
        "Software Engineer"
    } else {
        job_title
    };
    let tech_focus = if prioritized_tech.is_empty() {
        "software engineering".to_owned()
    } else {
        prioritized_tech
            .iter()
            .take(6)
            .cloned()
            .collect::<Vec<_>>()
            .join(", ")
    };

    let edu_summary = profile
        .map(|p| {
            let mut s = p.education.degree.clone();
            if !p.education.specialization.is_empty() {
                s = format!("{s} in {}", p.education.specialization);
            }
            if !p.education.institution.is_empty() {
                s = format!("{s} at {}", p.education.institution);
            }
            s
        })
        .unwrap_or_default();

    let mut lines = vec![format!("# {name}")];
    if !contacts.is_empty() {
        lines.push(contacts.join(" | "));
    }
    lines.push(String::new());
    lines.push("## Summary".to_owned());
    lines.push(format!(
        "Candidate targeting {role_line}{} applying verified work across {tech_focus}.",
        if edu_summary.is_empty() {
            " ".to_owned()
        } else {
            format!(" ({edu_summary}), ")
        }
    ));
    lines.push(String::new());

    if !prioritized_tech.is_empty() {
        lines.push("## Skills".to_owned());
        lines.push(format!(
            "- Technical Skills: {}",
            prioritized_tech.join(", ")
        ));
        lines.push(String::new());
    }

    let mut bullets = Vec::new();

    if !exp_facts.is_empty() {
        lines.push("## Experience".to_owned());
        for f in &exp_facts {
            let mut header = vec![f.title.clone()];
            let org = if f.company.is_empty() {
                &f.institution
            } else {
                &f.company
            };
            if !org.is_empty()
                && !f
                    .title
                    .to_ascii_lowercase()
                    .contains(&org.to_ascii_lowercase())
            {
                header.push(org.clone());
            }
            if !f.dates.is_empty() {
                header.push(f.dates.clone());
            }
            lines.push(format!("### {}", header.join(" — ")));
            for c in f.claims.iter().filter(|c| c.verified).take(2) {
                lines.push(format!("- {}", c.text));
                bullets.push(TailoredBullet {
                    text: c.text.clone(),
                    claim_refs: vec![c.id.clone()],
                    fact_ids: vec![f.id.clone()],
                    technologies_used: f.technologies.clone(),
                });
            }
            lines.push(String::new());
        }
    }

    if !proj_facts.is_empty() {
        lines.push("## Projects".to_owned());
        for f in &proj_facts {
            let header = if f.dates.is_empty() {
                f.title.clone()
            } else {
                format!("{} — {}", f.title, f.dates)
            };
            lines.push(format!("### {header}"));
            for c in f.claims.iter().filter(|c| c.verified).take(2) {
                lines.push(format!("- {}", c.text));
                bullets.push(TailoredBullet {
                    text: c.text.clone(),
                    claim_refs: vec![c.id.clone()],
                    fact_ids: vec![f.id.clone()],
                    technologies_used: f.technologies.clone(),
                });
            }
            lines.push(String::new());
        }
    }

    lines.push("## Education".to_owned());
    if let Some(p) = profile
        && (!p.education.degree.is_empty() || !p.education.institution.is_empty())
    {
        let deg = if p.education.specialization.is_empty() {
            p.education.degree.clone()
        } else {
            format!("{} ({})", p.education.degree, p.education.specialization)
        };
        let parts: Vec<&str> = [
            deg.as_str(),
            p.education.institution.as_str(),
            p.education.graduation_year.as_str(),
        ]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect();
        lines.push(format!("- {}", parts.join(" | ")));
    }
    for ef in edu_facts {
        let primary_inst = profile
            .map(|p| p.education.institution.as_str())
            .unwrap_or("");
        let sub = if ef.institution.is_empty() {
            &ef.title
        } else {
            &ef.institution
        };
        if !primary_inst.is_empty() && sub.eq_ignore_ascii_case(primary_inst) {
            continue;
        }
        let mut bits = vec![ef.title.clone()];
        if !ef.institution.is_empty()
            && !ef
                .title
                .to_ascii_lowercase()
                .contains(&ef.institution.to_ascii_lowercase())
        {
            bits.push(ef.institution.clone());
        }
        if !ef.dates.is_empty() {
            bits.push(ef.dates.clone());
        }
        lines.push(format!("- {}", bits.join(" — ")));
    }
    lines.push(String::new());
    let resume_md = format!("{}\n", lines.join("\n").trim());

    let highlighted: Vec<String> = exp_facts
        .iter()
        .chain(proj_facts.iter())
        .take(2)
        .map(|f| {
            let techs: Vec<String> = f.technologies.iter().take(4).cloned().collect();
            if techs.is_empty() {
                f.title.clone()
            } else {
                format!("{} ({})", f.title, techs.join(", "))
            }
        })
        .collect();

    let official_note = research
        .and_then(|r| {
            r.claims
                .iter()
                .find(|c| c.source_tier == applyforge_domain::SourceTier::Official)
        })
        .map(|c| c.claim.chars().take(160).collect::<String>());

    let body_p1 = match official_note {
        Some(note) if !note.is_empty() => format!(
            "I am applying for the {role_line} position at {company}. {}Based on {company}'s official engineering focus ({note}), this role aligns closely with my background.",
            if edu_summary.is_empty() {
                String::new()
            } else {
                format!("My academic training includes {edu_summary}. ")
            }
        ),
        _ => format!(
            "I am applying for the {role_line} position at {company}. {}Your engineering focus on {tech_focus} matches my hands-on technical work.",
            if edu_summary.is_empty() {
                String::new()
            } else {
                format!("My academic training includes {edu_summary}. ")
            }
        ),
    };

    let body_p2 = if highlighted.is_empty() {
        format!("My verified engineering work centers on {tech_focus}.")
    } else {
        format!(
            "Across verified work including {}, I have engineered reliable services and tooling using {tech_focus}. My attached resume details verified outcomes from these efforts.",
            highlighted.join(" and ")
        )
    };

    let body_p3 = "I welcome the opportunity to contribute thoughtfully to your engineering team and discuss my qualifications. Thank you for your time and consideration.";

    let cl_text =
        format!("Dear Hiring Team,\n\n{body_p1}\n\n{body_p2}\n\n{body_p3}\n\nSincerely,\n{name}\n");

    (resume_md, cl_text, bullets)
}

fn render_jinja_template(
    template_path: &Path,
    ctx: minijinja::Value,
) -> Result<String, DocumentError> {
    let raw = fs::read_to_string(template_path)?;
    let mut env = Environment::new();
    env.set_syntax(
        SyntaxConfig::builder()
            .block_delimiters(r"\BLOCK{", "}")
            .variable_delimiters(r"\VAR{", "}")
            .comment_delimiters(r"\COMMENT{", "}")
            .build()?,
    );
    env.add_template("doc", &raw)?;
    let tmpl = env.get_template("doc")?;
    Ok(tmpl.render(ctx)?)
}

fn compile_with_tex(tex_content: &str, compiler_bin: &str) -> Option<Vec<u8>> {
    let dir = tempdir().ok()?;
    let tex_path = dir.path().join("doc.tex");
    fs::write(&tex_path, tex_content).ok()?;
    let cmd = if compiler_bin.ends_with("tectonic") {
        Command::new("tectonic")
            .arg("--outdir")
            .arg(dir.path())
            .arg(&tex_path)
            .output()
    } else {
        Command::new(compiler_bin)
            .arg("-interaction=nonstopmode")
            .arg("-output-directory")
            .arg(dir.path())
            .arg(&tex_path)
            .output()
    };
    if cmd.is_ok_and(|o| o.status.success()) {
        let pdf = dir.path().join("doc.pdf");
        if pdf.exists() {
            return fs::read(pdf).ok();
        }
    }
    None
}

/// Pure-Rust fallback single-column ATS-readable PDF 1.4 writer when pdflatex/tectonic is absent.
fn write_plain_pdf(lines: &[String], output_path: &Path) -> Result<(), DocumentError> {
    let mut wrapped: Vec<(String, bool)> = Vec::new();
    for raw in lines {
        let trimmed = raw.trim();
        let is_heading = trimmed.starts_with('#')
            || trimmed == trimmed.to_ascii_uppercase() && trimmed.len() > 3 && trimmed.len() < 32;
        let clean = trimmed.trim_start_matches('#').trim();
        if clean.is_empty() {
            wrapped.push((String::new(), false));
            continue;
        }
        let mut cur = String::new();
        for word in clean.split_whitespace() {
            if cur.len() + word.len() + 1 > 92 && !cur.is_empty() {
                wrapped.push((cur, is_heading));
                cur = word.to_owned();
            } else {
                if !cur.is_empty() {
                    cur.push(' ');
                }
                cur.push_str(word);
            }
        }
        if !cur.is_empty() {
            wrapped.push((cur, is_heading));
        }
    }

    let pages_chunks: Vec<&[(String, bool)]> = if wrapped.is_empty() {
        vec![&[]]
    } else {
        wrapped.chunks(48).collect()
    };

    // 1: Catalog, 2: Pages, 3: F1 regular, 4: F2 bold
    let mut objects: Vec<String> = vec![
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n".to_owned(),
        String::new(), // placeholder for Pages
        "3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n".to_owned(),
        "4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n".to_owned(),
    ];

    let mut page_ids = Vec::new();
    for chunk in &pages_chunks {
        let page_id = objects.len() + 1;
        let content_id = objects.len() + 2;
        page_ids.push(format!("{page_id} 0 R"));

        let mut stream = String::from("BT\n");
        let mut y = 748i32;
        for (line, bold) in *chunk {
            if line.is_empty() {
                y -= 8;
                continue;
            }
            let esc = line
                .replace('\\', "\\\\")
                .replace('(', "\\(")
                .replace(')', "\\)");
            let font = if *bold { "/F2 11 Tf" } else { "/F1 9.5 Tf" };
            stream.push_str(&format!("{font} 50 {y} Td ({esc}) Tj -50 -{y} Td\n"));
            y -= if *bold { 15 } else { 13 };
        }
        stream.push_str("ET\n");

        objects.push(format!(
            "{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n"
        ));
        objects.push(format!(
            "{content_id} 0 obj\n<< /Length {} >>\nstream\n{stream}endstream\nendobj\n",
            stream.len()
        ));
    }
    objects[1] = format!(
        "2 0 obj\n<< /Type /Pages /Kids [{}] /Count {} >>\nendobj\n",
        page_ids.join(" "),
        page_ids.len()
    );

    let mut pdf_bytes = Vec::from(b"%PDF-1.4\n".as_slice());
    let mut offsets = vec![0usize];
    for obj in &objects {
        offsets.push(pdf_bytes.len());
        pdf_bytes.extend_from_slice(obj.as_bytes());
    }
    let xref_offset = pdf_bytes.len();
    pdf_bytes.extend_from_slice(
        format!("xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).as_bytes(),
    );
    for off in offsets.iter().skip(1) {
        pdf_bytes.extend_from_slice(format!("{off:010} 00000 n \n").as_bytes());
    }
    pdf_bytes.extend_from_slice(
        format!(
            "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n",
            objects.len() + 1
        )
        .as_bytes(),
    );
    fs::write(output_path, pdf_bytes)?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
pub fn render_latex_package(
    company: &str,
    job_title: &str,
    resume_markdown: &str,
    cover_letter_text: &str,
    template: &str,
    job_id: Option<i64>,
    profile: Option<&ProfileDocument>,
    data_dir: &Path,
) -> Result<GeneratedPackagePaths, DocumentError> {
    if !AVAILABLE_TEMPLATES.contains(&template) {
        return Err(DocumentError::UnknownTemplate(template.to_owned()));
    }
    let res_dir = data_dir.join("profile").join("resumes");
    let cl_dir = data_dir.join("profile").join("cover_letters");
    fs::create_dir_all(&res_dir)?;
    fs::create_dir_all(&cl_dir)?;
    let _ = restrict_local_permissions(&res_dir, true);
    let _ = restrict_local_permissions(&cl_dir, true);

    let safe_co: String = company
        .to_ascii_lowercase()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '-'
            }
        })
        .collect::<String>()
        .trim_matches('-')
        .to_owned();
    let date_str = Local::now().format("%Y-%m-%d").to_string();
    let id_part = job_id
        .map(|id| id.to_string())
        .unwrap_or_else(|| "draft".to_owned());
    let slug = format!(
        "{id_part}_{}_{date_str}",
        if safe_co.is_empty() {
            "company"
        } else {
            &safe_co
        }
    );

    let resume_md_path = res_dir.join(format!("{slug}.md"));
    let resume_tex_path = res_dir.join(format!("{slug}.tex"));
    let resume_pdf_path = res_dir.join(format!("{slug}.pdf"));
    fs::write(&resume_md_path, resume_markdown)?;
    let visible_resume_md = HTML_COMMENT_RE
        .replace_all(resume_markdown, "")
        .into_owned();

    let name = profile
        .map(|p| p.personal.full_name.as_str())
        .filter(|s| !s.is_empty())
        .unwrap_or("Applicant");
    let email = profile.map(|p| p.personal.email.as_str()).unwrap_or("");
    let phone = profile.map(|p| p.personal.phone.as_str()).unwrap_or("");
    let location = profile.map(|p| p.personal.location.as_str()).unwrap_or("");
    let linkedin = profile
        .map(|p| p.personal.linkedin_url.as_str())
        .unwrap_or("");
    let portfolio = profile
        .map(|p| p.personal.portfolio_url.as_str())
        .unwrap_or("");
    let github = profile
        .map(|p| p.personal.github_url.as_str())
        .unwrap_or("");
    let leetcode = profile
        .map(|p| p.personal.leetcode_url.as_str())
        .unwrap_or("");

    let sections = split_markdown_sections(&visible_resume_md);
    let summary_val = sections.get("summary").cloned().unwrap_or_default();
    let skills_vec = vec![SkillCtx {
        category: "Technical Skills".to_owned(),
        entries: latex_escape(
            sections
                .get("skills")
                .map(|s| {
                    s.trim_start_matches("- ")
                        .trim_start_matches("Technical Skills:")
                        .trim()
                })
                .unwrap_or(""),
        ),
    }];
    let exp_roles: Vec<RoleCtx> = sections
        .get("experience")
        .map(|s| parse_subsections_into_roles(s))
        .unwrap_or_default();
    let exp_ctx: Vec<ExpCtx> = exp_roles
        .into_iter()
        .map(|mut r| {
            let sep = if r.title.contains(" --- ") {
                " --- "
            } else {
                " — "
            };
            let parts: Vec<&str> = r.title.split(sep).collect();
            let (role_t, comp, dates) = if parts.len() >= 3 {
                (
                    parts[0].trim().to_owned(),
                    parts[1].trim().to_owned(),
                    parts[2].trim().to_owned(),
                )
            } else if parts.len() == 2 {
                (
                    parts[0].trim().to_owned(),
                    String::new(),
                    parts[1].trim().to_owned(),
                )
            } else {
                (r.title.clone(), String::new(), r.dates.clone())
            };
            r.title = role_t;
            r.dates = dates;
            ExpCtx {
                company: comp,
                location: "Remote".to_owned(),
                roles: vec![r],
            }
        })
        .collect();
    let proj_ctx: Vec<ProjCtx> = sections
        .get("projects")
        .map(|s| {
            parse_subsections_into_roles(s)
                .into_iter()
                .map(|r| {
                    let sep = if r.title.contains(" --- ") {
                        " --- "
                    } else {
                        " — "
                    };
                    let parts: Vec<&str> = r.title.splitn(2, sep).collect();
                    let (pname, pdates) = if parts.len() == 2 {
                        (parts[0].trim().to_owned(), parts[1].trim().to_owned())
                    } else {
                        (r.title, r.dates)
                    };
                    ProjCtx {
                        name: pname,
                        dates: pdates,
                        bullets: r.bullets,
                    }
                })
                .collect()
        })
        .unwrap_or_default();
    let edu_ctx = profile
        .map(|p| {
            vec![EduCtx {
                institution: latex_escape(&p.education.institution),
                location: latex_escape(&p.personal.location),
                degree: latex_escape(&p.education.degree),
                dates: latex_escape(&p.education.graduation_year),
            }]
        })
        .unwrap_or_default();

    let tmpl_path = PathBuf::from("templates/latex").join(format!("{template}.tex.j2"));
    let tex_str = if tmpl_path.exists() {
        render_jinja_template(
            &tmpl_path,
            context! {
                name => latex_escape(name),
                email => latex_escape(email),
                phone => latex_escape(phone),
                location => latex_escape(location),
                linkedin_url => linkedin,
                portfolio_url => portfolio,
                github_url => github,
                leetcode_url => leetcode,
                summary => latex_escape(&summary_val),
                education => edu_ctx,
                skills => skills_vec,
                experience => exp_ctx,
                projects => proj_ctx,
                certifications => Vec::<CertCtx>::new(),
            },
        )?
    } else {
        latex_escape(&visible_resume_md)
    };
    fs::write(&resume_tex_path, &tex_str)?;

    let compiler_found = detect_latex_compiler();
    let mut resume_compiler = "rust_pdf_fallback".to_owned();
    if let Some(bin) = &compiler_found
        && let Some(bytes) = compile_with_tex(&tex_str, bin)
    {
        fs::write(&resume_pdf_path, bytes)?;
        resume_compiler = bin.clone();
    } else {
        let md_lines: Vec<String> = visible_resume_md
            .lines()
            .map(|l| l.trim_end().to_owned())
            .collect();
        write_plain_pdf(&md_lines, &resume_pdf_path)?;
    }

    let resume_sha256 = sha256_bytes(&fs::read(&resume_pdf_path)?);
    let _ = restrict_local_permissions(&resume_md_path, false);
    let _ = restrict_local_permissions(&resume_tex_path, false);
    let _ = restrict_local_permissions(&resume_pdf_path, false);

    let mut cl_txt_path = None;
    let mut cl_tex_path = None;
    let mut cl_pdf_path = None;
    let mut cl_compiler = None;

    if !cover_letter_text.trim().is_empty() {
        let txt_p = cl_dir.join(format!("{slug}.txt"));
        let tex_p = cl_dir.join(format!("{slug}.tex"));
        let pdf_p = cl_dir.join(format!("{slug}.pdf"));
        fs::write(&txt_p, cover_letter_text)?;

        let paras: Vec<String> = cover_letter_text
            .split("\n\n")
            .map(str::trim)
            .filter(|p| {
                !p.is_empty()
                    && !p.to_ascii_lowercase().starts_with("dear ")
                    && !p.to_ascii_lowercase().starts_with("sincerely")
            })
            .map(latex_escape)
            .collect();

        let cl_tmpl =
            PathBuf::from("templates/latex").join(format!("cover_letter_{template}.tex.j2"));
        let cl_tex = if cl_tmpl.exists() {
            render_jinja_template(
                &cl_tmpl,
                context! {
                    name => latex_escape(name),
                    email => latex_escape(email),
                    phone => latex_escape(phone),
                    location => latex_escape(location),
                    linkedin_url => linkedin,
                    portfolio_url => portfolio,
                    github_url => github,
                    leetcode_url => leetcode,
                    date => Local::now().format("%B %d, %Y").to_string(),
                    recipient_name => "Hiring Team",
                    company => latex_escape(company),
                    job_title => latex_escape(job_title),
                    paragraphs => paras,
                    closing => "Sincerely,",
                },
            )?
        } else {
            latex_escape(cover_letter_text)
        };
        fs::write(&tex_p, &cl_tex)?;

        let mut used_cl_comp = "rust_pdf_fallback".to_owned();
        if let Some(bin) = &compiler_found
            && let Some(bytes) = compile_with_tex(&cl_tex, bin)
        {
            fs::write(&pdf_p, bytes)?;
            used_cl_comp = bin.clone();
        } else {
            let mut full_cl_lines = vec![
                name.to_owned(),
                format!("{email} | {phone} | {location}"),
                String::new(),
                Local::now().format("%B %d, %Y").to_string(),
                company.to_owned(),
                format!("Re: Application for {job_title}"),
                String::new(),
            ];
            full_cl_lines.extend(cover_letter_text.lines().map(str::to_owned));
            write_plain_pdf(&full_cl_lines, &pdf_p)?;
        }
        let _ = restrict_local_permissions(&txt_p, false);
        let _ = restrict_local_permissions(&tex_p, false);
        let _ = restrict_local_permissions(&pdf_p, false);

        cl_txt_path = Some(txt_p);
        cl_tex_path = Some(tex_p);
        cl_pdf_path = Some(pdf_p);
        cl_compiler = Some(used_cl_comp);
    }

    Ok(GeneratedPackagePaths {
        resume_md_path,
        resume_tex_path,
        resume_pdf_path,
        resume_compiler,
        cover_letter_txt_path: cl_txt_path,
        cover_letter_tex_path: cl_tex_path,
        cover_letter_pdf_path: cl_pdf_path,
        cover_letter_compiler: cl_compiler,
        resume_sha256,
        cover_letter_sha256: sha256_bytes(cover_letter_text.as_bytes()),
    })
}

fn parse_subsections_into_roles(section_body: &str) -> Vec<RoleCtx> {
    let mut roles = Vec::new();
    let mut cur_title = String::new();
    let mut cur_bullets = Vec::new();
    for line in section_body.lines() {
        let s = line.trim();
        if let Some(sub) = s.strip_prefix("### ") {
            if !cur_title.is_empty() || !cur_bullets.is_empty() {
                roles.push(RoleCtx {
                    title: latex_escape(&cur_title),
                    dates: String::new(),
                    bullets: cur_bullets,
                });
            }
            cur_title = sub.trim().to_owned();
            cur_bullets = Vec::new();
        } else if let Some(b) = s.strip_prefix("- ").or_else(|| s.strip_prefix("* ")) {
            cur_bullets.push(latex_escape(b.trim()));
        }
    }
    if !cur_title.is_empty() || !cur_bullets.is_empty() {
        roles.push(RoleCtx {
            title: latex_escape(&cur_title),
            dates: String::new(),
            bullets: cur_bullets,
        });
    }
    roles
}

fn split_markdown_sections(markdown: &str) -> BTreeMap<String, String> {
    let mut out: BTreeMap<String, String> = BTreeMap::new();
    let mut current = "header".to_owned();
    let mut buf = Vec::new();
    for ln in markdown.lines() {
        let trimmed = ln.trim();
        if let Some(h) = trimmed.strip_prefix("## ") {
            out.insert(current, buf.join("\n"));
            current = h.trim().to_ascii_lowercase();
            buf = Vec::new();
        } else {
            buf.push(ln.to_owned());
        }
    }
    out.insert(current, buf.join("\n"));
    out
}

fn normalize_tech(term: &str) -> String {
    let low = term.trim().to_ascii_lowercase();
    match low.as_str() {
        "spring boot" => "springboot".to_owned(),
        "ci/cd" => "cicd".to_owned(),
        _ => low,
    }
}

fn extract_technologies(text: &str, strict_prose: bool) -> HashSet<String> {
    let mut found = HashSet::new();
    let low = text.to_ascii_lowercase();
    for &t in KNOWN_TECHS {
        if t.contains(' ') && low.contains(t) {
            found.insert(normalize_tech(t));
        }
    }
    for cap in TECH_TOK_RE.find_iter(text) {
        let raw = cap.as_str().trim_matches(|c: char| ".,;:()".contains(c));
        if raw.is_empty() {
            continue;
        }
        let norm = normalize_tech(raw);
        if !KNOWN_TECHS.contains(&norm.as_str()) {
            continue;
        }
        if strict_prose
            && norm == "rest"
            && !(raw.chars().all(|c| c.is_ascii_uppercase()) || raw.starts_with("REST"))
        {
            continue;
        }
        found.insert(norm);
    }
    found
}

fn clean_text_for_metrics(text: &str, extra_phone: &str) -> String {
    let mut s = if extra_phone.is_empty() {
        text.to_owned()
    } else {
        text.replace(extra_phone, " ")
    };
    s = URL_RE.replace_all(&s, " ").into_owned();
    s = EMAIL_RE.replace_all(&s, " ").into_owned();
    s = PHONE_RE.replace_all(&s, " ").into_owned();
    s = TECH_VER_RE.replace_all(&s, " ").into_owned();
    s = LETTER_DATE_RE.replace_all(&s, " ").into_owned();
    s
}

pub fn extract_pdf_text(pdf_path: &Path) -> (bool, usize, String) {
    let Ok(doc) = LopdfDocument::load(pdf_path) else {
        return (false, 0, String::new());
    };
    let page_count = doc.get_pages().len();
    let page_nums: Vec<u32> = (1..=(page_count as u32)).collect();
    let text = doc.extract_text(&page_nums).unwrap_or_default();
    let readable = page_count > 0 && !text.trim().is_empty();
    (readable, page_count, text)
}

pub fn inspect_pdf_visual_layout(pdf_path: &Path, max_pages: usize) -> VisualQAReport {
    let (readable, page_count, _text) = extract_pdf_text(pdf_path);
    let mut warnings = Vec::new();
    let mut errors = Vec::new();
    if !readable {
        errors.push("PDF unreadable or contains zero extractable text".to_owned());
    }
    if page_count > max_pages {
        warnings.push(format!(
            "PDF has {page_count} pages (expected <= {max_pages})"
        ));
    }

    let mut rendered_png_paths = Vec::new();
    let mut blank_pages = Vec::new();
    let mut clipped_pages = Vec::new();

    if let Ok(dir) = tempdir()
        && Command::new("pdftoppm")
            .arg("-png")
            .arg("-r")
            .arg("120")
            .arg(pdf_path)
            .arg(dir.path().join("page"))
            .output()
            .is_ok_and(|o| o.status.success())
        && let Ok(entries) = fs::read_dir(dir.path())
    {
        let mut pngs: Vec<PathBuf> = entries
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("png"))
            .collect();
        pngs.sort();
        for (idx, p) in pngs.iter().enumerate() {
            rendered_png_paths.push(p.display().to_string());
            if let Ok(img) = image::open(p) {
                let (w, h) = img.dimensions();
                let mut dark = 0usize;
                let mut edge_dark = 0usize;
                let total = (w * h).max(1) as usize;
                for (x, y, px) in img.pixels() {
                    let lum = (u32::from(px.0[0]) + u32::from(px.0[1]) + u32::from(px.0[2])) / 3;
                    if lum < 230 {
                        dark += 1;
                        if x < 5 || x + 5 >= w || y < 5 || y + 5 >= h {
                            edge_dark += 1;
                        }
                    }
                }
                if (dark as f64 / total as f64) < 0.002 {
                    blank_pages.push(idx + 1);
                    errors.push(format!("Page {} appears visually blank", idx + 1));
                }
                if edge_dark > 20 {
                    clipped_pages.push(idx + 1);
                    warnings.push(format!("Page {} has ink within outer 5px edge", idx + 1));
                }
            }
        }
    }

    VisualQAReport {
        readable,
        page_count,
        rendered_png_paths,
        blank_pages,
        clipped_pages,
        warnings,
        errors: errors.clone(),
        passed: readable && errors.is_empty(),
    }
}

pub fn verify_application_package(
    bundle: &TailoredDocumentBundle,
    fact_bank: &FactBankDocument,
    profile: Option<&ProfileDocument>,
    answer_memory: Option<&AnswerMemoryDocument>,
    pdf_path: Option<&Path>,
) -> VerificationReport {
    let mut issues = Vec::new();
    let approved_claims: HashMap<&str, &str> = fact_bank
        .facts
        .iter()
        .flat_map(|f| {
            f.claims
                .iter()
                .filter(|c| c.verified)
                .map(|c| (c.id.as_str(), c.text.as_str()))
        })
        .collect();
    let verified_fact_ids: HashSet<&str> = fact_bank
        .facts
        .iter()
        .filter(|f| f.claims.iter().any(|c| c.verified))
        .map(|f| f.id.as_str())
        .collect();

    // 1. Placeholder & tone checks
    if PLACEHOLDER_RE.is_match(&bundle.resume_markdown)
        || PLACEHOLDER_RE.is_match(&bundle.cover_letter_text)
    {
        issues.push(VerificationIssue {
            severity: "error".into(),
            category: "ats_pdf".into(),
            message: "Unresolved template placeholder or TODO detected".into(),
            detail: String::new(),
        });
    }
    let cl_low = bundle.cover_letter_text.trim().to_ascii_lowercase();
    if cl_low.starts_with("hey ") || cl_low.starts_with("hi there") || cl_low.starts_with("yo ") {
        issues.push(VerificationIssue {
            severity: "error".into(),
            category: "style".into(),
            message: "Cover letter uses casual greeting".into(),
            detail: String::new(),
        });
    }

    // 2. Claim provenance verification
    for (idx, bullet) in bundle.bullets.iter().enumerate() {
        if bullet.claim_refs.is_empty() {
            issues.push(VerificationIssue {
                severity: "error".into(),
                category: "claim".into(),
                message: format!("Bullet #{} has no CLAIM_* reference", idx + 1),
                detail: bullet.text.clone(),
            });
            continue;
        }
        for cid in &bullet.claim_refs {
            if !approved_claims.contains_key(cid.as_str()) {
                issues.push(VerificationIssue {
                    severity: "error".into(),
                    category: "claim".into(),
                    message: format!("Claim '{cid}' is unverified or missing from FactBank"),
                    detail: bullet.text.clone(),
                });
            }
        }
    }

    // 3. Technology check
    let mut allowed_techs: HashSet<String> = HashSet::new();
    for fact in &fact_bank.facts {
        if verified_fact_ids.contains(fact.id.as_str()) {
            for t in &fact.technologies {
                allowed_techs.insert(normalize_tech(t));
                allowed_techs.extend(extract_technologies(t, false));
            }
            for c in fact.claims.iter().filter(|c| c.verified) {
                allowed_techs.extend(extract_technologies(&c.text, false));
            }
        }
    }
    let sections = split_markdown_sections(&bundle.resume_markdown);
    let mut mentioned_techs = extract_technologies(&bundle.resume_markdown, true);
    if let Some(skills) = sections.get("skills") {
        mentioned_techs.extend(extract_technologies(skills, false));
    }
    if !bundle.cover_letter_text.is_empty() {
        mentioned_techs.extend(extract_technologies(&bundle.cover_letter_text, true));
    }
    for tech in mentioned_techs {
        if !allowed_techs.is_empty() && !allowed_techs.contains(&tech) {
            issues.push(VerificationIssue {
                severity: "error".into(),
                category: "technology".into(),
                message: format!("Invented or unverified technology '{tech}' in documents"),
                detail: String::new(),
            });
        }
    }

    // 4. Metric provenance check (percentages)
    let extra_phone = profile.map(|p| p.personal.phone.as_str()).unwrap_or("");
    let cleaned_claims: String = approved_claims
        .values()
        .copied()
        .collect::<Vec<_>>()
        .join(" ");
    let allowed_pcts: HashSet<String> = PERCENT_RE
        .captures_iter(&cleaned_claims)
        .map(|c| c[1].to_owned())
        .collect();
    for (label, text) in [
        ("resume", &bundle.resume_markdown),
        ("cover letter", &bundle.cover_letter_text),
    ] {
        let cleaned = clean_text_for_metrics(text, extra_phone);
        for cap in PERCENT_RE.captures_iter(&cleaned) {
            if !allowed_pcts.contains(&cap[1]) {
                issues.push(VerificationIssue {
                    severity: "error".into(),
                    category: "metric".into(),
                    message: format!("Unverified metric '{}%' in {label}", &cap[1]),
                    detail: String::new(),
                });
            }
        }
    }

    // 5. Education graduation year consistency (ignoring exchange/visiting lines)
    if let Some(prof) = profile
        && let Some(prof_grad) = YEAR_RE
            .find(&prof.education.graduation_year)
            .map(|m| m.as_str())
        && let Some(edu_sec) = sections.get("education")
    {
        let primary_edu: String = edu_sec
            .lines()
            .filter(|ln| {
                !ln.to_ascii_lowercase().contains("exchange")
                    && !ln.to_ascii_lowercase().contains("visiting")
            })
            .collect::<Vec<_>>()
            .join("\n");
        let scan = if primary_edu.trim().is_empty() {
            edu_sec.as_str()
        } else {
            primary_edu.as_str()
        };
        for cap in GRAD_PHRASE_RE.captures_iter(scan) {
            if &cap[1] != prof_grad {
                issues.push(VerificationIssue {
                    severity: "error".into(),
                    category: "education".into(),
                    message: format!(
                        "Graduation year '{}' conflicts with profile '{}'",
                        &cap[1], prof_grad
                    ),
                    detail: String::new(),
                });
            }
        }
        for cap in DATE_RANGE_RE.captures_iter(scan) {
            if YEAR_RE.is_match(&cap[1]) && &cap[1] != prof_grad {
                issues.push(VerificationIssue {
                    severity: "error".into(),
                    category: "education".into(),
                    message: format!(
                        "Education end year '{}' conflicts with profile '{}'",
                        &cap[1], prof_grad
                    ),
                    detail: String::new(),
                });
            }
        }
    }

    // 6. Answer-memory rejection check
    if let Some(mem) = answer_memory {
        for entry in &mem.answers {
            if entry.status == "rejected" && entry.semantic_type == "work_authorization" {
                let low_docs = format!("{}\n{}", bundle.resume_markdown, bundle.cover_letter_text)
                    .to_ascii_lowercase();
                if low_docs.contains("authorized to work without sponsorship") {
                    issues.push(VerificationIssue {
                        severity: "error".into(),
                        category: "consistency".into(),
                        message: "Document contradicts rejected work_authorization entry".into(),
                        detail: String::new(),
                    });
                }
            }
        }
    }

    // 7. PDF extraction check
    let (pdf_readable, page_count) = match pdf_path {
        Some(p) if p.exists() => {
            let (ok, pages, _) = extract_pdf_text(p);
            if !ok {
                issues.push(VerificationIssue {
                    severity: "error".into(),
                    category: "ats_pdf".into(),
                    message: "Generated PDF is unreadable or has no extractable text".into(),
                    detail: p.display().to_string(),
                });
            }
            (ok, pages)
        }
        _ => (false, 0),
    };

    let errors = issues.iter().filter(|i| i.severity == "error").count();
    let warnings = issues.iter().filter(|i| i.severity == "warning").count();
    let passed = errors == 0;
    VerificationReport {
        passed,
        deterministic_passed: passed,
        issues,
        page_count,
        pdf_readable,
        summary: format!(
            "Verification {} (deterministic={}, errors={errors}, warnings={warnings})",
            if passed { "PASSED" } else { "FAILED" },
            if passed { "passed" } else { "failed" }
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use applyforge_domain::{DocumentBuildMetadata, EducationSummary, FactClaim, PersonalInfo};

    #[test]
    fn grounded_builder_sorts_reverse_chrono_and_verifies_pdf() {
        let dir = tempdir().expect("tmp");
        let prof = ProfileDocument {
            personal: PersonalInfo {
                full_name: "Riley Synthetic".into(),
                email: "riley@example.com".into(),
                phone: "+1-555-0100".into(),
                location: "Remote".into(),
                ..Default::default()
            },
            education: EducationSummary {
                degree: "B.Tech CSE".into(),
                institution: "Example Inst".into(),
                graduation_year: "2028".into(),
                ..Default::default()
            },
            ..Default::default()
        };
        let fb = FactBankDocument {
            facts: vec![
                FactItem {
                    id: "EXP_OLD".into(),
                    category: "experience".into(),
                    title: "Earlier Intern — OldCo".into(),
                    company: "OldCo".into(),
                    location: String::new(),
                    institution: String::new(),
                    dates: "Jan 2026 - Mar 2026".into(),
                    technologies: vec!["Python".into(), "REST APIs".into()],
                    claims: vec![FactClaim {
                        id: "C1".into(),
                        text: "Cut latency by 32% with Python REST APIs.".into(),
                        evidence: vec![],
                        verified: true,
                    }],
                },
                FactItem {
                    id: "EXP_NEW".into(),
                    category: "experience".into(),
                    title: "Latest Intern — NewCo".into(),
                    company: "NewCo".into(),
                    location: String::new(),
                    institution: String::new(),
                    dates: "Aug 2026 - Dec 2026".into(),
                    technologies: vec!["Java".into()],
                    claims: vec![FactClaim {
                        id: "C2".into(),
                        text: "Built distributed workflows in Java.".into(),
                        evidence: vec![],
                        verified: true,
                    }],
                },
            ],
        };
        let (md, cl, bullets) = build_grounded_resume_and_cover_letter(
            Some(&prof),
            &fb,
            "Acme",
            "SWE Intern",
            "Java Python",
            None,
        );
        let pos_new = md.find("NewCo").expect("NewCo");
        let pos_old = md.find("OldCo").expect("OldCo");
        assert!(pos_new < pos_old);

        let paths = render_latex_package(
            "Acme",
            "SWE Intern",
            &md,
            &cl,
            "classic",
            Some(1),
            Some(&prof),
            dir.path(),
        )
        .expect("render");
        let bundle = TailoredDocumentBundle {
            resume_markdown: md,
            cover_letter_text: cl,
            bullets,
            metadata: DocumentBuildMetadata {
                fact_ids_used: vec!["EXP_NEW".into(), "EXP_OLD".into()],
                claim_refs_used: vec!["C2".into(), "C1".into()],
                template_name: "classic".into(),
                resume_sha256: paths.resume_sha256.clone(),
                cover_letter_sha256: paths.cover_letter_sha256.clone(),
                provider: "rust_deterministic".into(),
                model: String::new(),
            },
        };
        let rep = verify_application_package(
            &bundle,
            &fb,
            Some(&prof),
            None,
            Some(&paths.resume_pdf_path),
        );
        assert!(rep.passed, "{:?}", rep.issues);
        assert!(rep.pdf_readable);
    }

    #[test]
    fn escapes_latex_symbols_sorts_dates_and_rejects_placeholders() {
        let escaped = latex_escape("AI & ML 50% $100 #1 a_b {x} 2025–2026 · foo");
        assert_eq!(
            escaped,
            r"AI \& ML 50\% \$100 \#1 a\_b \{x\} 2025--2026 $\cdot$ foo"
        );
        assert!(date_sort_key("Aug 2026 - Present") > date_sort_key("Jan 2026 - Jul 2026"));
        assert!(date_sort_key("May 2026 - Jul 2026") > date_sort_key("Jan 2026 - Mar 2026"));

        let fb = FactBankDocument::default();
        let bad_bundle = TailoredDocumentBundle {
            resume_markdown: "# Resume\n- Worked at [Company] TODO".into(),
            cover_letter_text: "Dear Hiring Team,\nApplying for [Role].\nSincerely,\nCand".into(),
            bullets: vec![],
            metadata: DocumentBuildMetadata {
                fact_ids_used: vec![],
                claim_refs_used: vec![],
                template_name: "classic".into(),
                resume_sha256: String::new(),
                cover_letter_sha256: String::new(),
                provider: "test".into(),
                model: String::new(),
            },
        };
        let rep = verify_application_package(&bad_bundle, &fb, None, None, None);
        assert!(!rep.passed);
        assert!(
            rep.issues
                .iter()
                .any(|i| i.message.contains("Unresolved template placeholder"))
        );
    }
}
