"""Application configuration and settings models.

Implements: FR-001 (data directory), FR-003 (configuration model),
            NFR-QW1 (keyring integration).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Keyring helpers — lazy-checked, graceful fallback to plaintext
# ---------------------------------------------------------------------------

_keyring_available: bool | None = None  # lazy-init sentinel
KEYRING_SERVICE = "autoapply"
KEYRING_KEY_NAME = "llm_api_key"
PROVIDER_ENV_VARS: dict[str, tuple[str, ...]] = {
    "nvidia": ("NVIDIA_API_KEY",),
    "google": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
}


def resolve_env_api_key(provider: str) -> str:
    """Return an API key from process environment variables for *provider*, if set."""
    for env_name in PROVIDER_ENV_VARS.get(provider, ()):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return ""


def resolve_env_model(provider: str) -> str:
    """Return a model override from process environment variables for *provider*, if set.

    Only ``NVIDIA_MODEL`` is honored (for the ``nvidia`` provider); other providers
    rely on LLMConfig model fields.
    """
    if provider == "nvidia":
        return os.environ.get("NVIDIA_MODEL", "").strip()
    return ""


def load_local_dotenv(env_path: Path | None = None) -> list[str]:
    """Load key=value pairs from a local .env file without overriding existing env vars."""
    target = env_path or (Path.cwd() / ".env")
    if not target.is_file():
        return []
    loaded_keys: list[str] = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
            loaded_keys.append(key)
    return loaded_keys


def _check_keyring() -> bool:
    """Return True if the OS keyring backend is usable. Result is cached."""
    global _keyring_available
    if _keyring_available is not None:
        return _keyring_available
    try:
        import keyring
        keyring.get_password(KEYRING_SERVICE, "__probe__")
        _keyring_available = True
    except Exception:
        _logger.warning("keyring unavailable — API key stored in plaintext config")
        _keyring_available = False
    return _keyring_available


class UserProfile(BaseModel):
    first_name: str
    last_name: str
    email: str
    phone_country_code: str = "+1"
    phone: str
    address_line1: str = ""
    address_line2: str = ""
    city: str
    state: str
    zip_code: str = ""
    country: str = "United States"
    bio: str
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    fallback_resume_path: str | None = None
    screening_answers: dict = {}

    # Backward-compatible property — used by AI engine prompts and Lever/Indeed
    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    # Backward-compatible property — formatted location string
    @property
    def location(self) -> str:
        parts = [self.city, self.state]
        loc = ", ".join(p for p in parts if p)
        if self.country and self.country != "United States":
            loc = f"{loc}, {self.country}" if loc else self.country
        return loc

    # Full phone with country code
    @property
    def phone_full(self) -> str:
        if self.phone_country_code and not self.phone.startswith("+"):
            return f"{self.phone_country_code}{self.phone}"
        return self.phone

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, data):
        """Accept old config format with full_name and location strings."""
        if isinstance(data, dict):
            # Migrate full_name → first_name + last_name
            if "full_name" in data and "first_name" not in data:
                parts = data.pop("full_name", "").split(None, 1)
                data["first_name"] = parts[0] if parts else ""
                data["last_name"] = parts[1] if len(parts) > 1 else ""
            # Migrate location → city + state
            if "location" in data and "city" not in data:
                loc = data.pop("location", "")
                parts = [p.strip() for p in loc.split(",")]
                data["city"] = parts[0] if parts else ""
                data["state"] = parts[1] if len(parts) > 1 else ""
                if len(parts) > 2:
                    data["country"] = parts[2]
        return data


class SearchCriteria(BaseModel):
    job_titles: list[str]
    locations: list[str]
    remote_only: bool = False
    salary_min: int | None = None
    keywords_include: list[str] = []
    keywords_exclude: list[str] = []
    experience_levels: list[str] = ["mid", "senior"]
    ats_boards: list[str] = []  # Public Greenhouse/Lever/Ashby board URLs or slugs
    max_results_per_search: int = 50


class ScheduleConfig(BaseModel):
    enabled: bool = False
    days_of_week: list[str] = ["mon", "tue", "wed", "thu", "fri"]
    start_time: str = "09:00"  # HH:MM in 24-hour local time
    end_time: str = "17:00"    # HH:MM in 24-hour local time


class LLMConfig(BaseModel):
    provider: str = ""  # "nvidia" | "google" | "anthropic" | "openai" | "deepseek"
    api_key: str = ""
    model: str = ""  # Empty = use default for provider
    fallback_providers: list[str] = []  # Ordered fallback provider names
    provider_keys: dict[str, str] = {}  # Optional per-provider API keys
    provider_models: dict[str, str] = {}  # Optional per-provider model overrides

    def get_key_for(self, provider: str) -> str:
        """Resolve API key for *provider* from config or environment."""
        if provider == self.provider and self.api_key:
            return self.api_key
        key = self.provider_keys.get(provider, "")
        if key:
            return key
        return resolve_env_api_key(provider)

    def get_model_for(self, provider: str) -> str:
        """Resolve model override for *provider*, or empty string for default.

        Precedence: explicit config model (primary provider) > NVIDIA_MODEL env var
        > per-provider provider_models override > provider default.
        """
        if provider == self.provider and self.model:
            return self.model
        env_model = resolve_env_model(provider)
        if env_model:
            return env_model
        return self.provider_models.get(provider, "")


class ResumeReuseConfig(BaseModel):
    """Configuration for smart resume reuse via Knowledge Base assembly."""
    enabled: bool = True
    min_score: float = 0.0
    min_experience_bullets: int = 6
    scoring_method: str = "auto"  # "tfidf" | "onnx" | "auto"
    cover_letter_strategy: str = "generate"  # "generate" | "template"


class LatexConfig(BaseModel):
    """Configuration for LaTeX resume compilation."""
    template: str = "classic"  # template name in templates/latex/
    font_family: str = "helvetica"  # helvetica, times, palatino
    font_size: int = 11  # 10, 11, 12
    margin: str = "0.75in"


class BrowserConfig(BaseModel):
    """Typed browser engine configuration using ApplyForge-owned profiles only."""

    engine: Literal["chromium", "brave", "chrome"] = "chromium"
    executable_path: str = ""
    headless: bool | None = None
    profile_dir: str = ""
    launch_timeout_ms: int = Field(default=30000, ge=1000)
    navigation_timeout_ms: int = Field(default=30000, ge=1000)


class BotConfig(BaseModel):
    enabled_platforms: list[str] = ["linkedin", "indeed"]
    min_match_score: int = 75
    max_applications_per_day: int = 50
    delay_between_applications_seconds: int = 45
    search_interval_seconds: int = 1800
    apply_mode: str = "full_auto"  # "full_auto" | "review" | "watch"
    watch_mode: bool = False  # Deprecated: use apply_mode instead
    cover_letter_enabled: bool = True
    cover_letter_template: str = ""
    schedule: ScheduleConfig = ScheduleConfig()


class AppConfig(BaseModel):
    profile: UserProfile
    search_criteria: SearchCriteria
    bot: BotConfig = BotConfig()
    llm: LLMConfig = LLMConfig()
    resume_reuse: ResumeReuseConfig = ResumeReuseConfig()
    latex: LatexConfig = LatexConfig()
    browser: BrowserConfig = BrowserConfig()
    company_blacklist: list[str] = []
    version: str = "2.0"


def resolve_browser_env() -> dict[str, str]:
    """Return APPLYFORGE_BROWSER* overrides from environment."""
    return {
        "engine": os.environ.get("APPLYFORGE_BROWSER", "").strip().lower(),
        "executable_path": os.environ.get("APPLYFORGE_BROWSER_EXECUTABLE", "").strip(),
        "headless": os.environ.get("APPLYFORGE_BROWSER_HEADLESS", "").strip().lower(),
        "profile_dir": os.environ.get("APPLYFORGE_BROWSER_PROFILE", "").strip(),
    }


def restrict_local_permissions(path: Path, *, is_dir: bool = False) -> None:
    """Restrict local file/directory permissions on POSIX (0o700 dirs, 0o600 files).

    Gracefully no-ops on non-POSIX platforms, non-existent paths, mocked path
    objects, or filesystems (e.g., FAT/NTFS) that do not support chmod.
    """
    if os.name != "posix":
        return
    try:
        target = path if isinstance(path, Path) else Path(path)
        if not target.exists():
            return
        mode = 0o700 if (is_dir or target.is_dir()) else 0o600
        target.chmod(mode)
    except (OSError, TypeError, AttributeError, ValueError):
        return


def get_data_dir() -> Path:
    override = os.environ.get("APPLYFORGE_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".autoapply"


def load_config() -> AppConfig | None:
    config_path = get_data_dir() / "config.json"
    if not config_path.exists():
        return None
    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    config = AppConfig(**data)

    # Retrieve API keys from keyring if available
    if _check_keyring():
        import keyring

        stored_key = keyring.get_password(KEYRING_SERVICE, KEYRING_KEY_NAME)
        if stored_key:
            config.llm.api_key = stored_key
        elif config.llm.api_key:
            # Migration: move plaintext key into keyring
            keyring.set_password(
                KEYRING_SERVICE, KEYRING_KEY_NAME, config.llm.api_key
            )
            _save_config_raw(config, strip_api_key=True)
            _logger.info("Migrated API key from config.json to OS keyring")

        for prov in PROVIDER_ENV_VARS:
            prov_key = keyring.get_password(KEYRING_SERVICE, f"{KEYRING_KEY_NAME}_{prov}")
            if prov_key:
                config.llm.provider_keys[prov] = prov_key
            elif config.llm.provider_keys.get(prov):
                keyring.set_password(
                    KEYRING_SERVICE, f"{KEYRING_KEY_NAME}_{prov}", config.llm.provider_keys[prov]
                )

    return config


def save_config(config: AppConfig) -> None:
    # Store API keys in keyring if possible
    if _check_keyring():
        import keyring

        if config.llm.api_key:
            keyring.set_password(
                KEYRING_SERVICE, KEYRING_KEY_NAME, config.llm.api_key
            )
        for prov, key in config.llm.provider_keys.items():
            if key:
                keyring.set_password(
                    KEYRING_SERVICE, f"{KEYRING_KEY_NAME}_{prov}", key
                )

    _save_config_raw(config, strip_api_key=_check_keyring())


def _save_config_raw(config: AppConfig, strip_api_key: bool = False) -> None:
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    restrict_local_permissions(data_dir, is_dir=True)
    config_path = data_dir / "config.json"
    dump = config.model_dump()
    if strip_api_key:
        dump.get("llm", {})["api_key"] = ""
        dump.get("llm", {})["provider_keys"] = {}
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(dump, f, indent=2)
    restrict_local_permissions(config_path, is_dir=False)


def is_first_run() -> bool:
    return not (get_data_dir() / "config.json").exists()
