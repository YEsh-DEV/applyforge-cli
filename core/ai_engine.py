"""AI Engine — generates tailored resumes and cover letters via LLM APIs.

Implements: FR-031 (AI availability check), FR-032 (document generation),
            FR-074 (multi-provider LLM).

Supports Anthropic, OpenAI, Google (Gemini), and DeepSeek as providers.
Falls back to static templates when no API key is configured.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from core.security_guard import redact_sensitive_data

logger = logging.getLogger(__name__)
_last_llm_meta = threading.local()

# Default models per provider
DEFAULT_MODELS = {
    "nvidia": "qwen/qwen4-35b-a3b",
    "anthropic": "claude-sonnet-4-20250514",
    "openai": "gpt-4o",
    "google": "gemini-3.5-flash-lite",
    "deepseek": "deepseek-chat",
}

GOOGLE_FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
)

# NVIDIA fallback models tried in order when the primary NVIDIA model is
# retired (410), not found (404), or transiently unavailable (503).
NVIDIA_FALLBACK_MODELS = (
    "qwen/qwen4-35b-a3b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
)

# API endpoints per provider
API_ENDPOINTS = {
    "nvidia": "https://integrate.api.nvidia.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "openai": "https://api.openai.com/v1/chat/completions",
    "google": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    "deepseek": "https://api.deepseek.com/v1/chat/completions",
}

SUPPORTED_PROVIDERS = tuple(API_ENDPOINTS.keys())

RESUME_PROMPT = """
You are an expert resume writer. Create a tailored, ATS-optimised resume for this specific job.

Instructions:
- Read ALL experience files below carefully
- Select only experiences and skills most relevant to THIS job
- Quantify achievements wherever numbers appear in the raw notes
- Use strong action verbs
- Keep content to one page worth of text
- Do NOT invent or exaggerate anything not present in the experience files

Output format — Markdown only, no preamble, no explanation:

# [Full Name]
[email] | [phone] | [location] | [linkedin if provided] | [portfolio if provided]

## Summary
2-3 sentences tailored specifically to this role and company.

## Experience
### [Job Title] — [Company] ([Start Year] - [End Year or Present])
- Achievement bullet using numbers where available
- Achievement bullet
...

## Skills
Comma-separated, relevant skills only.

## Education
[Degree] — [Institution] ([Year])

Omit any section for which there is no information.

---
EXPERIENCE FILES:
{experience_files_content}

---
JOB DESCRIPTION:
{job_description}

---
APPLICANT:
Name: {full_name}
Email: {email}
Phone: {phone}
Location: {location}
LinkedIn: {linkedin_url}
Portfolio: {portfolio_url}
"""

KB_RESUME_PROMPT = """
You are an expert resume writer. Create a polished, ATS-optimised resume using ONLY the data provided below.

STRICT RULES:
- Use ONLY the experiences, skills, education, projects, and certifications listed below
- Do NOT invent, fabricate, or embellish ANY information
- Do NOT add companies, roles, skills, or achievements not present in the data
- Do NOT guess dates, locations, or titles — use exactly what is provided
- You MAY rephrase and reword bullets for clarity, readability, impact, and ATS optimization
- You MAY use synonyms from the job description to better align bullet phrasing
- You MAY combine or split related bullets from the same role for better flow
- You MAY reorder content to best match the job description
- You MAY omit entries that are clearly irrelevant to this specific job
- Quantify achievements where numbers are already present in the data

PAGE LENGTH RULES — THIS IS CRITICAL:
- The resume MUST fill exactly ONE full US Letter page (no more, no less)
- Use the highest-ranked data first, then include lower-ranked data until the page is full
- Every experience role MUST have at least 2 bullet points — expand by rephrasing or splitting if needed
- If space remains, add more bullet points to the most relevant roles or include additional projects
- If too long, trim the least relevant bullets from the bottom — but keep at least 2 per role

Output format — Markdown only, no preamble, no explanation:

# {full_name}
{email} | {phone} | {location}{linkedin_line}

## Summary
{summary_text}

## Education
### [Institution] | [Location]
[Degree] | [Dates]

## Skills
**[Category]**: [comma-separated skills]

## Experience
### [Company] | [Location]
**[Job Title]** | [Dates]
- Achievement bullet (from provided data only)
- At least 2 bullets per role

## Projects
### [Project Name]
- Description bullet (from provided data only)

## Certifications
- [Certification name]

Omit any section that has no data.

---
JOB DESCRIPTION:
{job_description}

---
PROVIDED RESUME DATA (use ONLY this — do not add anything else):

{kb_data}
"""

COVER_LETTER_PROMPT = """
You are an expert career coach. Write a cover letter for this job application.

Instructions:
- 3 paragraphs, professional but not stiff
- Reference specific details from the job description
- Use relevant experiences from the experience files
- Do NOT use filler phrases like "I am excited to apply" or "I am a perfect fit"
- Do NOT repeat the resume — add context and personality
- Match tone to the company culture inferred from the job description
- Output ONLY the cover letter body — no date, no address, no salutation header, no sign-off

---
EXPERIENCE FILES:
{experience_files_content}

---
JOB DESCRIPTION:
{job_description}

---
APPLICANT:
Name: {full_name}
Bio / tone preference: {bio}
"""


def _resolve_provider_key(llm_config, provider: str) -> str:
    """Resolve API key for *provider* from LLMConfig or environment."""
    from config.settings import resolve_env_api_key

    if hasattr(llm_config, "get_key_for"):
        return str(llm_config.get_key_for(provider) or "")
    primary_prov = getattr(llm_config, "provider", "") or ""
    primary_key = getattr(llm_config, "api_key", "") or ""
    if provider == primary_prov and primary_key:
        return str(primary_key)
    provider_keys = getattr(llm_config, "provider_keys", {}) or {}
    if provider_keys.get(provider):
        return str(provider_keys[provider])
    return resolve_env_api_key(provider)


def _resolve_provider_model(llm_config, provider: str) -> str:
    """Resolve model identifier for *provider*."""
    if hasattr(llm_config, "get_model_for"):
        custom = str(llm_config.get_model_for(provider) or "")
    elif provider == getattr(llm_config, "provider", ""):
        custom = str(getattr(llm_config, "model", "") or "")
    else:
        custom = str((getattr(llm_config, "provider_models", {}) or {}).get(provider, ""))
    return custom or DEFAULT_MODELS.get(provider, "")


def resolve_llm_candidates(llm_config) -> list[tuple[str, str, str]]:
    """Build ordered, deduplicated list of (provider, api_key, model) candidates.

    Includes primary provider followed by configured ``fallback_providers``.
    """
    if not llm_config:
        return []

    ordered_providers: list[str] = []
    primary = getattr(llm_config, "provider", "") or ""
    if primary:
        ordered_providers.append(primary)
    for fb in getattr(llm_config, "fallback_providers", []) or []:
        if fb and fb not in ordered_providers:
            ordered_providers.append(fb)

    candidates: list[tuple[str, str, str]] = []
    for prov in ordered_providers:
        if prov not in API_ENDPOINTS:
            continue
        key = _resolve_provider_key(llm_config, prov)
        if not key:
            continue
        model = _resolve_provider_model(llm_config, prov)
        candidates.append((prov, key, model))
    return candidates


def check_ai_available(llm_config) -> bool:
    """Check if at least one LLM provider is configured with an API key."""
    return bool(resolve_llm_candidates(llm_config))


def validate_api_key(provider: str, api_key: str, model: str | None = None) -> bool:
    """Validate an API key by making a minimal test request.

    Args:
        provider: One of "anthropic", "openai", "google", "deepseek".
        api_key: The API key to validate.
        model: Optional model name override.

    Returns:
        True if the key is valid, False otherwise.
    """
    model = model or DEFAULT_MODELS.get(provider, "")
    try:
        _call_llm(provider, api_key, model, "Reply with OK", timeout=15)
        return True
    except Exception as e:
        logger.debug(
            "API key validation failed for %s: %s", provider, redact_sensitive_data(str(e))
        )
        return False


# Retry configuration (D-6)
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0  # seconds
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def _call_llm(
    provider: str,
    api_key: str,
    model: str,
    prompt: str,
    timeout: int = 120,
) -> str:
    """Call an LLM API with retry and exponential backoff (D-6).

    Retries up to MAX_RETRIES times on transient errors (429, 5xx, network
    errors) with exponential backoff (1s, 2s, 4s). Non-retryable errors
    (400, 401, 403, 404, 410) fail immediately so the caller falls through
    to the next model/provider without waiting on retries.

    All raised/logged error text is passed through redact_sensitive_data so
    API keys never leak into logs or error messages.

    Args:
        provider: One of "anthropic", "openai", "google", "deepseek", "nvidia".
        api_key: API key for the provider.
        model: Model identifier.
        prompt: The prompt to send.
        timeout: Request timeout in seconds.

    Returns:
        The generated text content.

    Raises:
        RuntimeError: If the API call fails after all retries.
    """
    def call_fn() -> str:
        if provider == "anthropic":
            return _call_anthropic(api_key, model, prompt, timeout)
        elif provider == "google":
            return _call_google(api_key, model, prompt, timeout)
        elif provider in ("openai", "deepseek", "nvidia"):
            return _call_openai_compatible(provider, api_key, model, prompt, timeout)
        raise RuntimeError(f"Unsupported LLM provider: {provider}")

    if provider not in SUPPORTED_PROVIDERS:
        raise RuntimeError(f"Unsupported LLM provider: {provider}")

    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            return call_fn()
        except RuntimeError as e:
            last_error = e
            # Don't retry auth/client errors or retired models (410) — fall
            # through to the fallback chain immediately.
            error_msg = str(e)
            if any(f"({code})" in error_msg for code in (400, 401, 403, 404, 410)):
                raise
            if attempt < MAX_RETRIES:
                delay = RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "LLM call attempt %d/%d failed (%s), retrying in %.1fs...",
                    attempt + 1, MAX_RETRIES + 1, redact_sensitive_data(str(e)), delay,
                )
                time.sleep(delay)
        except (requests.ConnectionError, requests.Timeout) as e:
            last_error = e
            if attempt < MAX_RETRIES:
                delay = RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "LLM call attempt %d/%d failed (%s), retrying in %.1fs...",
                    attempt + 1, MAX_RETRIES + 1, redact_sensitive_data(type(e).__name__), delay,
                )
                time.sleep(delay)

    raise RuntimeError(
        f"LLM call failed after {MAX_RETRIES + 1} attempts: "
        f"{redact_sensitive_data(str(last_error))}"
    )


def _call_anthropic(api_key: str, model: str, prompt: str, timeout: int) -> str:
    """Call Anthropic Messages API."""
    resp = requests.post(
        API_ENDPOINTS["anthropic"],
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 8192,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        _raise_api_error("Anthropic", resp)
    data = resp.json()
    return str(data["content"][0]["text"]).strip()


def _call_openai_compatible(
    provider: str, api_key: str, model: str, prompt: str, timeout: int
) -> str:
    """Call OpenAI-compatible API (OpenAI, DeepSeek)."""
    resp = requests.post(
        API_ENDPOINTS[provider],
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 8192,
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        _raise_api_error(provider.title(), resp)
    data = resp.json()
    return str(data["choices"][0]["message"]["content"]).strip()


def _call_google(api_key: str, model: str, prompt: str, timeout: int) -> str:
    """Call Google Gemini API."""
    url = API_ENDPOINTS["google"].format(model=model)
    resp = requests.post(
        url,
        params={"key": api_key},
        headers={"Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": 8192},
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        _raise_api_error("Google", resp)
    data = resp.json()
    return str(data["candidates"][0]["content"]["parts"][0]["text"]).strip()


def _raise_api_error(provider: str, resp: requests.Response) -> None:
    """Extract error message from API response and raise RuntimeError."""
    try:
        body = resp.json()
        msg = body.get("error", {})
        if isinstance(msg, dict):
            msg = msg.get("message", resp.text)
    except Exception as e:
        logger.debug("Failed to parse API error response: %s", e)
        msg = resp.text
    raise RuntimeError(
        f"{provider} API error ({resp.status_code}): {redact_sensitive_data(str(msg))}"
    )


def invoke_llm_with_meta(
    prompt: str, llm_config, timeout_seconds: int = 120
) -> tuple[str, str, str]:
    """Generate text using primary provider with automatic fallback chain.

    Returns:
        Tuple of (generated_text, used_provider, used_model).

    Raises:
        RuntimeError: If no AI provider is configured or all candidates fail.
    """
    candidates = resolve_llm_candidates(llm_config)
    if not candidates:
        raise RuntimeError(
            "No AI provider configured. Add an API key in Settings → AI Provider "
            "or set NVIDIA_API_KEY / GEMINI_API_KEY."
        )

    errors: list[str] = []
    for idx, (provider, api_key, model) in enumerate(candidates):
        models_to_try = [model]
        if provider == "google":
            for fb_model in GOOGLE_FALLBACK_MODELS:
                if fb_model not in models_to_try:
                    models_to_try.append(fb_model)
        elif provider == "nvidia":
            for fb_model in NVIDIA_FALLBACK_MODELS:
                if fb_model not in models_to_try:
                    models_to_try.append(fb_model)

        for m_idx, candidate_model in enumerate(models_to_try):
            try:
                text = _call_llm(provider, api_key, candidate_model, prompt, timeout_seconds)
                if idx > 0 or m_idx > 0:
                    logger.info("Fallback provider %s (%s) succeeded", provider, candidate_model)
                return text, provider, candidate_model
            except Exception as exc:
                err_str = redact_sensitive_data(str(exc))
                logger.warning(
                    "LLM provider %s (%s) failed: %s", provider, candidate_model, err_str
                )
                errors.append(f"{provider}({candidate_model}): {err_str}")
                # Only try sibling models on model-retired/404 or transient 503
                if provider in ("google", "nvidia") and any(
                    f"({code})" in err_str for code in ("410", "404", "503")
                ):
                    continue
                break

    raise RuntimeError(
        "All configured LLM providers failed: " + "; ".join(errors)
    )


def invoke_llm(prompt: str, llm_config, timeout_seconds: int = 120) -> str:
    """Generate text using the configured LLM provider (with fallback).

    Args:
        prompt: Full prompt text.
        llm_config: LLMConfig with provider, api_key, model, and optional fallback_providers.
        timeout_seconds: Maximum wait time (default 120s).

    Returns:
        Generated text content.

    Raises:
        RuntimeError: If no API key is configured or all configured providers fail.
    """
    text, used_provider, used_model = invoke_llm_with_meta(prompt, llm_config, timeout_seconds)
    _last_llm_meta.provider = used_provider
    _last_llm_meta.model = used_model
    return text


def read_all_experience_files(experience_dir: Path) -> str:
    """Read all .txt files from experience directory, excluding README.txt.

    Files are sorted alphabetically and concatenated with section separators.

    Args:
        experience_dir: Path to directory containing .txt files.

    Returns:
        Concatenated content string, or empty string if no files found.
    """
    if not experience_dir.exists():
        return ""

    parts: list[str] = []
    for f in sorted(experience_dir.glob("*.txt")):
        if f.name.lower() == "readme.txt":
            continue
        try:
            content = f.read_text(encoding="utf-8")
            parts.append(f"=== {f.name} ===\n{content}")
        except (UnicodeDecodeError, OSError) as e:
            logger.warning("Skipping unreadable experience file %s: %s", f.name, e)

    return "\n\n".join(parts)


def generate_documents(
    job,
    profile,
    experience_dir: Path,
    output_dir_resumes: Path,
    output_dir_cover_letters: Path,
    llm_config=None,
    skip_cover_letter: bool = False,
    latex_template: str = "classic",
) -> tuple[Path, Path | None, dict]:
    """Generate tailored resume and cover letter for a job application.

    Reads experience files, calls the configured LLM (with fallback) for
    resume (and optionally cover letter), renders LaTeX (.tex) + PDF outputs,
    and returns paths plus version metadata.

    Args:
        job: Object with ``.id`` (str), ``.raw.company`` (str),
             ``.raw.description`` (str).
        profile: UserProfile with full_name, email, phone, location,
                 linkedin_url, portfolio_url, bio.
        experience_dir: Path to experience .txt files.
        output_dir_resumes: Where to save resume .md, .tex, and .pdf files.
        output_dir_cover_letters: Where to save cover letter .txt, .tex, and .pdf files.
        llm_config: LLMConfig with provider, api_key, model, fallback_providers.
        skip_cover_letter: If True, skip cover letter generation.
        latex_template: Built-in LaTeX template name ("classic" | "modern" | "academic" | "minimal").

    Returns:
        Tuple of (resume_pdf_path, cover_letter_txt_path | None, version_meta).

    Raises:
        RuntimeError: If LLM invocation fails across all configured providers.
    """
    from core.latex_compiler import (
        build_cover_letter_context,
        compile_latex,
        markdown_to_resume_context,
        render_cover_letter_fallback_pdf,
        render_cover_letter_template,
        render_template,
    )
    from core.resume_renderer import render_resume_to_pdf

    experience_content = read_all_experience_files(experience_dir)

    safe_company = job.raw.company.replace(" ", "-").lower()
    date_str = datetime.now().strftime("%Y-%m-%d")
    base_name = f"{job.id}_{safe_company}_{date_str}"

    # Ensure output directories exist
    output_dir_resumes.mkdir(parents=True, exist_ok=True)
    output_dir_cover_letters.mkdir(parents=True, exist_ok=True)

    # Clear thread-local metadata so mocked invoke_llm falls back to config
    _last_llm_meta.provider = None
    _last_llm_meta.model = None

    # Generate resume via LLM (with provider fallback)
    resume_md_text = invoke_llm(
        RESUME_PROMPT.format(
            experience_files_content=experience_content,
            job_description=job.raw.description,
            full_name=profile.full_name,
            email=profile.email,
            phone=profile.phone_full,
            location=profile.location,
            linkedin_url=profile.linkedin_url or "N/A",
            portfolio_url=profile.portfolio_url or "N/A",
        ),
        llm_config,
    )
    llm_provider = getattr(_last_llm_meta, "provider", None) or (
        getattr(llm_config, "provider", None) if llm_config else None
    )
    llm_model = getattr(_last_llm_meta, "model", None) or (
        getattr(llm_config, "model", None) if llm_config else None
    )

    # Save resume Markdown + LaTeX (.tex) + PDF
    resume_md_path = output_dir_resumes / f"{base_name}.md"
    resume_tex_path = output_dir_resumes / f"{base_name}.tex"
    resume_pdf_path = output_dir_resumes / f"{base_name}.pdf"
    resume_md_path.write_text(resume_md_text, encoding="utf-8")

    latex_compiled = False
    try:
        resume_ctx = markdown_to_resume_context(resume_md_text, profile)
        resume_tex = render_template(latex_template, resume_ctx)
        resume_tex_path.write_text(resume_tex, encoding="utf-8")
        pdf_bytes = compile_latex(resume_tex)
        if pdf_bytes:
            resume_pdf_path.write_bytes(pdf_bytes)
            latex_compiled = True
    except Exception as exc:
        logger.warning("LaTeX resume rendering/compilation fallback to ReportLab: %s", exc)

    if not latex_compiled:
        render_resume_to_pdf(resume_md_text, resume_pdf_path)

    # Generate and save cover letter (.txt, .tex, and .pdf) unless disabled
    cl_path = None
    cl_tex_path = None
    cl_pdf_path = None
    if not skip_cover_letter:
        cover_letter_text = invoke_llm(
            COVER_LETTER_PROMPT.format(
                experience_files_content=experience_content,
                job_description=job.raw.description,
                full_name=profile.full_name,
                bio=profile.bio,
            ),
            llm_config,
        )
        cl_path = output_dir_cover_letters / f"{base_name}.txt"
        cl_path.write_text(cover_letter_text, encoding="utf-8")

        cl_tex_path = output_dir_cover_letters / f"{base_name}.tex"
        cl_pdf_path = output_dir_cover_letters / f"{base_name}.pdf"
        job_title = getattr(job.raw, "title", "") or ""
        cl_ctx = build_cover_letter_context(
            cover_letter_text,
            profile,
            job_title=job_title,
            company=job.raw.company,
        )
        cl_compiled = False
        try:
            cl_tex = render_cover_letter_template(latex_template, cl_ctx)
            cl_tex_path.write_text(cl_tex, encoding="utf-8")
            cl_pdf_bytes = compile_latex(cl_tex)
            if cl_pdf_bytes:
                cl_pdf_path.write_bytes(cl_pdf_bytes)
                cl_compiled = True
        except Exception as exc:
            logger.warning("LaTeX cover letter compilation fallback to ReportLab: %s", exc)

        if not cl_compiled:
            render_cover_letter_fallback_pdf(
                cover_letter_text,
                cl_pdf_path,
                profile=profile,
                job_title=job_title,
                company=job.raw.company,
            )

    version_meta = {
        "resume_md_path": str(resume_md_path),
        "resume_tex_path": str(resume_tex_path),
        "resume_pdf_path": str(resume_pdf_path),
        "cover_letter_tex_path": str(cl_tex_path) if cl_tex_path else None,
        "cover_letter_pdf_path": str(cl_pdf_path) if cl_pdf_path else None,
        "llm_provider": llm_provider,
        "llm_model": llm_model,
    }

    return resume_pdf_path, cl_path, version_meta


def _format_kb_data_for_prompt(context: dict) -> str:
    """Format structured KB context into a text block for the LLM prompt.

    Takes the same context dict produced by resume_assembler._build_context()
    and serializes it into a human-readable text block that the LLM can use.
    """
    lines: list[str] = []

    # Education
    for entry in context.get("education", []):
        inst = entry.get("institution", "")
        loc = entry.get("location", "")
        degree = entry.get("degree", "")
        dates = entry.get("dates", "")
        lines.append(f"EDUCATION: {inst} | {loc} | {degree} | {dates}")

    # Skills
    for group in context.get("skills", []):
        cat = group.get("category", "")
        entries = group.get("entries", "")
        lines.append(f"SKILLS ({cat}): {entries}")

    # Experience
    for comp in context.get("experience", []):
        company = comp.get("company", "")
        loc = comp.get("location", "")
        for role in comp.get("roles", []):
            title = role.get("title", "")
            dates = role.get("dates", "")
            lines.append(f"EXPERIENCE: {company} | {loc} | {title} | {dates}")
            for bullet in role.get("bullets", []):
                lines.append(f"  - {bullet}")

    # Projects
    for proj in context.get("projects", []):
        name = proj.get("name", "")
        lines.append(f"PROJECT: {name}")
        for bullet in proj.get("bullets", []):
            lines.append(f"  - {bullet}")

    # Certifications
    for entry in context.get("certifications", []):
        lines.append(f"CERTIFICATION: {entry.get('text', '')}")

    return "\n".join(lines)


def generate_resume_from_kb(
    context: dict,
    jd_text: str,
    llm_config,
) -> str:
    """Generate a resume markdown from structured KB data via LLM.

    The LLM is strictly instructed to use ONLY the provided KB data
    and not invent any experiences, skills, or achievements.

    Args:
        context: Structured context dict from _build_context() with
            name, email, phone, location, summary, experience, education,
            skills, projects, certifications.
        jd_text: Job description to tailor against.
        llm_config: LLMConfig with provider, api_key, model.

    Returns:
        Resume content as markdown string.

    Raises:
        RuntimeError: If LLM invocation fails.
    """
    kb_data = _format_kb_data_for_prompt(context)
    summary = context.get("summary", "")
    linkedin = context.get("linkedin_url", "")
    linkedin_line = f" | {linkedin}" if linkedin else ""

    prompt = KB_RESUME_PROMPT.format(
        full_name=context.get("name", ""),
        email=context.get("email", ""),
        phone=context.get("phone", ""),
        location=context.get("location", ""),
        linkedin_line=linkedin_line,
        summary_text=summary if summary else "Write a 2-3 sentence summary tailored to the job, based ONLY on the provided data.",
        job_description=jd_text,
        kb_data=kb_data,
    )

    return invoke_llm(prompt, llm_config)
