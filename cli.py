"""Unified CLI for AutoApply — search, tailor (LaTeX + AI), and apply safely.

Supports multi-provider LLMs (NVIDIA NIM + Gemini fallback), LaTeX resume
and cover letter generation, and LinkedIn / Naukri / Indeed / public Web ATS
job discovery with human-in-the-loop review and safe portal handoffs.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table

from bot.search.base import RawJob
from config.settings import (
    AppConfig,
    BotConfig,
    LatexConfig,
    LLMConfig,
    SearchCriteria,
    UserProfile,
    get_data_dir,
    load_config,
    load_local_dotenv,
    resolve_env_api_key,
    restrict_local_permissions,
    save_config,
)
from core.ai_engine import (
    DEFAULT_MODELS,
    SUPPORTED_PROVIDERS,
    check_ai_available,
    generate_documents,
    resolve_llm_candidates,
    validate_api_key,
)
from core.filter import ScoredJob, detect_ats, score_job
from core.latex_compiler import (
    AVAILABLE_TEMPLATES,
    find_latex_compiler,
    find_pdflatex,
)
from db.database import Database

console = Console()
logger = logging.getLogger(__name__)


def _setup_logging(verbose: bool) -> None:
    from core.security_guard import RedactingFilter

    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(RedactingFilter())


def _get_db() -> Database:
    return Database(get_data_dir() / "autoapply.db")


def _require_config() -> AppConfig:
    cfg = load_config()
    if cfg is None:
        raise click.ClickException(
            "No configuration found. Run `autoapply init` first."
        )
    return cfg


def _get_profile_dirs() -> tuple[Path, Path, Path]:
    data_dir = get_data_dir()
    profile_dir = data_dir / "profile"
    exp_dir = profile_dir / "experiences"
    res_dir = profile_dir / "resumes"
    cl_dir = profile_dir / "cover_letters"
    for d in (data_dir, profile_dir, exp_dir, res_dir, cl_dir):
        d.mkdir(parents=True, exist_ok=True)
        restrict_local_permissions(d, is_dir=True)
    return exp_dir, res_dir, cl_dir


def _mask_key(key: str) -> str:
    if not key:
        return "not set"
    if len(key) <= 8:
        return "***set***"
    return f"{key[:4]}...{key[-4:]}"


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose debug logging.")
@click.pass_context
def cli(ctx: click.Context, verbose: bool) -> None:
    """ApplyForge CLI — job search, LaTeX tailoring, and assisted applications."""
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose
    load_local_dotenv()
    _setup_logging(verbose)


@cli.command()
@click.option("--verify-keys", is_flag=True, help="Make a tiny test call to verify configured API keys.")
def doctor(verify_keys: bool) -> None:
    """Check environment health (LLM keys, LaTeX compiler, Playwright, DB)."""
    cfg = load_config()
    data_dir = get_data_dir()

    table = Table(title="ApplyForge Diagnostics")
    table.add_column("Component", style="cyan")
    table.add_column("Status", style="green")
    table.add_column("Details")

    # Config
    if cfg:
        table.add_row("Config", "OK", str(data_dir / "config.json"))
    else:
        table.add_row("Config", "MISSING", "Run `autoapply init`")

    # LaTeX compiler
    pdflatex = find_pdflatex()
    compiler = find_latex_compiler()
    if pdflatex:
        table.add_row("LaTeX Compiler", "OK (pdflatex)", pdflatex)
    elif compiler:
        table.add_row("LaTeX Compiler", "OK (alt)", compiler)
    else:
        table.add_row(
            "LaTeX Compiler",
            "FALLBACK",
            "No pdflatex/tectonic found; .tex files still generated, PDF uses ReportLab",
        )

    # Playwright & browser engines
    try:
        import playwright  # noqa: F401

        table.add_row("Playwright", "INSTALLED", "Browser automation available")
    except ImportError:
        table.add_row("Playwright", "MISSING", "Install applyforge[browser] and playwright chromium")

    try:
        from bot.browser import detect_available_browsers, diagnose_browser_environment

        active_browser = diagnose_browser_environment(cfg)
        all_browsers = detect_available_browsers(cfg)
        available_names = ", ".join(k for k, v in all_browsers.items() if v.available) or "none"
        status_label = "OK" if active_browser.available else "MISSING"
        details = active_browser.executable_path or active_browser.error or "No executable found"
        table.add_row("Browser Engine", f"{status_label} ({active_browser.engine})", details)
        table.add_row("Browser Engines", "DETECTED", f"{available_names} | profile: {active_browser.profile_dir}")
    except Exception as exc:
        table.add_row("Browser Engine", "WARN", str(exc))

    # LLM Providers
    if cfg:
        candidates = resolve_llm_candidates(cfg.llm)
        if candidates:
            chain = " -> ".join(f"{p} ({m})" for p, _, m in candidates)
            table.add_row("LLM Chain", "READY", chain)
            for prov, key, model in candidates:
                status = f"key {_mask_key(key)}"
                if verify_keys:
                    ok = validate_api_key(prov, key, model)
                    status = "VALID" if ok else "FAILED"
                table.add_row(f"  Provider: {prov}", status, model)
        else:
            table.add_row("LLM Chain", "UNCONFIGURED", "Set NVIDIA_API_KEY / GEMINI_API_KEY or run `autoapply config-llm`")
    else:
        for prov in ("nvidia", "google"):
            env_key = resolve_env_api_key(prov)
            table.add_row(f"Env: {prov}", "SET" if env_key else "NOT SET", _mask_key(env_key))

    # Experience files
    exp_dir = data_dir / "profile" / "experiences"
    exp_files = [p for p in exp_dir.glob("*.txt") if p.name.lower() != "readme.txt"] if exp_dir.exists() else []
    table.add_row("Experience Files", str(len(exp_files)), str(exp_dir))

    # DB
    db_path = data_dir / "autoapply.db"
    if db_path.exists():
        db = _get_db()
        apps = db.get_all_applications(limit=10000)
        table.add_row("SQLite DB", "OK", f"{len(apps)} tracked jobs ({db_path})")
    else:
        table.add_row("SQLite DB", "NEW", str(db_path))

    console.print(table)


@cli.command()
@click.option("--first-name", prompt=True, help="First name.")
@click.option("--last-name", prompt=True, help="Last name.")
@click.option("--email", prompt=True, help="Contact email.")
@click.option("--phone", prompt=True, help="Phone number (without country code).")
@click.option("--phone-code", default="+91", show_default=True, help="Phone country code.")
@click.option("--city", default="Bengaluru", show_default=True)
@click.option("--state", default="KA", show_default=True)
@click.option("--country", default="India", show_default=True)
@click.option("--bio", default="Software Engineer building scalable backend and AI systems.", show_default=True)
@click.option("--linkedin-url", default="", help="LinkedIn profile URL.")
@click.option("--portfolio-url", default="", help="Portfolio or GitHub URL.")
@click.option("--titles", default="Software Engineer,Backend Engineer", show_default=True, help="Comma-separated job titles.")
@click.option("--locations", default="Bengaluru,Remote", show_default=True, help="Comma-separated locations.")
@click.option("--platforms", default="linkedin,naukri,indeed,web_ats", show_default=True, help="Comma-separated platforms.")
@click.option("--ats-boards", default="", help="Comma-separated public ATS boards (e.g. greenhouse:stripe,lever:netflix).")
@click.option("--provider", type=click.Choice(SUPPORTED_PROVIDERS), default="nvidia", show_default=True)
@click.option("--fallback", default="google", show_default=True, help="Comma-separated fallback providers.")
@click.option("--template", type=click.Choice(AVAILABLE_TEMPLATES), default="classic", show_default=True)
@click.option("--max-per-day", type=int, default=25, show_default=True, help="Conservative daily application cap.")
def init(
    first_name: str,
    last_name: str,
    email: str,
    phone: str,
    phone_code: str,
    city: str,
    state: str,
    country: str,
    bio: str,
    linkedin_url: str,
    portfolio_url: str,
    titles: str,
    locations: str,
    platforms: str,
    ats_boards: str,
    provider: str,
    fallback: str,
    template: str,
    max_per_day: int,
) -> None:
    """Initialize AutoApply profile, portals, LaTeX template, and LLM chain."""
    existing = load_config()
    existing_llm = existing.llm if existing else LLMConfig()

    fallback_list = [p.strip() for p in fallback.split(",") if p.strip() and p.strip() != provider]
    cfg = AppConfig(
        profile=UserProfile(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone_country_code=phone_code,
            phone=phone,
            city=city,
            state=state,
            country=country,
            bio=bio,
            linkedin_url=linkedin_url or None,
            portfolio_url=portfolio_url or None,
        ),
        search_criteria=SearchCriteria(
            job_titles=[t.strip() for t in titles.split(",") if t.strip()],
            locations=[loc.strip() for loc in locations.split(",") if loc.strip()],
            ats_boards=[b.strip() for b in ats_boards.split(",") if b.strip()],
        ),
        bot=BotConfig(
            enabled_platforms=[p.strip() for p in platforms.split(",") if p.strip()],
            max_applications_per_day=max_per_day,
            apply_mode="review",
        ),
        llm=LLMConfig(
            provider=provider,
            api_key=existing_llm.api_key or resolve_env_api_key(provider),
            model=existing_llm.model or DEFAULT_MODELS.get(provider, ""),
            fallback_providers=fallback_list,
            provider_keys=existing_llm.provider_keys,
            provider_models=existing_llm.provider_models,
        ),
        latex=LatexConfig(template=template),
    )
    save_config(cfg)
    exp_dir, _, _ = _get_profile_dirs()
    _get_db()
    console.print(f"[green]Initialized config at[/green] {get_data_dir() / 'config.json'}")
    console.print(f"Drop your experience/resume notes (.txt) in: [cyan]{exp_dir}[/cyan]")
    console.print("Or run [bold]autoapply add-experience <path>[/bold], then [bold]autoapply config-llm[/bold].")


@cli.command("config-llm")
@click.option("--provider", type=click.Choice(SUPPORTED_PROVIDERS), required=True, help="Primary LLM provider.")
@click.option("--api-key", default="", help="API key for primary provider (or reads from env/prompt).")
@click.option("--model", default="", help="Optional model override for primary provider.")
@click.option("--fallback", default="google", help="Comma-separated fallback providers (e.g. google,openai).")
@click.option("--fallback-key", multiple=True, help="Fallback key in provider=KEY format (prefer env vars).")
@click.option("--fallback-model", multiple=True, help="Fallback model override in provider=MODEL format.")
def config_llm(
    provider: str,
    api_key: str,
    model: str,
    fallback: str,
    fallback_key: tuple[str, ...],
    fallback_model: tuple[str, ...],
) -> None:
    """Configure primary LLM provider (e.g. nvidia) and fallback chain (e.g. google)."""
    cfg = _require_config()
    resolved_key = api_key or resolve_env_api_key(provider)
    if not resolved_key and not cfg.llm.get_key_for(provider):
        resolved_key = click.prompt(
            f"Enter API key for {provider} (leave blank to use env var later)",
            default="",
            hide_input=True,
            show_default=False,
        )

    cfg.llm.provider = provider
    if resolved_key:
        cfg.llm.api_key = resolved_key
        cfg.llm.provider_keys[provider] = resolved_key
    if model:
        cfg.llm.model = model
        cfg.llm.provider_models[provider] = model

    cfg.llm.fallback_providers = [
        p.strip() for p in fallback.split(",") if p.strip() and p.strip() != provider
    ]

    for item in fallback_key:
        if "=" in item:
            p, k = item.split("=", 1)
            cfg.llm.provider_keys[p.strip()] = k.strip()

    for item in fallback_model:
        if "=" in item:
            p, m = item.split("=", 1)
            cfg.llm.provider_models[p.strip()] = m.strip()

    save_config(cfg)
    console.print(
        f"[green]Updated LLM chain:[/green] {cfg.llm.provider} -> "
        + (", ".join(cfg.llm.fallback_providers) or "none")
    )


@cli.command("add-experience")
@click.argument("source_path", type=click.Path(exists=True, path_type=Path))
def add_experience(source_path: Path) -> None:
    """Import a .txt/.md/.pdf/.docx resume or notes file into profile experiences."""
    from core.document_parser import SUPPORTED_EXTENSIONS, extract_text

    exp_dir, _, _ = _get_profile_dirs()
    suffix = source_path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise click.ClickException(f"Unsupported file type: {suffix}")

    text = extract_text(source_path)
    dest = exp_dir / f"{source_path.stem}.txt"
    dest.write_text(text, encoding="utf-8")
    restrict_local_permissions(dest, is_dir=False)
    console.print(f"[green]Saved experience text to[/green] {dest}")


@cli.command()
@click.option("--platform", "platforms", multiple=True, help="Platforms to search (linkedin, naukri, indeed, web_ats).")
@click.option("--title", "titles", multiple=True, help="Override job titles.")
@click.option("--location", "locations", multiple=True, help="Override locations.")
@click.option("--ats-board", "ats_boards", multiple=True, help="Public ATS board (e.g. greenhouse:stripe, lever:netflix).")
@click.option("--max-results", type=int, default=20, show_default=True)
@click.option("--min-score", type=int, default=None, help="Override minimum match score.")
@click.option("--headless/--visible", default=False, show_default=True, help="Run Playwright headless or visible.")
@click.option("--save/--no-save", default=True, show_default=True, help="Save discovered jobs to SQLite.")
def search(
    platforms: tuple[str, ...],
    titles: tuple[str, ...],
    locations: tuple[str, ...],
    ats_boards: tuple[str, ...],
    max_results: int,
    min_score: int | None,
    headless: bool,
    save: bool,
) -> None:
    """Search configured job portals and public ATS boards."""
    from bot.bot import SEARCHERS
    from bot.browser import BrowserManager

    cfg = _require_config()
    db = _get_db()

    if titles:
        cfg.search_criteria.job_titles = list(titles)
    if locations:
        cfg.search_criteria.locations = list(locations)
    if ats_boards:
        cfg.search_criteria.ats_boards = list(ats_boards)
    cfg.search_criteria.max_results_per_search = max_results
    if min_score is not None:
        cfg.bot.min_match_score = min_score

    active_platforms = list(platforms) if platforms else list(cfg.bot.enabled_platforms)
    needs_browser = any(p in ("linkedin", "indeed", "naukri", "internshala") for p in active_platforms)

    browser = None
    page = None
    if needs_browser:
        cfg.bot.apply_mode = "full_auto" if headless else "watch"
        browser = BrowserManager(cfg)
        page = browser.get_page()

    results: list[ScoredJob] = []
    try:
        for plat in active_platforms:
            searcher_cls = SEARCHERS.get(plat)
            if not searcher_cls:
                console.print(f"[yellow]Unknown platform skipped:[/yellow] {plat}")
                continue
            searcher = searcher_cls()
            console.print(f"[cyan]Searching {plat}...[/cyan]")
            for raw_job in searcher.search(cfg.search_criteria, page=page):
                scored = score_job(raw_job, cfg, db)
                results.append(scored)
                if save and scored.pass_filter and not db.exists(raw_job.external_id, raw_job.platform):
                    db.save_application(
                        external_id=raw_job.external_id,
                        platform=raw_job.platform,
                        job_title=raw_job.title,
                        company=raw_job.company,
                        location=raw_job.location,
                        salary=raw_job.salary,
                        apply_url=raw_job.apply_url,
                        match_score=scored.score,
                        resume_path=None,
                        cover_letter_path=None,
                        cover_letter_text=None,
                        status="discovered",
                        error_message=None,
                    )
    finally:
        if browser:
            browser.close()

    table = Table(title=f"Search Results ({len(results)} found)")
    table.add_column("Score", justify="right", style="cyan")
    table.add_column("Pass")
    table.add_column("Platform")
    table.add_column("Title")
    table.add_column("Company")
    table.add_column("Location")
    table.add_column("Note")

    for item in results:
        table.add_row(
            str(item.score),
            "[green]YES[/green]" if item.pass_filter else "[dim]NO[/dim]",
            item.raw.platform,
            item.raw.title[:40],
            item.raw.company[:24],
            (item.raw.location or "")[:20],
            item.skip_reason or "",
        )
    console.print(table)


@cli.command()
@click.option("--job-id", type=int, default=None, help="Database application ID from `autoapply search`.")
@click.option("--url", default="", help="Direct job URL (Greenhouse/Lever/accessible career page).")
@click.option("--jd-file", type=click.Path(exists=True, path_type=Path), default=None, help="Path to local job description text file.")
@click.option("--title", default="", help="Job title (used with --jd-file).")
@click.option("--company", default="", help="Company name (used with --jd-file).")
@click.option("--template", type=click.Choice(AVAILABLE_TEMPLATES), default=None, help="LaTeX template override.")
@click.option("--skip-cover-letter", is_flag=True, help="Only generate tailored resume.")
def tailor(
    job_id: int | None,
    url: str,
    jd_file: Path | None,
    title: str,
    company: str,
    template: str | None,
    skip_cover_letter: bool,
) -> None:
    """Generate tailored LaTeX (.tex) and PDF resume + cover letter for a job."""
    from bot.search.web_ats import fetch_job_from_url

    cfg = _require_config()
    if not check_ai_available(cfg.llm):
        raise click.ClickException(
            "No LLM API key configured. Run `autoapply config-llm` or set NVIDIA_API_KEY / GEMINI_API_KEY."
        )

    db = _get_db()
    exp_dir, res_dir, cl_dir = _get_profile_dirs()
    exp_files = [p for p in exp_dir.glob("*.txt") if p.name.lower() != "readme.txt"]
    if not exp_files:
        raise click.ClickException(
            f"No experience files found in {exp_dir}. Run `autoapply add-experience <resume>` first."
        )

    if job_id is not None:
        app = db.get_application(job_id)
        if not app:
            raise click.ClickException(f"Application ID {job_id} not found.")
        raw_desc = ""
        if app.description_path and Path(app.description_path).exists():
            raw_desc = Path(app.description_path).read_text(encoding="utf-8", errors="ignore")
        if not raw_desc and app.apply_url:
            try:
                fetched = fetch_job_from_url(app.apply_url)
                raw_desc = fetched.description
            except Exception:
                raw_desc = f"{app.job_title} at {app.company} ({app.location or ''})"
        raw_job = RawJob(
            title=app.job_title,
            company=app.company,
            location=app.location or "",
            salary=app.salary,
            description=raw_desc or app.job_title,
            apply_url=app.apply_url,
            platform=app.platform,
            external_id=app.external_id,
            posted_at=None,
        )
        scored = ScoredJob(id=str(uuid.uuid4()), raw=raw_job, score=app.match_score, pass_filter=True, skip_reason=None)
    elif url:
        try:
            raw_job = fetch_job_from_url(url)
        except Exception as exc:
            raise click.ClickException(str(exc)) from exc
        if title:
            raw_job.title = title
        if company:
            raw_job.company = company
        scored = ScoredJob(id=str(uuid.uuid4()), raw=raw_job, score=100, pass_filter=True, skip_reason=None)
    elif jd_file is not None:
        jd_text = jd_file.read_text(encoding="utf-8")
        raw_job = RawJob(
            title=title or "Target Role",
            company=company or "Target Company",
            location="",
            salary=None,
            description=jd_text,
            apply_url="local://jd-file",
            platform="web_ats",
            external_id=f"local-{uuid.uuid4().hex[:10]}",
            posted_at=None,
        )
        scored = ScoredJob(id=str(uuid.uuid4()), raw=raw_job, score=100, pass_filter=True, skip_reason=None)
    else:
        raise click.ClickException("Specify one of --job-id, --url, or --jd-file.")

    chosen_template = template or cfg.latex.template
    resume_pdf, cl_txt, meta = generate_documents(
        job=scored,
        profile=cfg.profile,
        experience_dir=exp_dir,
        output_dir_resumes=res_dir,
        output_dir_cover_letters=cl_dir,
        llm_config=cfg.llm,
        skip_cover_letter=skip_cover_letter,
        latex_template=chosen_template,
    )

    console.print(f"[green]Tailored documents ready[/green] (provider: {meta.get('llm_provider')}, model: {meta.get('llm_model')})")
    console.print(f"  Resume PDF:       {resume_pdf}")
    console.print(f"  Resume LaTeX:     {meta.get('resume_tex_path')}")
    console.print(f"  Resume Markdown:  {meta.get('resume_md_path')}")
    if cl_txt:
        console.print(f"  Cover Letter TXT: {cl_txt}")
        console.print(f"  Cover Letter TEX: {meta.get('cover_letter_tex_path')}")
        console.print(f"  Cover Letter PDF: {meta.get('cover_letter_pdf_path')}")


def _load_answers_json(answers_json: Path | None) -> dict[str, Any]:
    """Load proposed form answers from a JSON object file, or return {}."""
    if answers_json is None:
        return {}
    try:
        loaded = json.loads(answers_json.read_text(encoding="utf-8"))
    except Exception as exc:
        raise click.ClickException(f"Invalid --answers-json file: {exc}") from exc
    if not isinstance(loaded, dict):
        raise click.ClickException("--answers-json must contain a JSON object.")
    return loaded


@cli.command("apply")
@click.argument("job_url", required=False, default=None)
@click.option("--job-id", type=int, default=None, help="Apply to a single discovered job ID from SQLite.")
@click.option("--jd-file", type=click.Path(exists=True, path_type=Path), default=None, help="Optional JD text file (use when portal blocks automated fetch).")
@click.option("--resume-md", type=click.Path(exists=True, path_type=Path), default=None, help="Optional pre-tailored Markdown resume.")
@click.option("--cover-letter-file", type=click.Path(exists=True, path_type=Path), default=None, help="Optional pre-written formal cover letter text.")
@click.option("--company", default="", help="Optional company name override.")
@click.option("--title", default="", help="Optional job title override.")
@click.option("--location", default="", help="Optional location override.")
@click.option("--domain", default="", help="Optional official employer domain for research.")
@click.option("--template", type=click.Choice(AVAILABLE_TEMPLATES), default="classic", show_default=True)
@click.option("--fetch-live", is_flag=True, help="Fetch live official company pages for research.")
@click.option("--inspect-browser", is_flag=True, help="Stage B: inspect permitted ATS form controls in an isolated browser without submitting.")
@click.option("--approve", is_flag=True, help="Record explicit SHA-256 human approval after interactive confirmation (never bypasses manual portals).")
@click.option("--mode", type=click.Choice(["dry-run", "review", "watch", "full_auto"]), default="review", show_default=True)
@click.option("--max-apply", type=int, default=10, show_default=True, help="Maximum applications in this CLI run.")
@click.option("--site-terms-verified", is_flag=True, help="Confirm applicable career page terms were verified.")
@click.option(
    "--answers-json",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to JSON file of approved form answers.",
)
def apply_cmd(
    job_url: str | None,
    job_id: int | None,
    jd_file: Path | None,
    resume_md: Path | None,
    cover_letter_file: Path | None,
    company: str,
    title: str,
    location: str,
    domain: str,
    template: str,
    fetch_live: bool,
    inspect_browser: bool,
    approve: bool,
    mode: str,
    max_apply: int,
    site_terms_verified: bool,
    answers_json: Path | None,
) -> None:
    """Apply via a guided single-URL session or existing SQLite queue."""
    if job_url:
        _run_guided_apply_cli(
            job_url=job_url,
            jd_file=jd_file,
            resume_md=resume_md,
            cover_letter_file=cover_letter_file,
            company=company,
            title=title,
            location=location,
            domain=domain,
            template=template,
            fetch_live=fetch_live,
            inspect_browser=inspect_browser,
            approve=approve,
            mode=mode,
            site_terms_verified=site_terms_verified,
        )
        return

    from bot.bot import APPLIERS
    from bot.browser import BrowserManager
    from core.policy import PortalAction, evaluate_portal_policy

    submitted_answers = _load_answers_json(answers_json)

    cfg = _require_config()
    db = _get_db()
    exp_dir, res_dir, cl_dir = _get_profile_dirs()
    cap = min(max_apply, cfg.bot.max_applications_per_day)

    if job_id is not None:
        target = db.get_application(job_id)
        if not target:
            raise click.ClickException(f"Application ID {job_id} not found.")
        targets = [target]
    else:
        targets = db.get_all_applications(status="discovered", limit=cap)

    if not targets:
        console.print("[yellow]No 'discovered' jobs found. Run `autoapply search` first.[/yellow]")
        return

    browser = None
    page = None
    if mode != "dry-run":
        cfg.bot.apply_mode = "watch" if mode in ("review", "watch") else "full_auto"

    applied_count = 0
    try:
        from core.liveness import CLOSED, check_job_liveness

        for app in targets[:cap]:
            liveness = check_job_liveness(app.apply_url)
            if liveness.status == CLOSED:
                db.update_status(app.id, "closed", liveness.reason)
                console.print(f"\n[dim]Skipped closed posting:[/dim] {app.job_title} @ {app.company} ({liveness.reason})")
                continue

            raw_job = RawJob(
                title=app.job_title,
                company=app.company,
                location=app.location or "",
                salary=app.salary,
                description=app.job_title,
                apply_url=app.apply_url,
                platform=app.platform,
                external_id=app.external_id,
                posted_at=None,
            )
            scored = ScoredJob(id=f"app-{app.id}", raw=raw_job, score=app.match_score, pass_filter=True, skip_reason=None)

            resume_pdf = Path(app.resume_path) if app.resume_path and Path(app.resume_path).exists() else None
            cl_text = app.cover_letter_text or ""

            if resume_pdf is None and check_ai_available(cfg.llm):
                try:
                    resume_pdf, cl_path, meta = generate_documents(
                        job=scored,
                        profile=cfg.profile,
                        experience_dir=exp_dir,
                        output_dir_resumes=res_dir,
                        output_dir_cover_letters=cl_dir,
                        llm_config=cfg.llm,
                        skip_cover_letter=not cfg.bot.cover_letter_enabled,
                        latex_template=cfg.latex.template,
                    )
                    if cl_path and cl_path.exists():
                        cl_text = cl_path.read_text(encoding="utf-8")
                except Exception as exc:
                    console.print(f"[yellow]Doc tailoring failed ({exc}); using fallback resume if set.[/yellow]")

            if resume_pdf is None and cfg.profile.fallback_resume_path:
                fb = Path(cfg.profile.fallback_resume_path)
                if fb.exists():
                    resume_pdf = fb

            console.print(f"\n[bold]{app.job_title}[/bold] @ {app.company} ({app.platform}) — score {app.match_score}")
            console.print(f"  URL: {app.apply_url}")
            if resume_pdf:
                console.print(f"  Resume: {resume_pdf}")

            if mode == "dry-run":
                console.print("  [cyan][dry-run][/cyan] Skipping submission.")
                continue

            policy_decision = evaluate_portal_policy(
                app.apply_url,
                app.platform,
                site_terms_verified=site_terms_verified,
            )
            if policy_decision.action != PortalAction.ASSISTED_FILL_ALLOWED:
                db.update_status(app.id, "manual_required", policy_decision.reason)
                console.print(f"  [yellow]Policy handoff ({policy_decision.action.value}):[/yellow] {policy_decision.reason}")
                console.print(f"  Open in your browser: {app.apply_url}")
                continue

            from core.state_machine import ApplicationState
            from core.submission_controller import execute_controlled_submission

            snapshot = db.get_latest_approval_snapshot(app.id)
            wf_state = db.get_workflow_state(app.id)
            if snapshot is None or wf_state != ApplicationState.HUMAN_SUBMISSION_APPROVAL.value:
                reason = (
                    f"Missing explicit SHA-256 approval or HUMAN_SUBMISSION_APPROVAL state "
                    f"(current: {wf_state}); run prepare/verify/review --approve first."
                )
                db.update_status(app.id, "manual_required", reason)
                console.print(f"  [yellow]Approval gate blocked submission:[/yellow] {reason}")
                continue

            if not click.confirm("Proceed to open and submit this approved application?", default=False):
                db.update_status(app.id, "skipped", "Declined during CLI submission confirmation")
                continue

            platform_key = detect_ats(app.apply_url) or app.platform
            applier_cls = APPLIERS.get(platform_key)
            if not applier_cls:
                db.update_status(app.id, "manual_required", f"No applier for {platform_key}")
                console.print(f"  [yellow]Manual apply needed:[/yellow] open {app.apply_url} in your browser.")
                continue

            resume_bytes = resume_pdf.read_bytes() if resume_pdf and resume_pdf.exists() else b""
            ver_row = db.get_latest_verification_report(app.id)
            if ver_row is not None and not ver_row["passed"]:
                reason = f"Verification failed: {ver_row.get('summary') or 'unverified package'}"
                db.update_status(app.id, "manual_required", reason)
                console.print(f"  [yellow]Verification gate blocked submission:[/yellow] {reason}")
                continue

            held_result: list = []

            if page is None:
                browser = BrowserManager(cfg)
                page = browser.get_page()

            def _do_controlled_submit() -> tuple[bool, str]:
                res = applier_cls(page).apply(scored, resume_pdf, cl_text, cfg.profile)
                held_result.append(res)
                if res.success:
                    return True, f"Submitted via {platform_key} applier"
                if res.captcha_detected or res.login_required or res.manual_required:
                    raise RuntimeError(res.error_message or "Manual intervention required during submit")
                return False, res.error_message or "Submission failed"

            sub_res = execute_controlled_submission(
                db=db,
                application_id=app.id,
                employer=app.company,
                job_title=app.job_title,
                job_url=app.apply_url,
                platform=app.platform,
                resume_bytes=resume_bytes,
                cover_letter_text=cl_text,
                proposed_answers=submitted_answers,
                snapshot=snapshot,
                human_approved=True,
                submit_fn=_do_controlled_submit,
                site_terms_verified=site_terms_verified,
                actor="cli:apply",
            )
            if sub_res.submitted:
                applied_count += 1
                db.update_status(app.id, "applied", sub_res.confirmation_evidence or "Applied via CLI")
                console.print("  [green]Applied (CONFIRMED)![/green]")
            elif not sub_res.permitted or sub_res.final_state == ApplicationState.UNKNOWN:
                raw_res = held_result[0] if held_result else None
                status = "login_required" if (raw_res and raw_res.login_required) else "manual_required"
                db.update_status(app.id, status, sub_res.reason)
                console.print(f"  [yellow]Manual handoff ({sub_res.final_state.value}):[/yellow] {sub_res.reason}")
                console.print(f"  Open in your browser: {app.apply_url}")
            else:
                db.update_status(app.id, "error", sub_res.reason)
                console.print(f"  [red]Failed:[/red] {sub_res.reason}")
    finally:
        if browser:
            browser.close()

    console.print(f"\nDone. Submitted {applied_count} application(s).")


@cli.command()
@click.option("--status", default=None, help="Filter by status (discovered, applied, manual_required, etc.).")
@click.option("--platform", default=None, help="Filter by platform.")
@click.option("--limit", type=int, default=25, show_default=True)
def history(status: str | None, platform: str | None, limit: int) -> None:
    """List tracked jobs, statuses, and workflow states from SQLite."""
    db = _get_db()
    rows = db.get_all_applications(status=status, platform=platform, limit=limit)
    table = Table(title="Application History")
    table.add_column("ID", justify="right")
    table.add_column("Platform")
    table.add_column("Score", justify="right")
    table.add_column("Status")
    table.add_column("Workflow")
    table.add_column("Title")
    table.add_column("Company")
    for app in rows:
        table.add_row(
            str(app.id),
            app.platform,
            str(app.match_score),
            app.status,
            app.workflow_state,
            app.job_title[:34],
            app.company[:22],
        )
    console.print(table)


@cli.command("check-liveness")
@click.option("--limit", type=int, default=20, show_default=True)
def check_liveness_cmd(limit: int) -> None:
    """Check whether discovered jobs in SQLite are still open or closed."""
    from core.liveness import CLOSED, check_job_liveness

    db = _get_db()
    rows = db.get_all_applications(status="discovered", limit=limit)
    if not rows:
        console.print("[yellow]No 'discovered' jobs to check.[/yellow]")
        return

    table = Table(title="Posting Liveness Check")
    table.add_column("ID", justify="right")
    table.add_column("Company")
    table.add_column("Title")
    table.add_column("Vendor")
    table.add_column("Status")
    table.add_column("Reason")

    for app in rows:
        res = check_job_liveness(app.apply_url)
        if res.status == CLOSED:
            db.update_status(app.id, "closed", res.reason)
        color = "red" if res.status == CLOSED else ("green" if res.status == "open" else "yellow")
        table.add_row(
            str(app.id),
            app.company[:20],
            app.job_title[:32],
            res.vendor,
            f"[{color}]{res.status}[/{color}]",
            res.reason[:40],
        )
    console.print(table)


@cli.command("qa")
@click.option("--question", "-q", required=True, help="Screening question to answer.")
@click.option("--title", default="", help="Target job title.")
@click.option("--company", default="", help="Target company name.")
def qa_cmd(question: str, title: str, company: str) -> None:
    """Answer an application screening question using profile + LLM."""
    from core.qa_engine import answer_screening_question

    cfg = _require_config()
    exp_dir, _, _ = _get_profile_dirs()
    ans = answer_screening_question(
        question=question,
        profile=cfg.profile,
        experience_dir=exp_dir,
        llm_config=cfg.llm,
        job_title=title,
        company=company,
    )
    console.print(ans or "[yellow]No answer could be generated.[/yellow]")


@cli.command("context")
def context_cmd() -> None:
    """Print non-secret profile, criteria, and experience notes as JSON."""
    import json

    from core.package_builder import get_non_secret_context

    click.echo(json.dumps(get_non_secret_context(get_data_dir()), indent=2))


@cli.command("render-latex")
@click.option("--company", required=True, help="Target company name.")
@click.option("--title", required=True, help="Target job title.")
@click.option("--resume-md", type=click.Path(exists=True, path_type=Path), required=True, help="Path to tailored Markdown resume.")
@click.option("--cover-letter-file", type=click.Path(exists=True, path_type=Path), default=None, help="Optional path to cover letter body text.")
@click.option("--template", type=click.Choice(AVAILABLE_TEMPLATES), default="classic", show_default=True)
@click.option("--job-id", type=int, default=None, help="Optional DB job ID.")
def render_latex_cmd(
    company: str,
    title: str,
    resume_md: Path,
    cover_letter_file: Path | None,
    template: str,
    job_id: int | None,
) -> None:
    """Render Markdown resume & cover letter directly to LaTeX (.tex) + PDF."""
    import json

    from core.package_builder import render_latex_package

    cl_text = cover_letter_file.read_text(encoding="utf-8") if cover_letter_file else ""
    out = render_latex_package(
        company=company,
        job_title=title,
        resume_markdown=resume_md.read_text(encoding="utf-8"),
        cover_letter_text=cl_text,
        template=template,
        job_id=job_id,
        data_dir=get_data_dir(),
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("analyze")
@click.option("--url", required=True, help="Job posting URL.")
@click.option("--title", default="", help="Job title.")
@click.option("--company", default="", help="Company name.")
@click.option("--location", default="", help="Location.")
@click.option("--jd-file", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--requisition-id", default="", help="Optional requisition ID.")
def analyze_cmd(
    url: str,
    title: str,
    company: str,
    location: str,
    jd_file: Path | None,
    requisition_id: str,
) -> None:
    """Analyze a job URL/JD (liveness, policy, dedup, scam) and persist ANALYZED."""
    import json

    from core.workflow import analyze_posting

    desc = jd_file.read_text(encoding="utf-8") if jd_file else ""
    out = analyze_posting(
        _get_db(),
        url=url,
        title=title,
        company=company,
        description=desc,
        location=location,
        requisition_id=requisition_id,
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("score")
@click.option("--job-id", type=int, required=True, help="Application ID.")
@click.option("--jd-file", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--min-score", type=int, default=None)
def score_cmd(job_id: int, jd_file: Path | None, min_score: int | None) -> None:
    """Run two-stage Fit Gate on an analyzed job."""
    import json

    from core.workflow import _resolve_user_paths, score_application

    job_payload = {"description": jd_file.read_text(encoding="utf-8")} if jd_file else None
    profile_path, facts_dir, _ = _resolve_user_paths(get_data_dir())
    out = score_application(
        _get_db(),
        job_id,
        job_payload=job_payload,
        profile_path=profile_path,
        facts_dir=facts_dir,
        min_score=min_score,
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("research")
@click.option("--company", required=True, help="Employer name.")
@click.option("--domain", default="", help="Official domain.")
@click.option("--role", default="", help="Target role.")
@click.option("--fetch-live", is_flag=True, help="Fetch official about/careers pages.")
def research_cmd(company: str, domain: str, role: str, fetch_live: bool) -> None:
    """Run source-tiered company research and draft referral notes."""
    import json

    from core.workflow import research_employer

    out = research_employer(
        _get_db(),
        company=company,
        official_domain=domain,
        target_role=role,
        fetch_live=fetch_live,
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("prepare")
@click.option("--job-id", type=int, required=True, help="Application ID.")
@click.option("--resume-md", type=click.Path(exists=True, path_type=Path), required=True)
@click.option("--cover-letter-file", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--template", type=click.Choice(AVAILABLE_TEMPLATES), default="classic")
def prepare_cmd(
    job_id: int,
    resume_md: Path,
    cover_letter_file: Path | None,
    template: str,
) -> None:
    """Prepare verified LaTeX/PDF package and advance to DOCUMENTS_GENERATED."""
    import json

    from core.workflow import _resolve_user_paths, prepare_application_package

    _, facts_dir, _ = _resolve_user_paths(get_data_dir())
    cl_text = cover_letter_file.read_text(encoding="utf-8") if cover_letter_file else ""
    out = prepare_application_package(
        _get_db(),
        job_id,
        resume_markdown=resume_md.read_text(encoding="utf-8"),
        cover_letter_text=cl_text,
        template=template,
        facts_dir=facts_dir,
        data_dir=get_data_dir(),
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("verify")
@click.option("--job-id", type=int, required=True, help="Application ID.")
@click.option("--resume-md", type=click.Path(exists=True, path_type=Path), required=True)
def verify_cmd(job_id: int, resume_md: Path) -> None:
    """Run offline deterministic verification and ATS PDF check."""
    import json

    from core.contracts import DocumentBuildMetadata, TailoredDocumentBundle
    from core.workflow import _resolve_user_paths, verify_application

    profile_path, facts_dir, answer_memory_path = _resolve_user_paths(get_data_dir())
    md_text = resume_md.read_text(encoding="utf-8")
    bundle = TailoredDocumentBundle(
        resume_markdown=md_text,
        metadata=DocumentBuildMetadata(),
    )
    out = verify_application(
        _get_db(),
        job_id,
        bundle=bundle,
        facts_dir=facts_dir,
        profile_path=profile_path,
        answer_memory_path=answer_memory_path,
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("form")
@click.option("--job-id", type=int, required=True, help="Application ID.")
@click.option("--fields-json", type=click.Path(exists=True, path_type=Path), required=True)
@click.option("--site-terms-verified", is_flag=True)
def form_cmd(job_id: int, fields_json: Path, site_terms_verified: bool) -> None:
    """Classify form fields and produce canonical answer/handoff plan."""
    import json

    from core.workflow import _resolve_user_paths, inspect_application_form

    profile_path, _, answer_memory_path = _resolve_user_paths(get_data_dir())
    raw_fields = json.loads(fields_json.read_text(encoding="utf-8"))
    out = inspect_application_form(
        _get_db(),
        job_id,
        raw_fields=raw_fields,
        profile_path=profile_path,
        answer_memory_path=answer_memory_path,
        site_terms_verified=site_terms_verified,
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("review")
@click.option("--job-id", type=int, required=True, help="Application ID.")
@click.option("--approve", is_flag=True, help="Grant explicit SHA-256 submission approval.")
@click.option(
    "--answers-json",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to JSON file of proposed form answers.",
)
def review_cmd(job_id: int, approve: bool, answers_json: Path | None) -> None:
    """Review application package and optionally record SHA-256 approval snapshot."""
    from core.workflow import review_and_approve_application

    answers = _load_answers_json(answers_json)
    out = review_and_approve_application(
        _get_db(), job_id, proposed_answers=answers, approve=approve
    )
    click.echo(json.dumps(out, indent=2))


@cli.command("install-skills")
@click.option(
    "--target",
    type=click.Choice(["codex", "claude", "opencode", "all"]),
    default="all",
    show_default=True,
    help="Target AI coding agent skill location.",
)
@click.option(
    "--scope",
    type=click.Choice(["project", "user"]),
    default="project",
    show_default=True,
    help="Install into the current repository (project) or user home directory (user).",
)
@click.option("--dry-run", is_flag=True, help="Preview skill destinations without writing files.")
@click.option(
    "--force",
    is_flag=True,
    help="Overwrite customized or conflicting files in destination skill directories.",
)
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable installation output.")
def install_skills_cmd(target: str, scope: str, dry_run: bool, force: bool, as_json: bool) -> None:
    """Install canonical ApplyForge Agent Skills into Codex, Claude Code, or OpenCode."""
    from core.skill_installer import install_skill

    summary = install_skill(
        target=target,  # type: ignore[arg-type]
        scope=scope,  # type: ignore[arg-type]
        project_dir=Path.cwd(),
        dry_run=dry_run,
        force=force,
    )
    if as_json:
        click.echo(json.dumps(summary.to_dict(), indent=2))
        return
    for res in summary.targets:
        conflict_note = (
            f" (conflicts: {', '.join(res.conflicting_files)}; pass --force to overwrite)"
            if res.conflicting_files
            else ""
        )
        click.echo(f"{res.target} ({res.status}): {res.destination} [{res.file_count} files]{conflict_note}")


def _run_guided_apply_cli(
    *,
    job_url: str,
    jd_file: Path | None,
    resume_md: Path | None,
    cover_letter_file: Path | None,
    company: str,
    title: str,
    location: str,
    domain: str,
    template: str,
    fetch_live: bool,
    inspect_browser: bool,
    approve: bool,
    mode: str,
    site_terms_verified: bool,
) -> None:
    """Render guided end-to-end personal application session for one JOB_URL."""
    from core.workflow import run_guided_application_session

    db = _get_db()
    jd_text = jd_file.read_text(encoding="utf-8") if jd_file else ""
    resume_markdown = resume_md.read_text(encoding="utf-8") if resume_md else ""
    cover_letter_text = cover_letter_file.read_text(encoding="utf-8") if cover_letter_file else ""

    res = run_guided_application_session(
        db,
        job_url=job_url,
        jd_text=jd_text,
        company=company,
        job_title=title,
        location=location,
        official_domain=domain,
        template=template,
        resume_markdown=resume_markdown,
        cover_letter_text=cover_letter_text,
        fetch_live_research=fetch_live,
        inspect_browser=inspect_browser,
        site_terms_verified=site_terms_verified,
        approve=approve,
        mode=mode,
        data_dir=get_data_dir(),
    )

    console.print("\n[bold cyan]ApplyForge · Application session[/bold cyan]")
    console.print(f"[bold]{res.get('job_title', 'Target Role')}[/bold] @ {res.get('company', 'Unknown')} (ID: {res.get('application_id')})")
    console.print(f"URL: {job_url} | State: [bold]{res.get('workflow_state')}[/bold]")

    failure = res.get("failure")
    if res.get("analysis") is None and failure:
        console.print(f"[red]1. Job analysis failed ({failure['failure_stage']}):[/red] {failure['failure_root_cause']}")
        console.print(f"[yellow]Recovery:[/yellow] {failure['recovery_action']}")
        raise click.ClickException(failure["failure_root_cause"])

    analysis = res.get("analysis") or {}
    policy = analysis.get("policy") or {}
    fit = (res.get("fit") or {}).get("fit") or {}
    research = res.get("research") or {}
    pkg = (res.get("package") or {}).get("paths") or {}
    ver = (res.get("verification") or {}).get("report") or {}
    vqa = res.get("visual_qa") or {}
    form_plan = (res.get("form") or {}).get("form_plan") or {}

    console.print(f"1. Job analysis: [green]Complete[/green] (portal={analysis.get('portal')}, policy={policy.get('action')})")
    console.print(f"2. Candidate fit: [{'green' if fit.get('eligible') else 'yellow'}]{fit.get('decision', 'unknown')}[/] ({fit.get('total_score', 0)}/100)")
    console.print(f"3. Company research: [green]Complete[/green] ({len(research.get('claims', []))} claims captured)")
    console.print(
        f"4. Resume & cover letter: [green]Complete[/green] "
        f"(resume={pkg.get('resume_pdf_path', 'n/a')}, cl={pkg.get('cover_letter_pdf_path', 'none')})"
    )
    console.print(
        f"5. Document verification: [{'green' if ver.get('passed') else 'red'}]{'Passed' if ver.get('passed') else 'Failed'}[/] "
        f"(visual pages={vqa.get('page_count', 'n/a')}, warnings={len(vqa.get('warnings', []))})"
    )
    drafts = form_plan.get("drafts") or []
    conf_needed = sum(1 for d in drafts if d.get("requires_user_confirmation"))
    console.print(
        f"6. Application form prep: [yellow]{'User review required' if conf_needed or not drafts else 'Ready'}[/yellow] "
        f"(fields={len(drafts)}, confirmation_needed={conf_needed})"
    )
    console.print(f"7. Final approval: [{'green' if (res.get('review') or {}).get('approval_snapshot') else 'yellow'}]{res.get('workflow_state')}[/]")
    if failure:
        console.print(f"[red]Recorded failure ({failure['failure_stage']}):[/red] {failure['failure_root_cause']}")
        console.print(f"[yellow]Next step:[/yellow] {failure['recovery_action']}")
    console.print(f"Submission: Not yet submitted | Review command: applyforge application review {res.get('application_id')}")


@cli.command("status")
def status_cmd() -> None:
    """Show personal workspace readiness, tracked DB counts, and recent pilot runs."""
    from core.workflow import get_profile_summary

    db = _get_db()
    summary = get_profile_summary(get_data_dir())
    apps = db.get_all_applications(limit=10000)
    logs = db.get_dogfooding_logs(limit=5)

    state_counts: dict[str, int] = {}
    for app in apps:
        state_counts[app.workflow_state] = state_counts.get(app.workflow_state, 0) + 1

    table = Table(title="ApplyForge Personal Status")
    table.add_column("Area", style="cyan")
    table.add_column("Status")
    table.add_column("Details")
    table.add_row(
        "Profile & FactBank",
        "READY" if summary["profile_exists"] else "MISSING",
        f"{summary['fact_bank']['facts_count']} facts ({summary['fact_bank']['verified_claims']} verified claims), "
        f"{summary['answer_memory']['total_entries']} answer-memory entries",
    )
    table.add_row(
        "Tracked Applications",
        str(len(apps)),
        ", ".join(f"{k}={v}" for k, v in sorted(state_counts.items())) or "none",
    )
    table.add_row("Pilot Log Entries", str(len(logs)), f"Latest URL: {logs[0]['job_url']}" if logs else "No runs yet")
    console.print(table)


@cli.group("profile")
def profile_group() -> None:
    """Inspect local verified candidate profile and fact-bank summary."""


@profile_group.command("show")
def profile_show_cmd() -> None:
    """Display non-secret summary of profile.yaml, facts/, and answer-memory.yaml."""
    from core.workflow import get_profile_summary

    s = get_profile_summary(get_data_dir())
    table = Table(title="ApplyForge Profile Summary (Non-Secret)")
    table.add_column("Field", style="cyan")
    table.add_column("Value")
    table.add_row("Candidate", s["personal"]["full_name"] or "(not set)")
    table.add_row("Location", s["personal"]["location"] or "(not set)")
    table.add_row("Education", f"{s['education'].get('degree', '')} — {s['education'].get('institution', '')}".strip(" —"))
    table.add_row("FactBank Dir", s["fact_bank"]["dir"])
    table.add_row(
        "Facts / Verified Claims",
        f"{s['fact_bank']['facts_count']} facts | {s['fact_bank']['verified_claims']}/{s['fact_bank']['total_claims']} verified",
    )
    table.add_row("Technologies", ", ".join(s["fact_bank"]["technologies"][:20]) or "(none)")
    table.add_row(
        "Answer Memory",
        f"{s['answer_memory']['approved_entries']} approved / {s['answer_memory']['total_entries']} total",
    )
    console.print(table)


@cli.group("application")
def application_group() -> None:
    """Inspect and review tracked applications."""


@application_group.command("review")
@click.argument("application_id", type=int)
@click.option("--json", "as_json", is_flag=True, help="Output machine-readable review bundle.")
def application_review_cmd(application_id: int, as_json: bool) -> None:
    """Display complete review package, verification, forms, and failure log for ID."""
    from core.workflow import get_application_review_bundle

    try:
        bundle = get_application_review_bundle(_get_db(), application_id)
    except KeyError as exc:
        raise click.ClickException(str(exc)) from exc

    if as_json:
        click.echo(json.dumps(bundle, indent=2, default=str))
        return

    app = bundle["application"]
    ver = bundle.get("verification") or {}
    snap = bundle.get("approval_snapshot") or {}
    logs = bundle.get("dogfooding_logs") or []

    console.print(f"\n[bold cyan]Application #{application_id}[/bold cyan] — {app['job_title']} @ {app['company']}")
    console.print(f"URL: {app['apply_url']} | Platform: {app['platform']} | State: [bold]{bundle['workflow_state']}[/bold]")
    console.print(f"Fit Score: {app['match_score']} ({app.get('fit_decision') or 'n/a'}) | Status: {app['status']}")
    console.print(f"Resume PDF: {app.get('resume_path') or 'none'}")
    console.print(f"Cover Letter: {app.get('cover_letter_path') or 'none'}")
    console.print(f"Verification: {'PASSED' if ver.get('passed') else ('FAILED' if ver else 'NOT RUN')} — {ver.get('summary') or ''}")
    console.print(f"Approval Snapshot: {snap.get('snapshot_sha256') or 'Not yet approved'}")
    if logs:
        latest = logs[0]
        if latest.get("failure_stage"):
            console.print(f"[red]Latest Failure ({latest['failure_stage']}):[/red] {latest.get('failure_root_cause')}")
            console.print(f"[yellow]Recovery:[/yellow] {latest.get('recovery_action')}")


@cli.command("dogfood-report")
@click.option("--limit", type=int, default=20, show_default=True)
@click.option("--format", "fmt", type=click.Choice(["table", "md", "json"]), default="table", show_default=True)
def dogfood_report_cmd(limit: int, fmt: str) -> None:
    """Display private pilot dogfooding history and failure diagnostics."""
    logs = _get_db().get_dogfooding_logs(limit=limit)
    if fmt == "json":
        click.echo(json.dumps(logs, indent=2, default=str))
        return
    if fmt == "md":
        lines = ["| ID | AppID | Company | Role | Portal | Fit | Verify | State | Failure |", "|---|---|---|---|---|---|---|---|---|"]
        for row in logs:
            ver_txt = "PASS" if row["verification_passed"] else ("FAIL" if row["verification_passed"] is False else "N/A")
            lines.append(
                f"| {row['id']} | {row['application_id']} | {row['company']} | {row['job_title']} | "
                f"{row['portal']} | {row.get('fit_score') or '-'} | {ver_txt} | {row['workflow_state']} | "
                f"{row.get('failure_stage') or '-'} |"
            )
        click.echo("\n".join(lines))
        return

    table = Table(title="ApplyForge Private Dogfooding Pilot Log")
    table.add_column("ID", justify="right")
    table.add_column("App", justify="right")
    table.add_column("Company")
    table.add_column("Role")
    table.add_column("Fit")
    table.add_column("Verify")
    table.add_column("State")
    table.add_column("Failure / Recovery")
    for row in logs:
        ver_txt = "PASS" if row["verification_passed"] else ("FAIL" if row["verification_passed"] is False else "N/A")
        table.add_row(
            str(row["id"]),
            str(row["application_id"] or "-"),
            str(row["company"])[:18],
            str(row["job_title"])[:26],
            str(row.get("fit_score") if row.get("fit_score") is not None else "-"),
            ver_txt,
            str(row["workflow_state"]),
            str(row.get("failure_stage") or "-"),
        )
    console.print(table)


@cli.command("export")
@click.option("--out", type=click.Path(path_type=Path), default=Path("applications.csv"), show_default=True)
def export_cmd(out: Path) -> None:
    """Export application history to CSV."""
    db = _get_db()
    db.export_csv(out)
    console.print(f"[green]Exported CSV to[/green] {out}")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    try:
        cli.main(args=argv, standalone_mode=False)
        return 0
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 0


if __name__ == "__main__":
    sys.exit(main())
