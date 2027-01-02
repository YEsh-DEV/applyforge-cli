#![forbid(unsafe_code)]

use anyhow::{Context, Result};
use applyforge_browser_client::resolve_sidecar_script;
use applyforge_documents::detect_latex_compiler;
use applyforge_domain::{CanonicalFormField, TailoredBullet};
use applyforge_llm::resolve_providers_from_env;
use applyforge_profile::resolve_data_dir;
use applyforge_sources::{SearchFilter, check_job_liveness, fetch_job_from_url};
use applyforge_store::SqliteStore;
use applyforge_workflow::{
    GuidedApplyOptions, analyze_posting, get_application_review_bundle, get_profile_summary_safe,
    prepare_application_package, research_employer_and_save, review_and_approve_application,
    run_guided_application_session, score_application, search_jobs, verify_and_record_application,
};
use clap::{Args, Parser, Subcommand, ValueEnum};
use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

#[derive(Parser)]
#[command(
    name = "applyforge",
    version,
    about = "ApplyForge Rust CLI — job discovery, grounded LaTeX tailoring, verification, and prefill-only form assistant"
)]
struct Cli {
    #[arg(short, long, global = true, help = "Enable debug tracing")]
    verbose: bool,

    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Check environment health (profile, fact-bank, compiler, Playwright sidecar, DB, LLM keys).
    Doctor,
    /// Show personal workspace status, tracked workflow states, and pilot log summary.
    Status,
    /// Search public Greenhouse, Lever, and Ashby boards against verified preferences.
    Search(SearchArgs),
    /// Guided end-to-end preparation (or review of a discovered job) without unattended submit.
    Apply(ApplyArgs),
    /// List tracked jobs, statuses, and workflow states from SQLite.
    History(HistoryArgs),
    /// Inspect candidate profile, verified fact counts, and answer memory.
    Profile {
        #[command(subcommand)]
        action: ProfileCmd,
    },
    /// Inspect and review a tracked application dossier.
    Application {
        #[command(subcommand)]
        action: ApplicationCmd,
    },
    /// Display private pilot dogfooding log & failure diagnostics.
    DogfoodReport(DogfoodArgs),
    /// Analyze one job URL/JD and persist ANALYZED.
    Analyze(AnalyzeArgs),
    /// Score an analyzed application via deterministic Fit Gate.
    Score(ScoreArgs),
    /// Run source-tiered company research & draft referral note.
    Research(ResearchArgs),
    /// Prepare LaTeX (.tex) + PDF package for an application.
    Prepare(PrepareArgs),
    /// Run deterministic verifier + PDF QA checks.
    Verify(VerifyArgs),
    /// Review and optionally record SHA-256 submission approval.
    Review(ReviewArgs),
    /// Check liveness of tracked jobs in SQLite.
    CheckLiveness(CheckLivenessArgs),
    /// Print non-secret profile & fact summary as JSON.
    Context,
}

#[derive(Subcommand)]
enum ProfileCmd {
    /// Show non-secret verified summary of profile, FactBank, and answer memory.
    Show,
}

#[derive(Subcommand)]
enum ApplicationCmd {
    /// Display full review dossier, verification report, research, approvals, and pilot logs.
    Review {
        application_id: i64,
        #[arg(long)]
        json: bool,
    },
}

#[derive(ValueEnum, Clone, Copy)]
enum ReportFormat {
    Table,
    Md,
    Json,
}

#[derive(Args)]
struct DogfoodArgs {
    #[arg(long, default_value_t = 20)]
    limit: usize,
    #[arg(long, value_enum, default_value_t = ReportFormat::Table)]
    format: ReportFormat,
}

#[derive(Args)]
struct SearchArgs {
    #[arg(
        short,
        long = "board",
        required = true,
        help = "ATS board spec e.g. greenhouse:cloudflare or lever:palantir"
    )]
    boards: Vec<String>,
    #[arg(short, long = "title")]
    titles: Vec<String>,
    #[arg(short, long = "location")]
    locations: Vec<String>,
    #[arg(long)]
    remote: bool,
    #[arg(long)]
    internship: bool,
    #[arg(long, default_value_t = 25)]
    limit: usize,
    #[arg(long, default_value_t = false)]
    save: bool,
}

#[derive(Args)]
struct ApplyArgs {
    job_url: Option<String>,
    #[arg(long)]
    job_id: Option<i64>,
    #[arg(long)]
    jd_file: Option<PathBuf>,
    #[arg(long)]
    resume_md: Option<PathBuf>,
    #[arg(long)]
    cover_letter_file: Option<PathBuf>,
    #[arg(long, default_value = "")]
    company: String,
    #[arg(long, default_value = "")]
    title: String,
    #[arg(long, default_value = "")]
    location: String,
    #[arg(long, default_value = "")]
    domain: String,
    #[arg(long, default_value = "classic")]
    template: String,
    #[arg(long)]
    fetch_live: bool,
    #[arg(
        long,
        help = "Stage B: inspect permitted ATS form controls via sidecar without submitting"
    )]
    inspect_browser: bool,
    #[arg(
        long,
        help = "Stage B: inspect & prefill ONLY approved non-sensitive controls and pause before Submit"
    )]
    prefill_only: bool,
    #[arg(long)]
    site_terms_verified: bool,
    #[arg(long)]
    answers_json: Option<PathBuf>,
    #[arg(long, default_value = "review")]
    mode: String,
    #[arg(long)]
    approve: bool,
    #[arg(long, default_value_t = 5000)]
    keep_open_ms: u64,
}

#[derive(Args)]
struct HistoryArgs {
    #[arg(long)]
    status: Option<String>,
    #[arg(long)]
    platform: Option<String>,
    #[arg(long, default_value_t = 25)]
    limit: usize,
    #[arg(long, help = "Print application history as formatted JSON")]
    json: bool,
}

#[derive(Args)]
struct AnalyzeArgs {
    #[arg(long)]
    url: String,
    #[arg(long, default_value = "")]
    title: String,
    #[arg(long, default_value = "")]
    company: String,
    #[arg(long, default_value = "")]
    location: String,
    #[arg(long)]
    jd_file: Option<PathBuf>,
    #[arg(long, default_value = "")]
    requisition_id: String,
}

#[derive(Args)]
struct ScoreArgs {
    #[arg(long)]
    job_id: i64,
    #[arg(long)]
    jd_file: Option<PathBuf>,
    #[arg(long)]
    min_score: Option<i32>,
}

#[derive(Args)]
struct ResearchArgs {
    #[arg(long)]
    company: String,
    #[arg(long, default_value = "")]
    domain: String,
    #[arg(long, default_value = "")]
    role: String,
    #[arg(long)]
    fetch_live: bool,
}

#[derive(Args)]
struct PrepareArgs {
    #[arg(long)]
    job_id: i64,
    #[arg(long)]
    resume_md: PathBuf,
    #[arg(long)]
    cover_letter_file: Option<PathBuf>,
    #[arg(long, default_value = "classic")]
    template: String,
}

#[derive(Args)]
struct VerifyArgs {
    #[arg(long)]
    job_id: i64,
    #[arg(long)]
    resume_md: PathBuf,
    #[arg(long)]
    cover_letter_file: Option<PathBuf>,
}

#[derive(Args)]
struct ReviewArgs {
    #[arg(long)]
    job_id: i64,
    #[arg(long)]
    approve: bool,
    #[arg(long)]
    answers_json: Option<PathBuf>,
}

#[derive(Args)]
struct CheckLivenessArgs {
    #[arg(long, default_value_t = 20)]
    limit: usize,
    #[arg(long, default_value = "discovered")]
    status: String,
    #[arg(long, help = "Print liveness results as formatted JSON")]
    json: bool,
}

fn open_store() -> Result<SqliteStore> {
    let db_path = resolve_data_dir(None).join("autoapply.db");
    Ok(SqliteStore::open(db_path)?)
}

fn mask_key(raw: &str) -> String {
    let k = raw.trim();
    if k.is_empty() {
        "not set".to_owned()
    } else if k.len() <= 8 {
        "***set***".to_owned()
    } else {
        format!("{}...{}", &k[..4], &k[k.len() - 4..])
    }
}

fn run_doctor() -> Result<()> {
    let data_dir = resolve_data_dir(None);
    let summary = get_profile_summary_safe(None)?;
    let tex_bin = detect_latex_compiler();
    let pdftoppm_ok = Command::new("which")
        .arg("pdftoppm")
        .output()
        .is_ok_and(|o| o.status.success());
    let node_ok = Command::new("node")
        .arg("--version")
        .output()
        .ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_owned());
    let sidecar_path = resolve_sidecar_script();
    let db_path = data_dir.join("autoapply.db");
    let providers = resolve_providers_from_env();

    println!("ApplyForge Rust Diagnostics");
    println!("---------------------------");
    println!("Runtime          : Rust-native (zero Python dependencies in CLI/MCP)");
    println!(
        "Profile & Facts  : {} ({} facts, {}/{} verified claims)",
        if summary.profile_exists {
            "OK"
        } else {
            "MISSING"
        },
        summary.facts_count,
        summary.verified_claims,
        summary.total_claims
    );
    println!(
        "LaTeX Compiler   : {}",
        tex_bin.unwrap_or_else(
            || "FALLBACK (using pure-Rust PDF generator; .tex still emitted)".into()
        )
    );
    println!(
        "Poppler pdftoppm : {}",
        if pdftoppm_ok { "OK" } else { "MISSING" }
    );
    println!(
        "Node / Sidecar   : {} | {} ({})",
        node_ok.unwrap_or_else(|| "MISSING".into()),
        sidecar_path.display(),
        if sidecar_path.exists() {
            "present"
        } else {
            "missing"
        }
    );
    if providers.is_empty() {
        println!("Remote LLM       : disabled / no env keys");
    } else {
        for p in providers {
            let env_val = match p.provider.as_str() {
                "nvidia" => std::env::var("NVIDIA_API_KEY").unwrap_or_default(),
                "google" => std::env::var("GEMINI_API_KEY").unwrap_or_default(),
                _ => std::env::var("OPENAI_API_KEY").unwrap_or_default(),
            };
            println!(
                "LLM Provider     : {} ({}) [key {}]",
                p.provider,
                p.model,
                mask_key(&env_val)
            );
        }
    }
    println!(
        "SQLite DB        : {} ({})",
        if db_path.exists() { "OK" } else { "NEW" },
        db_path.display()
    );
    println!("Data Directory   : {}", data_dir.display());
    Ok(())
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    if cli.verbose {
        let _ = tracing_subscriber::fmt().with_env_filter("info").try_init();
    }

    match cli.command {
        Commands::Doctor => run_doctor(),
        Commands::Status => {
            let store = open_store()?;
            let summary = get_profile_summary_safe(None)?;
            let apps = store.list_applications(None, None, 10_000)?;
            let logs = store.list_dogfooding_logs(None, 5)?;
            let mut counts: BTreeMap<String, usize> = BTreeMap::new();
            for a in &apps {
                *counts.entry(a.workflow_state.clone()).or_insert(0) += 1;
            }
            println!("ApplyForge Personal Status (Rust)");
            println!(
                "Profile & FactBank   : {} facts ({}/{} verified), {} approved answers",
                summary.facts_count,
                summary.verified_claims,
                summary.total_claims,
                summary.answers_approved
            );
            println!(
                "Tracked Applications : {} ({})",
                apps.len(),
                counts
                    .iter()
                    .map(|(k, v)| format!("{k}={v}"))
                    .collect::<Vec<_>>()
                    .join(", ")
            );
            println!("Latest Pilot Runs    : {}", logs.len());
            if let Some(latest) = logs.first() {
                println!(
                    "Latest URL           : {} [{}]",
                    latest.job_url, latest.workflow_state
                );
            }
            Ok(())
        }
        Commands::Search(args) => {
            let store = open_store()?;
            let items = search_jobs(
                &store,
                None,
                &args.boards,
                &SearchFilter {
                    titles: args.titles,
                    locations: args.locations,
                    remote_only: args.remote,
                    internship_only: args.internship,
                    limit: args.limit,
                },
                args.save,
            )?;
            println!("Found {} matching public ATS jobs:", items.len());
            for item in items {
                println!(
                    "[{:>3}/100 {}] {} @ {} ({}) -> {} [dup={}, saved={:?}]",
                    item.fit.total_score,
                    item.fit.decision,
                    item.job.title,
                    item.job.company,
                    item.job.location,
                    item.job.apply_url,
                    item.duplicate,
                    item.saved_application_id
                );
            }
            Ok(())
        }
        Commands::Apply(args) => {
            let store = open_store()?;
            if let Some(job_url) = args.job_url {
                let jd_text = match args.jd_file {
                    Some(p) => {
                        fs::read_to_string(&p).with_context(|| format!("read {}", p.display()))?
                    }
                    None => String::new(),
                };
                let resume_markdown = match args.resume_md {
                    Some(p) => {
                        fs::read_to_string(&p).with_context(|| format!("read {}", p.display()))?
                    }
                    None => String::new(),
                };
                let cover_letter_text = match args.cover_letter_file {
                    Some(p) => {
                        fs::read_to_string(&p).with_context(|| format!("read {}", p.display()))?
                    }
                    None => String::new(),
                };
                let answers_override: Value = match args.answers_json {
                    Some(p) => serde_json::from_str(&fs::read_to_string(&p)?)?,
                    None => Value::Object(Map::new()),
                };
                let res = run_guided_application_session(
                    &store,
                    None,
                    &GuidedApplyOptions {
                        job_url,
                        jd_text,
                        company: args.company,
                        job_title: args.title,
                        location: args.location,
                        official_domain: args.domain,
                        template: args.template,
                        resume_markdown,
                        cover_letter_text,
                        raw_fields: Vec::<CanonicalFormField>::new(),
                        approved_answers_override: answers_override,
                        fetch_live_research: args.fetch_live,
                        inspect_browser: args.inspect_browser,
                        prefill_only: args.prefill_only,
                        site_terms_verified: args.site_terms_verified,
                        dry_run: args.mode == "dry-run" || args.prefill_only,
                        approve: args.approve,
                        keep_open_ms: args.keep_open_ms,
                    },
                );
                println!("\nApplyForge · Application session (Rust)");
                println!(
                    "{} @ {} (ID: {:?})",
                    res.job_title, res.company, res.application_id
                );
                println!("URL: {} | State: {}", res.job_url, res.workflow_state);
                if let Some(a) = &res.analysis {
                    println!(
                        "1. Job analysis       : Complete (portal={}, policy={})",
                        a.portal,
                        a.policy.action.as_str()
                    );
                }
                if let Some(f) = &res.fit {
                    println!(
                        "2. Candidate fit      : {} ({}/100)",
                        f.decision, f.total_score
                    );
                }
                if let Some(r) = &res.research {
                    println!(
                        "3. Company research   : Complete ({} claims captured)",
                        r.claims.len()
                    );
                }
                println!(
                    "4. Documents          : resume={} ({}) | cl={}",
                    res.resume_pdf_path.as_deref().unwrap_or("none"),
                    res.resume_compiler.as_deref().unwrap_or("n/a"),
                    res.cover_letter_pdf_path.as_deref().unwrap_or("none")
                );
                if let Some(v) = &res.verification {
                    let vpages = res.visual_qa.as_ref().map(|q| q.page_count).unwrap_or(0);
                    println!(
                        "5. Verification       : {} (pages={}, readable={})",
                        if v.passed { "Passed" } else { "Failed" },
                        vpages,
                        v.pdf_readable
                    );
                }
                if let Some(fp) = &res.form_plan {
                    let conf = fp
                        .drafts
                        .iter()
                        .filter(|d| d.requires_user_confirmation)
                        .count();
                    println!(
                        "6. Form prep          : fields={}, confirmation_needed={}",
                        fp.drafts.len(),
                        conf
                    );
                }
                if let Some(pre) = &res.prefill_result {
                    println!(
                        "7. Prefill-and-pause  : blocked={}, filled={}, submitted={}",
                        pre.blocked, pre.filled_count, pre.submitted
                    );
                }
                println!(
                    "8. Final state        : {} | Submission: Not yet submitted",
                    res.workflow_state
                );
                if let Some(err) = &res.failure {
                    println!(
                        "Failure ({})     : {}",
                        err.failure_stage, err.failure_root_cause
                    );
                    println!("Recovery           : {}", err.recovery_action);
                }
                if let Some(id) = res.application_id {
                    println!("Review command        : applyforge application review {id}");
                }
                return Ok(());
            }

            if let Some(id) = args.job_id {
                let bundle = get_application_review_bundle(&store, id)?;
                println!("{}", serde_json::to_string_pretty(&bundle)?);
                return Ok(());
            }
            anyhow::bail!("Provide <JOB_URL> or --job-id <ID>");
        }
        Commands::History(args) => {
            let store = open_store()?;
            let rows = store.list_applications(
                args.status.as_deref(),
                args.platform.as_deref(),
                args.limit,
            )?;
            if args.json {
                println!("{}", serde_json::to_string_pretty(&rows)?);
                return Ok(());
            }
            println!(
                "{:<4} {:<11} {:<5} {:<16} {:<24} Title @ Company",
                "ID", "Platform", "Score", "Status", "Workflow"
            );
            for r in rows {
                println!(
                    "{:<4} {:<11} {:<5} {:<16} {:<24} {} @ {}",
                    r.id,
                    r.platform,
                    r.match_score,
                    r.status,
                    r.workflow_state,
                    r.job_title,
                    r.company
                );
            }
            Ok(())
        }
        Commands::Profile {
            action: ProfileCmd::Show,
        } => {
            let s = get_profile_summary_safe(None)?;
            println!("ApplyForge Profile Summary (Non-Secret)");
            println!("Candidate    : {}", s.full_name);
            println!("Location     : {}", s.location);
            println!(
                "Education    : {} — {} ({})",
                s.degree, s.institution, s.graduation_year
            );
            println!(
                "FactBank     : {} ({} facts, {}/{} verified claims)",
                s.facts_dir, s.facts_count, s.verified_claims, s.total_claims
            );
            println!("Technologies : {}", s.technologies.join(", "));
            println!(
                "AnswerMemory : {}/{} approved",
                s.answers_approved, s.answers_total
            );
            Ok(())
        }
        Commands::Application {
            action:
                ApplicationCmd::Review {
                    application_id,
                    json,
                },
        } => {
            let store = open_store()?;
            let bundle = get_application_review_bundle(&store, application_id)?;
            if json {
                println!("{}", serde_json::to_string_pretty(&bundle)?);
            } else {
                println!(
                    "Application #{} — {} @ {}",
                    application_id, bundle.application.job_title, bundle.application.company
                );
                println!(
                    "URL: {} | Platform: {} | State: {}",
                    bundle.application.apply_url,
                    bundle.application.platform,
                    bundle.workflow_state
                );
                println!(
                    "Resume PDF: {}",
                    bundle.application.resume_path.as_deref().unwrap_or("none")
                );
                println!(
                    "Cover Letter: {}",
                    bundle
                        .application
                        .cover_letter_path
                        .as_deref()
                        .unwrap_or("none")
                );
                println!("Events: {}", bundle.events.len());
            }
            Ok(())
        }
        Commands::DogfoodReport(args) => {
            let store = open_store()?;
            let logs = store.list_dogfooding_logs(None, args.limit)?;
            match args.format {
                ReportFormat::Json => println!("{}", serde_json::to_string_pretty(&logs)?),
                ReportFormat::Md => {
                    println!(
                        "| ID | AppID | Company | Role | Portal | Fit | Verify | State | Failure |"
                    );
                    println!("|---|---|---|---|---|---|---|---|---|");
                    for l in logs {
                        let v = l
                            .verification_passed
                            .map(|b| if b { "PASS" } else { "FAIL" })
                            .unwrap_or("N/A");
                        println!(
                            "| {:?} | {:?} | {} | {} | {} | {:?} | {} | {} | {} |",
                            l.id,
                            l.application_id,
                            l.company,
                            l.job_title,
                            l.portal,
                            l.fit_score,
                            v,
                            l.workflow_state,
                            l.failure_stage.as_deref().unwrap_or("-")
                        );
                    }
                }
                ReportFormat::Table => {
                    for l in logs {
                        println!(
                            "[{}] {:?} @ {} | fit={:?} | state={} | failure={}",
                            l.id.unwrap_or(0),
                            l.job_title,
                            l.company,
                            l.fit_score,
                            l.workflow_state,
                            l.failure_stage.as_deref().unwrap_or("-")
                        );
                    }
                }
            }
            Ok(())
        }
        Commands::Analyze(args) => {
            let store = open_store()?;
            let mut title = args.title.clone();
            let mut company = args.company.clone();
            let mut location = args.location.clone();
            let mut platform = String::new();
            let mut req_id = args.requisition_id.clone();
            let jd = if let Some(p) = &args.jd_file {
                fs::read_to_string(p)?
            } else if args.url.starts_with("http") {
                let raw = fetch_job_from_url(&args.url)?;
                if title.is_empty() {
                    title = raw.title;
                }
                if company.is_empty() {
                    company = raw.company;
                }
                if location.is_empty() {
                    location = raw.location;
                }
                platform = raw.platform;
                if req_id.is_empty() {
                    req_id = raw.external_id;
                }
                raw.description
            } else {
                String::new()
            };
            let out = analyze_posting(
                &store, &args.url, &title, &company, &jd, &location, &platform, &req_id, true,
            )?;
            println!("{}", serde_json::to_string_pretty(&out)?);
            Ok(())
        }
        Commands::Score(args) => {
            let store = open_store()?;
            let jd = args
                .jd_file
                .as_ref()
                .map(fs::read_to_string)
                .transpose()?
                .unwrap_or_default();
            let out = score_application(&store, None, args.job_id, &jd, args.min_score)?;
            println!("{}", serde_json::to_string_pretty(&out)?);
            Ok(())
        }
        Commands::Research(args) => {
            let store = open_store()?;
            let out = research_employer_and_save(
                &store,
                &args.company,
                &args.domain,
                &args.role,
                args.fetch_live,
            )?;
            println!("{}", serde_json::to_string_pretty(&out)?);
            Ok(())
        }
        Commands::Prepare(args) => {
            let store = open_store()?;
            let md = fs::read_to_string(&args.resume_md)?;
            let cl = args
                .cover_letter_file
                .as_ref()
                .map(fs::read_to_string)
                .transpose()?
                .unwrap_or_default();
            let (paths, _bullets) =
                prepare_application_package(&store, None, args.job_id, &md, &cl, &args.template)?;
            println!(
                "{}",
                serde_json::json!({
                    "resume_pdf_path": paths.resume_pdf_path,
                    "resume_compiler": paths.resume_compiler,
                    "resume_sha256": paths.resume_sha256,
                })
            );
            Ok(())
        }
        Commands::Verify(args) => {
            let store = open_store()?;
            let md = fs::read_to_string(&args.resume_md)?;
            let cl = args
                .cover_letter_file
                .as_ref()
                .map(fs::read_to_string)
                .transpose()?
                .unwrap_or_default();
            let rep = verify_and_record_application(
                &store,
                None,
                args.job_id,
                &md,
                &cl,
                &Vec::<TailoredBullet>::new(),
            )?;
            println!("{}", serde_json::to_string_pretty(&rep)?);
            Ok(())
        }
        Commands::Review(args) => {
            let store = open_store()?;
            let ans: Value = match args.answers_json {
                Some(p) => serde_json::from_str(&fs::read_to_string(p)?)?,
                None => Value::Object(Map::new()),
            };
            let snap = review_and_approve_application(
                &store,
                args.job_id,
                &ans,
                args.approve,
                "cli:review",
            )?;
            println!("{}", serde_json::to_string_pretty(&snap)?);
            Ok(())
        }
        Commands::CheckLiveness(args) => {
            let store = open_store()?;
            let status_filter = if args.status.eq_ignore_ascii_case("all") {
                None
            } else {
                Some(args.status.as_str())
            };
            let mut report = Vec::new();
            for app in store.list_applications(status_filter, None, args.limit)? {
                let res = check_job_liveness(&app.apply_url);
                if res.status == "closed" {
                    store.update_status(app.id, "closed", Some(&res.reason))?;
                }
                if args.json {
                    report.push(serde_json::json!({
                        "application_id": app.id,
                        "job_title": app.job_title,
                        "company": app.company,
                        "url": app.apply_url,
                        "status": res.status,
                        "vendor": res.vendor,
                        "reason": res.reason,
                    }));
                } else {
                    println!(
                        "#{} {} @ {} -> {} ({})",
                        app.id, app.job_title, app.company, res.status, res.reason
                    );
                }
            }
            if args.json {
                println!("{}", serde_json::to_string_pretty(&report)?);
            }
            Ok(())
        }
        Commands::Context => {
            let s = get_profile_summary_safe(None)?;
            println!("{}", serde_json::to_string_pretty(&s)?);
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_core_cli_subcommands_and_masks_keys() {
        assert_eq!(mask_key(""), "not set");
        assert_eq!(mask_key("short"), "***set***");
        assert_eq!(mask_key("nvapi-1234567890abcd"), "nvap...abcd");

        let parsed_history =
            Cli::try_parse_from(["applyforge", "history", "--json", "--limit", "5"]).expect("hist");
        assert!(matches!(
            parsed_history.command,
            Commands::History(HistoryArgs {
                json: true,
                limit: 5,
                ..
            })
        ));

        let parsed_liveness = Cli::try_parse_from([
            "applyforge",
            "check-liveness",
            "--status",
            "ANALYZED",
            "--json",
        ])
        .expect("liveness");
        assert!(matches!(
            parsed_liveness.command,
            Commands::CheckLiveness(CheckLivenessArgs { json: true, .. })
        ));

        let parsed_apply = Cli::try_parse_from([
            "applyforge",
            "apply",
            "https://boards.greenhouse.io/acme/jobs/1",
            "--prefill-only",
            "--site-terms-verified",
        ])
        .expect("apply");
        assert!(matches!(
            parsed_apply.command,
            Commands::Apply(ApplyArgs {
                prefill_only: true,
                site_terms_verified: true,
                ..
            })
        ));

        assert!(Cli::try_parse_from(["applyforge", "search"]).is_err());
    }
}
