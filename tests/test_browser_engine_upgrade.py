"""Tests for Workstream 2: ApplyForge Browser Engine Abstraction and Security Invariants."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import bot.browser as browser_mod
from bot.browser import (
    BrowserDiagnostics,
    BrowserManager,
    detect_available_browsers,
    diagnose_browser_environment,
    find_browser_executable,
    validate_isolated_profile_dir,
)
from config.settings import BrowserConfig
from core.policy import PortalAction, evaluate_portal_policy


class TestStealthAbsence:
    def test_no_stealth_flags_in_browser_module(self) -> None:
        source = Path(browser_mod.__file__).read_text(encoding="utf-8")
        assert "AutomationControlled" not in source
        assert "ignore_default_args" not in source
        assert "--disable-blink-features" not in source


class TestBrowserDiscoveryAndConfig:
    def test_env_overrides_take_precedence(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        fake_brave = tmp_path / "brave-bin"
        fake_brave.write_text("#!/bin/sh\n", encoding="utf-8")
        isolated_profile = tmp_path / "af-profile"

        monkeypatch.setenv("APPLYFORGE_BROWSER", "brave")
        monkeypatch.setenv("APPLYFORGE_BROWSER_EXECUTABLE", str(fake_brave))
        monkeypatch.setenv("APPLYFORGE_BROWSER_HEADLESS", "true")
        monkeypatch.setenv("APPLYFORGE_BROWSER_PROFILE", str(isolated_profile))

        cfg = SimpleNamespace(
            bot=SimpleNamespace(apply_mode="watch"),
            browser=BrowserConfig(engine="chromium", headless=False),
        )
        bm = BrowserManager(cfg)  # type: ignore[arg-type]
        assert bm.engine == "brave"
        assert bm.executable_path == str(fake_brave)
        assert bm.headless is True
        assert bm.profile_dir == isolated_profile.resolve()

    @pytest.mark.parametrize(
        ("sys_name", "engine", "expected_fragment"),
        [
            ("Linux", "brave", "brave"),
            ("Darwin", "brave", "Brave Browser"),
            ("Windows", "brave", "brave.exe"),
            ("Darwin", "chrome", "Google Chrome"),
            ("Windows", "chrome", "chrome.exe"),
        ],
    )
    def test_cross_platform_discovery(
        self,
        sys_name: str,
        engine: str,
        expected_fragment: str,
    ) -> None:
        with (
            patch("bot.browser.platform.system", return_value=sys_name),
            patch("bot.browser.os.path.isfile", return_value=True),
            patch("bot.browser.shutil.which", return_value=None),
        ):
            exe, source = find_browser_executable(engine=engine)
        assert exe is not None
        assert expected_fragment in exe
        assert source.startswith("system_")

    def test_missing_configured_executable_raises_clear_diagnostic(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("APPLYFORGE_BROWSER", "brave")
        monkeypatch.setenv("APPLYFORGE_BROWSER_EXECUTABLE", str(tmp_path / "nonexistent-brave"))
        monkeypatch.setenv("APPLYFORGE_BROWSER_PROFILE", str(tmp_path / "af-prof"))

        cfg = SimpleNamespace(bot=SimpleNamespace(apply_mode="watch"), browser=BrowserConfig())
        bm = BrowserManager(cfg)  # type: ignore[arg-type]
        with patch("playwright.sync_api.sync_playwright", return_value=MagicMock()):
            with pytest.raises(RuntimeError, match="APPLYFORGE_BROWSER_EXECUTABLE"):
                bm.get_page()

    def test_detect_available_browsers_includes_shields_note(self) -> None:
        diags = detect_available_browsers()
        assert set(diags.keys()) == {"chromium", "brave", "chrome"}
        assert isinstance(diags["brave"], BrowserDiagnostics)
        assert any("Brave Shields" in note for note in diags["brave"].notes)
        selected = diagnose_browser_environment()
        assert selected.engine in {"chromium", "brave", "chrome"}


class TestProfileIsolationAndTimeouts:
    @pytest.mark.parametrize(
        "forbidden",
        [
            "~/.config/google-chrome/Default",
            "~/.config/BraveSoftware/Brave-Browser/Default",
            "C:/Users/alice/AppData/Local/Google/Chrome/User Data",
            "/Users/alice/Library/Application Support/BraveSoftware/Brave-Browser",
        ],
    )
    def test_rejects_everyday_browser_profiles(self, forbidden: str) -> None:
        with pytest.raises(ValueError, match="everyday user browser profile"):
            validate_isolated_profile_dir(forbidden)

    def test_timeouts_and_safe_launch_args_applied(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("APPLYFORGE_BROWSER_PROFILE", str(tmp_path / "isolated"))
        monkeypatch.setenv("APPLYFORGE_BROWSER", "chromium")
        cfg = SimpleNamespace(
            bot=SimpleNamespace(apply_mode="full_auto"),
            browser=BrowserConfig(launch_timeout_ms=12345, navigation_timeout_ms=23456),
        )
        bm = BrowserManager(cfg)  # type: ignore[arg-type]

        mock_page = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.new_page.return_value = mock_page
        mock_pw = MagicMock()
        mock_pw.chromium.launch_persistent_context.return_value = mock_ctx
        mock_pw.chromium.executable_path = "/nonexistent/pw"

        with (
            patch("playwright.sync_api.sync_playwright") as mock_sync_pw,
            patch("bot.browser._find_playwright_chromium", return_value=None),
            patch("bot.browser._find_system_chrome", return_value="/usr/bin/chromium"),
        ):
            mock_sync_pw.return_value.start.return_value = mock_pw
            page = bm.get_page()

        assert page is mock_page
        kwargs = mock_pw.chromium.launch_persistent_context.call_args.kwargs
        assert kwargs["timeout"] == 12345
        assert "ignore_default_args" not in kwargs
        assert not any("AutomationControlled" in arg for arg in kwargs["args"])
        mock_page.set_default_navigation_timeout.assert_called_once_with(23456)

        bm.close()
        assert (tmp_path / "isolated").exists()


class TestPolicyInvariantWithBrowserConfig:
    def test_browser_engine_does_not_alter_portal_policy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("APPLYFORGE_BROWSER", "brave")
        linkedin = evaluate_portal_policy("https://www.linkedin.com/jobs/view/123", platform="linkedin")
        naukri = evaluate_portal_policy("https://www.naukri.com/job-listings-123", platform="naukri")
        indeed = evaluate_portal_policy("https://in.indeed.com/viewjob?jk=123", platform="indeed")
        unknown = evaluate_portal_policy("https://careers.unknown-startup.example/apply")

        assert linkedin.action == PortalAction.PREPARE_ONLY
        assert linkedin.can_submit_with_approval is False
        assert naukri.action == PortalAction.PREPARE_ONLY
        assert indeed.action == PortalAction.NO_AUTOMATED_APPLY
        assert unknown.action == PortalAction.MANUAL_HANDOFF


class TestLocalChromiumLiveExtraction:
    def test_live_local_form_extraction_and_profile_retention(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        diag = diagnose_browser_environment()
        if not diag.available:
            pytest.skip(f"No browser binary available locally: {diag.error}")

        html = (
            b"<!doctype html><html><body><form>"
            b"<input name='full_name' required>"
            b"<input name='email' type='email' required>"
            b"<select name='work_auth'><option>Yes</option></select>"
            b"</form></body></html>"
        )

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html)

            def log_message(self, *args: object) -> None:
                return None

        srv = HTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        profile_dir = tmp_path / "live_profile"
        monkeypatch.setenv("APPLYFORGE_BROWSER", "chromium")
        monkeypatch.setenv("APPLYFORGE_BROWSER_HEADLESS", "true")
        monkeypatch.setenv("APPLYFORGE_BROWSER_PROFILE", str(profile_dir))

        cfg = SimpleNamespace(bot=SimpleNamespace(apply_mode="full_auto"), browser=BrowserConfig())
        bm = BrowserManager(cfg)  # type: ignore[arg-type]
        try:
            page = bm.get_page()
            page.goto(f"http://127.0.0.1:{srv.server_port}/", wait_until="domcontentloaded")
            names = page.evaluate(
                "() => Array.from(document.querySelectorAll('input,select,textarea')).map(e => e.name)"
            )
            assert names == ["full_name", "email", "work_auth"]
        finally:
            bm.close()
            srv.shutdown()

        assert profile_dir.exists()
