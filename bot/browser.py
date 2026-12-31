"""Browser engine abstraction and persistent context management for ApplyForge.

Supports Playwright-managed Chromium (default), optional Brave, and optional
Google Chrome using strictly isolated ApplyForge-owned browser profiles.
No stealth flags, fingerprint spoofing, or security bypasses are permitted.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from config.settings import BrowserConfig, get_data_dir, resolve_browser_env

if TYPE_CHECKING:
    from config.settings import AppConfig

logger = logging.getLogger(__name__)

BrowserEngineName = Literal["chromium", "brave", "chrome"]
SUPPORTED_ENGINES: tuple[BrowserEngineName, ...] = ("chromium", "brave", "chrome")

_SAFE_LAUNCH_ARGS: tuple[str, ...] = (
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--no-default-browser-check",
)

# Forbidden everyday browser user-data directories that ApplyForge must never attach to.
_EVERYDAY_PROFILE_MARKERS: tuple[str, ...] = (
    ".config/google-chrome",
    ".config/chromium",
    ".config/bravesoftware",
    "google/chrome/user data",
    "bravesoftware/brave-browser/user data",
    "application support/google/chrome",
    "application support/bravesoftware",
    "mozilla/firefox/profiles",
)


@dataclass(frozen=True)
class BrowserDiagnostics:
    """Structured availability and configuration diagnostics for a browser engine."""

    engine: str
    available: bool
    executable_path: str | None
    source: str
    profile_dir: str
    headless: bool
    launch_timeout_ms: int
    navigation_timeout_ms: int
    notes: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _find_playwright_chromium(playwright: Any = None) -> str | None:
    """Locate Playwright-managed Chromium executable if installed."""
    if playwright is not None:
        try:
            exe = getattr(getattr(playwright, "chromium", None), "executable_path", None)
            if isinstance(exe, str) and os.path.isfile(exe):
                return exe
        except Exception as exc:
            logger.debug("Playwright executable_path probe failed: %s", exc)

    cache_root = Path.home() / ".cache" / "ms-playwright"
    if platform.system() == "Darwin":
        cache_root = Path.home() / "Library" / "Caches" / "ms-playwright"
    elif platform.system() == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            cache_root = Path(local_app) / "ms-playwright"

    if cache_root.is_dir():
        patterns = (
            "chromium-*/chrome-linux*/chrome",
            "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
            "chromium-*/chrome-win*/chrome.exe",
        )
        for pattern in patterns:
            matches = sorted(cache_root.glob(pattern), reverse=True)
            for match in matches:
                if match.is_file():
                    return str(match)
    return None


def _candidate_paths_for_engine(engine: str, system: str | None = None) -> tuple[list[str], list[str]]:
    """Return (file_candidates, which_names) for an engine on the given OS."""
    sys_name = system or platform.system()
    if engine == "brave":
        if sys_name == "Windows":
            bases = [
                os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                os.environ.get("LOCALAPPDATA", ""),
            ]
            paths = [os.path.join(b, "BraveSoftware", "Brave-Browser", "Application", "brave.exe") for b in bases if b]
            return paths, ["brave.exe", "brave"]
        if sys_name == "Darwin":
            return ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"], ["brave-browser", "brave"]
        return [
            "/usr/bin/brave-browser",
            "/usr/bin/brave",
            "/usr/bin/brave-browser-stable",
            "/opt/brave.com/brave/brave-browser",
            "/snap/bin/brave",
        ], ["brave-browser", "brave"]

    if engine == "chrome":
        if sys_name == "Windows":
            bases = [
                os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                os.environ.get("LOCALAPPDATA", ""),
            ]
            paths = [os.path.join(b, "Google", "Chrome", "Application", "chrome.exe") for b in bases if b]
            return paths, ["chrome.exe", "google-chrome"]
        if sys_name == "Darwin":
            return ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"], ["google-chrome"]
        return ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"], ["google-chrome", "google-chrome-stable"]

    # chromium system fallback paths
    if sys_name == "Windows":
        bases = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        paths = [os.path.join(b, "Chromium", "Application", "chrome.exe") for b in bases if b]
        return paths, ["chromium", "chromium-browser"]
    if sys_name == "Darwin":
        return ["/Applications/Chromium.app/Contents/MacOS/Chromium"], ["chromium"]
    return ["/usr/bin/chromium", "/usr/bin/chromium-browser"], ["chromium", "chromium-browser"]


def _find_system_chrome() -> str | None:
    """Find system-installed Chrome or Chromium (kept compatible for callers and tests)."""
    candidates: list[str] = []
    sys_name = platform.system()
    if sys_name == "Windows":
        for base in [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.path.expandvars(r"%LOCALAPPDATA%"),
        ]:
            candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    elif sys_name == "Darwin":
        candidates.append("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    else:
        candidates.extend(["/usr/bin/google-chrome", "/usr/bin/chromium-browser", "/usr/bin/chromium"])

    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def find_browser_executable(
    engine: str = "chromium",
    explicit_path: str | None = None,
    playwright: Any = None,
) -> tuple[str | None, str]:
    """Resolve browser executable path and discovery source without stealth heuristics."""
    if explicit_path:
        expanded = str(Path(explicit_path).expanduser())
        if os.path.isfile(expanded):
            return expanded, "configured_executable"
        return None, "missing_configured_executable"

    if engine == "chromium":
        pw_bin = _find_playwright_chromium(playwright)
        if pw_bin:
            return pw_bin, "playwright_managed"
        sys_bin = _find_system_chrome()
        if sys_bin:
            return sys_bin, "system_chromium_fallback"
        paths, names = _candidate_paths_for_engine("chromium")
        for candidate in paths:
            if os.path.isfile(candidate):
                return candidate, "system_chromium"
        for name in names:
            found = shutil.which(name)
            if found:
                return found, "path_chromium"
        return None, "not_found"

    if engine == "chrome":
        sys_paths, names = _candidate_paths_for_engine("chrome")
        for candidate in sys_paths:
            if os.path.isfile(candidate):
                return candidate, "system_chrome"
        for name in names:
            found = shutil.which(name)
            if found:
                return found, "path_chrome"
        return None, "not_found"

    if engine == "brave":
        sys_paths, names = _candidate_paths_for_engine("brave")
        for candidate in sys_paths:
            if os.path.isfile(candidate):
                return candidate, "system_brave"
        for name in names:
            found = shutil.which(name)
            if found:
                return found, "path_brave"
        return None, "not_found"

    return None, "unsupported_engine"


def validate_isolated_profile_dir(raw_path: str | Path | None) -> Path:
    """Resolve browser profile directory and forbid attaching to everyday browser profiles."""
    if raw_path:
        resolved = Path(str(raw_path)).expanduser().resolve(strict=False)
    else:
        resolved = (get_data_dir() / "browser_profile").resolve(strict=False)

    normalized = resolved.as_posix().lower()
    for marker in _EVERYDAY_PROFILE_MARKERS:
        if marker in normalized:
            raise ValueError(
                f"Refusing to attach to everyday user browser profile ({resolved}). "
                "Use an ApplyForge-owned profile directory inside ~/.autoapply/ or APPLYFORGE_BROWSER_PROFILE."
            )
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def resolve_effective_browser_settings(config: AppConfig | None = None) -> dict[str, Any]:
    """Merge AppConfig.browser, legacy bot.apply_mode, and APPLYFORGE_BROWSER* env vars."""
    env = resolve_browser_env()

    browser_cfg = getattr(config, "browser", None) if config is not None else None
    has_typed_browser = isinstance(browser_cfg, BrowserConfig)

    engine: str = (
        env.get("engine")
        or (browser_cfg.engine if has_typed_browser and browser_cfg is not None else "chromium")
    ).strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported browser engine '{engine}'. Choose one of: {', '.join(SUPPORTED_ENGINES)}")

    explicit_exe = (
        env.get("executable_path")
        or (browser_cfg.executable_path if has_typed_browser and browser_cfg is not None else "")
    ).strip()

    raw_profile = (
        env.get("profile_dir")
        or (browser_cfg.profile_dir if has_typed_browser and browser_cfg is not None else "")
    ).strip()

    headless_override: bool | None = None
    if env.get("headless"):
        headless_override = env["headless"].lower() in {"1", "true", "yes", "on"}
    elif has_typed_browser and browser_cfg is not None and browser_cfg.headless is not None:
        headless_override = browser_cfg.headless

    if headless_override is not None:
        headless = headless_override
    elif config is not None and hasattr(config, "bot"):
        headless = getattr(config.bot, "apply_mode", "watch") != "watch"
    else:
        headless = False

    launch_timeout_ms = (
        browser_cfg.launch_timeout_ms if has_typed_browser and browser_cfg is not None else 30000
    )
    navigation_timeout_ms = (
        browser_cfg.navigation_timeout_ms if has_typed_browser and browser_cfg is not None else 30000
    )

    return {
        "engine": engine,
        "executable_path": explicit_exe,
        "raw_profile": raw_profile,
        "headless": headless,
        "launch_timeout_ms": launch_timeout_ms,
        "navigation_timeout_ms": navigation_timeout_ms,
    }


def detect_available_browsers(config: AppConfig | None = None) -> dict[str, BrowserDiagnostics]:
    """Inspect availability for chromium, brave, and chrome without launching any browser."""
    effective = resolve_effective_browser_settings(config)
    profile_path = validate_isolated_profile_dir(effective["raw_profile"] or None)
    results: dict[str, BrowserDiagnostics] = {}

    for eng in SUPPORTED_ENGINES:
        explicit = effective["executable_path"] if eng == effective["engine"] else ""
        exe, source = find_browser_executable(eng, explicit_path=explicit or None)
        notes: list[str] = []
        error: str | None = None
        if eng == "brave":
            notes.append("Brave Shields may alter third-party tracker/CSRF scripts; manual review stays enabled.")
        if exe is None:
            error = _missing_binary_message(eng, explicit or None)
        results[eng] = BrowserDiagnostics(
            engine=eng,
            available=exe is not None,
            executable_path=exe,
            source=source,
            profile_dir=str(profile_path),
            headless=bool(effective["headless"]),
            launch_timeout_ms=int(effective["launch_timeout_ms"]),
            navigation_timeout_ms=int(effective["navigation_timeout_ms"]),
            notes=notes,
            error=error,
        )
    return results


def diagnose_browser_environment(config: AppConfig | None = None) -> BrowserDiagnostics:
    """Return diagnostics for the currently selected browser engine."""
    effective = resolve_effective_browser_settings(config)
    return detect_available_browsers(config)[effective["engine"]]


def _missing_binary_message(engine: str, explicit_path: str | None = None) -> str:
    if explicit_path:
        return (
            f"Configured {engine} executable not found at '{explicit_path}'. "
            "Check APPLYFORGE_BROWSER_EXECUTABLE or switch APPLYFORGE_BROWSER=chromium."
        )
    if engine == "chromium":
        return (
            "Playwright Chromium not installed. "
            "Run: python -m playwright install chromium"
        )
    if engine == "brave":
        return (
            "Brave browser executable not found on this system. "
            "Install Brave or set APPLYFORGE_BROWSER_EXECUTABLE, or use APPLYFORGE_BROWSER=chromium."
        )
    return (
        "Google Chrome executable not found on this system. "
        "Install Chrome or set APPLYFORGE_BROWSER_EXECUTABLE, or use APPLYFORGE_BROWSER=chromium."
    )


class BrowserManager:
    """Manages a Playwright persistent browser context using ApplyForge-owned profiles.

    Preserves isolated session state under ``~/.autoapply/browser_profile/`` (or
    ``APPLYFORGE_BROWSER_PROFILE``). Never uses stealth flags or spoofing.
    """

    def __init__(self, config: AppConfig) -> None:
        resolved = resolve_effective_browser_settings(config)
        self.engine: str = resolved["engine"]
        self.executable_path: str = resolved["executable_path"]
        self.headless: bool = resolved["headless"]
        self.launch_timeout_ms: int = resolved["launch_timeout_ms"]
        self.navigation_timeout_ms: int = resolved["navigation_timeout_ms"]

        if resolved["raw_profile"]:
            self.profile_dir = validate_isolated_profile_dir(resolved["raw_profile"])
        elif os.environ.get("APPLYFORGE_DATA_DIR", "").strip():
            self.profile_dir = validate_isolated_profile_dir(get_data_dir() / "browser_profile")
        else:
            self.profile_dir = Path.home() / ".autoapply" / "browser_profile"
            self.profile_dir.mkdir(parents=True, exist_ok=True)

        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None

    def get_diagnostics(self) -> BrowserDiagnostics:
        """Return current diagnostics without exposing cookies or session data."""
        engine = getattr(self, "engine", "chromium")
        explicit = getattr(self, "executable_path", "") or None
        exe, source = find_browser_executable(engine, explicit_path=explicit, playwright=self._playwright)
        notes: list[str] = []
        if engine == "brave":
            notes.append("Brave Shields may affect embedded ATS scripts; human handoff remains active.")
        return BrowserDiagnostics(
            engine=engine,
            available=exe is not None,
            executable_path=exe,
            source=source,
            profile_dir=str(getattr(self, "profile_dir", "")),
            headless=bool(getattr(self, "headless", False)),
            launch_timeout_ms=int(getattr(self, "launch_timeout_ms", 30000)),
            navigation_timeout_ms=int(getattr(self, "navigation_timeout_ms", 30000)),
            notes=notes,
            error=None if exe else _missing_binary_message(engine, explicit),
        )

    def get_page(self) -> Any:
        """Get or create a Playwright Page in an isolated persistent context."""
        if self._page and not self._page.is_closed():
            return self._page

        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is required but not installed. "
                "Run: pip install playwright && python -m playwright install chromium"
            ) from exc

        if self._playwright is None:
            self._playwright = sync_playwright().start()

        engine = getattr(self, "engine", "chromium")
        explicit_exe = getattr(self, "executable_path", "") or None
        launch_timeout = int(getattr(self, "launch_timeout_ms", 30000))
        nav_timeout = int(getattr(self, "navigation_timeout_ms", 30000))

        resolved_exe: str | None = None
        if explicit_exe:
            resolved_exe, _ = find_browser_executable(engine, explicit_path=explicit_exe, playwright=self._playwright)
            if not resolved_exe:
                raise RuntimeError(_missing_binary_message(engine, explicit_exe))
        elif engine in ("brave", "chrome"):
            resolved_exe, _ = find_browser_executable(engine, playwright=self._playwright)
            if not resolved_exe:
                raise RuntimeError(_missing_binary_message(engine))
        else:
            pw_bin = _find_playwright_chromium(self._playwright)
            if pw_bin:
                resolved_exe = pw_bin
            else:
                resolved_exe = _find_system_chrome()

        try:
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(self.profile_dir),
                "headless": self.headless,
                "viewport": {"width": 1280, "height": 800},
                "args": list(_SAFE_LAUNCH_ARGS),
                "timeout": launch_timeout,
            }
            if resolved_exe:
                launch_kwargs["executable_path"] = resolved_exe
                logger.info("Using %s binary: %s", engine, resolved_exe)

            self._context = self._playwright.chromium.launch_persistent_context(**launch_kwargs)
        except Exception as e:
            error_msg = str(e)
            if "executable doesn't exist" in error_msg.lower():
                raise RuntimeError(_missing_binary_message(engine, explicit_exe)) from e
            raise

        self._page = self._context.new_page()
        if hasattr(self._page, "set_default_navigation_timeout"):
            self._page.set_default_navigation_timeout(nav_timeout)
        logger.info("Browser started (engine=%s, headless=%s)", engine, self.headless)
        return self._page

    def close(self) -> None:
        """Close browser context and stop Playwright cleanly without deleting profile data."""
        if self._context:
            try:
                self._context.close()
            except Exception as e:
                logger.debug("Failed to close browser context: %s", e)
            self._context = None
            self._page = None

        if self._playwright:
            try:
                self._playwright.stop()
            except Exception as e:
                logger.debug("Failed to stop Playwright: %s", e)
            self._playwright = None

        logger.info("Browser closed")


def _form_target_url(url: str) -> str:
    """Resolve direct ATS posting URLs to their application form sub-path when applicable."""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")
    if "lever.co" in host and path.count("/") >= 2 and not path.endswith("/apply"):
        return parsed._replace(path=f"{path}/apply").geturl()
    if "ashbyhq.com" in host and path.count("/") >= 2 and not path.endswith("/application"):
        return parsed._replace(path=f"{path}/application").geturl()
    return url


def inspect_url_form_fields(
    url: str,
    config: AppConfig | None = None,
    *,
    site_terms_verified: bool = False,
) -> dict[str, Any]:
    """Safely open a permitted URL in an isolated browser and extract visible form controls.

    Never bypasses CAPTCHA/WAF/403/MFA gates and never submits forms.
    """
    from core.package_builder import get_default_config
    from core.policy import PortalAction, evaluate_portal_policy

    decision = evaluate_portal_policy(url, site_terms_verified=site_terms_verified)
    if decision.action in (
        PortalAction.PREPARE_ONLY,
        PortalAction.NO_AUTOMATED_APPLY,
        PortalAction.MANUAL_HANDOFF,
        PortalAction.STOP,
    ):
        return {
            "blocked": True,
            "reason": decision.reason,
            "portal": decision.portal,
            "action": decision.action.value,
            "fields": [],
        }

    target_url = _form_target_url(url)
    cfg = config or get_default_config()
    manager = BrowserManager(cfg)
    try:
        page = manager.get_page()
        resp = page.goto(target_url, wait_until="domcontentloaded")
        status_code = resp.status if resp is not None and hasattr(resp, "status") else 200
        if status_code in (401, 403, 429):
            return {
                "blocked": True,
                "reason": f"Portal returned HTTP {status_code}; manual browser handoff required.",
                "portal": decision.portal,
                "action": PortalAction.STOP.value,
                "fields": [],
            }

        try:
            page.wait_for_selector("input, textarea, select", timeout=5000)
        except Exception as exc:
            logger.debug("Form selector wait timed out safely: %s", exc)

        body_text = ""
        try:
            body_text = (page.inner_text("body") or "").lower()
        except Exception as exc:
            logger.debug("Body text read skipped safely: %s", exc)
            body_text = ""
        challenge_markers = (
            "cf-browser-verification",
            "just a moment...",
            "verify you are human",
            "g-recaptcha",
            "hcaptcha",
            "turnstile",
        )
        if any(m in body_text for m in challenge_markers):
            return {
                "blocked": True,
                "reason": "Anti-bot or CAPTCHA verification detected; pausing for human handoff.",
                "portal": decision.portal,
                "action": PortalAction.HUMAN_HANDOFF.value,
                "fields": [],
            }

        extracted = page.evaluate(
            """() => {
                const els = Array.from(document.querySelectorAll('input, select, textarea'));
                const out = [];
                const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
                for (const el of els) {
                    const tag = el.tagName.toLowerCase();
                    const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag)).toLowerCase();
                    if (['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) continue;
                    let label = '';
                    if (el.labels && el.labels.length > 0) {
                        label = clean(el.labels[0].innerText);
                    }
                    if (!label && el.getAttribute('aria-labelledby')) {
                        const ref = document.getElementById(el.getAttribute('aria-labelledby'));
                        if (ref) label = clean(ref.innerText);
                    }
                    if (!label) {
                        const parentLabel = el.closest('label, [role="group"], .application-question, .field');
                        if (parentLabel) {
                            const lbl = parentLabel.querySelector('.application-label, label, legend');
                            if (lbl) label = clean(lbl.innerText);
                        }
                    }
                    if (!label) {
                        label = clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || el.getAttribute('id'));
                    }
                    const options = tag === 'select'
                        ? Array.from(el.options || []).map(o => clean(o.textContent || o.value)).filter(Boolean)
                        : [];
                    const maxLenAttr = el.getAttribute('maxlength');
                    const maxLength = maxLenAttr && /^\\d+$/.test(maxLenAttr) ? parseInt(maxLenAttr, 10) : null;
                    const name = clean(el.getAttribute('name') || el.getAttribute('id') || label);
                    if (!name && !label) continue;
                    out.push({
                        name: name,
                        label: label,
                        type: type,
                        required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
                        options: options,
                        max_length: maxLength
                    });
                }
                return out;
            }"""
        )
        return {
            "blocked": False,
            "reason": "Form controls extracted without clicking submit.",
            "portal": decision.portal,
            "action": decision.action.value,
            "page_title": page.title() if hasattr(page, "title") else "",
            "fields": extracted if isinstance(extracted, list) else [],
        }
    except Exception as exc:
        return {
            "blocked": True,
            "reason": f"Browser form inspection paused safely: {exc}",
            "portal": decision.portal,
            "action": PortalAction.MANUAL_HANDOFF.value,
            "fields": [],
        }
    finally:
        manager.close()
