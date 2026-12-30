"""Focused hardening tests for NVIDIA provider availability and MCP tracking integrity."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

import mcp_server
from config.settings import LLMConfig, load_local_dotenv, resolve_env_model
from core.ai_engine import (
    DEFAULT_MODELS,
    NVIDIA_FALLBACK_MODELS,
    _call_llm,
    invoke_llm_with_meta,
)
from core.state_machine import ApplicationState, transition_application
from db.database import Database


class TestNvidiaProviderAvailabilityAndFallback:
    def test_default_model_and_nvidia_model_env_override(self, monkeypatch):
        assert DEFAULT_MODELS["nvidia"] == "qwen/qwen4-35b-a3b"
        assert DEFAULT_MODELS["nvidia"] in NVIDIA_FALLBACK_MODELS
        assert "meta/llama-3.3-70b-instruct" != DEFAULT_MODELS["nvidia"]

        monkeypatch.delenv("NVIDIA_MODEL", raising=False)
        assert resolve_env_model("nvidia") == ""
        cfg = LLMConfig(provider="nvidia", api_key="nvapi-dummy-key-1234567890")
        assert cfg.get_model_for("nvidia") == ""

        monkeypatch.setenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
        assert resolve_env_model("nvidia") == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert cfg.get_model_for("nvidia") == "nvidia/nemotron-3.5-lightning-30b-a3b"

        # Explicit primary model in LLMConfig still takes precedence over NVIDIA_MODEL
        explicit = LLMConfig(
            provider="nvidia",
            api_key="nvapi-dummy-key-1234567890",
            model="custom/org-model",
        )
        assert explicit.get_model_for("nvidia") == "custom/org-model"

    @patch("core.ai_engine.time.sleep")
    def test_410_and_401_fail_fast_without_retry_backoff(self, mock_sleep):
        with patch("core.ai_engine.requests.post") as mock_post:
            mock_post.return_value = SimpleNamespace(
                status_code=410,
                text='{"detail": "end of life"}',
                json=lambda: {"error": {"message": "Model retired"}},
            )
            with pytest.raises(RuntimeError, match="410"):
                _call_llm("nvidia", "nvapi-secret-key-9999999999", "old/model", "Hi")
            assert mock_post.call_count == 1
            mock_sleep.assert_not_called()

        with patch("core.ai_engine.requests.post") as mock_post:
            mock_post.return_value = SimpleNamespace(
                status_code=401,
                text="Unauthorized",
                json=lambda: {"error": {"message": "Invalid nvapi-secret-key-9999999999"}},
            )
            with pytest.raises(RuntimeError) as exc_info:
                _call_llm("nvidia", "nvapi-secret-key-9999999999", "qwen/qwen4-35b-a3b", "Hi")
            assert mock_post.call_count == 1
            assert "nvapi-secret-key" not in str(exc_info.value)

    @patch("core.ai_engine.time.sleep")
    def test_nvidia_410_falls_back_to_next_nvidia_model_then_succeeds(self, _sleep):
        calls: list[str] = []

        def fake_post(url, headers=None, json=None, timeout=120):
            calls.append(json["model"])
            if len(calls) == 1:
                return SimpleNamespace(
                    status_code=410,
                    text="Gone",
                    json=lambda: {"error": {"message": "Deprecated model"}},
                )
            return SimpleNamespace(
                status_code=200,
                text="",
                json=lambda: {"choices": [{"message": {"content": "COMPLETION_OK"}}]},
            )

        cfg = LLMConfig(
            provider="nvidia",
            api_key="nvapi-dummy-key-1234567890",
            model="meta/llama-3.3-70b-instruct",
        )
        with patch("core.ai_engine.requests.post", side_effect=fake_post):
            text, used_prov, used_model = invoke_llm_with_meta("Say COMPLETION_OK", cfg)

        assert text == "COMPLETION_OK"
        assert used_prov == "nvidia"
        assert used_model == NVIDIA_FALLBACK_MODELS[0]
        assert calls[0] == "meta/llama-3.3-70b-instruct"

    @patch("core.ai_engine.time.sleep")
    def test_429_and_transient_fall_back_to_secondary_provider_with_redaction(self, _sleep, caplog):
        def fake_post(url, headers=None, params=None, json=None, timeout=120):
            if "nvidia.com" in url:
                return SimpleNamespace(
                    status_code=429,
                    text="Rate limit",
                    json=lambda: {
                        "error": {"message": "Rate limited for key nvapi-leakedsecret1234567890"}
                    },
                )
            return SimpleNamespace(
                status_code=200,
                text="",
                json=lambda: {
                    "candidates": [{"content": {"parts": [{"text": "FALLBACK_GEMINI_OK"}]}}]
                },
            )

        cfg = LLMConfig(
            provider="nvidia",
            api_key="nvapi-leakedsecret1234567890",
            fallback_providers=["google"],
            provider_keys={"google": "AIzaDummyFallbackKey1234567890123"},
        )
        with caplog.at_level(logging.WARNING), patch(
            "core.ai_engine.requests.post", side_effect=fake_post
        ):
            text, used_prov, _ = invoke_llm_with_meta("Test", cfg)

        assert text == "FALLBACK_GEMINI_OK"
        assert used_prov == "google"
        assert "nvapi-leakedsecret" not in caplog.text

    @patch("core.ai_engine.time.sleep")
    def test_transient_timeout_falls_back_to_secondary_provider(self, _sleep):
        def fake_post(url, headers=None, params=None, json=None, timeout=120):
            if "nvidia.com" in url:
                raise requests.Timeout("timed out")
            return SimpleNamespace(
                status_code=200,
                text="",
                json=lambda: {
                    "candidates": [{"content": {"parts": [{"text": "RECOVERED_OK"}]}}]
                },
            )

        cfg = LLMConfig(
            provider="nvidia",
            api_key="nvapi-dummy-key-1234567890",
            fallback_providers=["google"],
            provider_keys={"google": "AIzaDummyFallbackKey1234567890123"},
        )
        with patch("core.ai_engine.requests.post", side_effect=fake_post):
            text, prov, _ = invoke_llm_with_meta("Hi", cfg)
        assert text == "RECOVERED_OK"
        assert prov == "google"


class TestMCPTrackingIntegrity:
    @pytest.mark.parametrize(
        "spoofed_status",
        [
            "CONFIRMED",
            "confirmed",
            "SUBMISSION_ATTEMPTED",
            "HUMAN_SUBMISSION_APPROVAL",
            "DOCUMENTS_VERIFIED",
            "APPLICATION_READY",
            "NEW",
        ],
    )
    def test_job_track_application_blocks_workflow_state_spoofing(
        self, tmp_path, monkeypatch, spoofed_status
    ):
        monkeypatch.setattr("mcp_server.get_data_dir", lambda: tmp_path)
        db = Database(tmp_path / "autoapply.db")
        app_id = db.save_application(
            external_id="mcp-1",
            platform="linkedin",
            job_title="ML Intern",
            company="Acme",
            location="Remote",
            salary=None,
            apply_url="https://www.linkedin.com/jobs/view/123/",
            match_score=88,
            resume_path=None,
            cover_letter_path=None,
            cover_letter_text="",
            status="discovered",
            error_message=None,
        )

        with pytest.raises(ValueError, match="workflow lifecycle state"):
            mcp_server.job_track_application(
                external_id="mcp-1",
                platform="linkedin",
                job_title="ML Intern",
                company="Acme",
                apply_url="https://www.linkedin.com/jobs/view/123/",
                status=spoofed_status,
                application_id=app_id,
            )

        assert db.get_application(app_id).status == "discovered"
        assert db.get_workflow_state(app_id) == ApplicationState.NEW.value

    def test_job_track_application_preserves_manual_history_without_changing_workflow_state(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr("mcp_server.get_data_dir", lambda: tmp_path)
        db = Database(tmp_path / "autoapply.db")
        created = json.loads(
            mcp_server.job_track_application(
                external_id="li-999",
                platform="linkedin",
                job_title="Backend Intern",
                company="Beta",
                apply_url="https://www.linkedin.com/jobs/view/999/",
                status="applied",
                notes="Candidate applied manually via browser",
            )
        )
        app_id = created["created_id"]
        assert created["status"] == "applied"
        assert db.get_workflow_state(app_id) == ApplicationState.NEW.value

        updated = json.loads(
            mcp_server.job_track_application(
                external_id="li-999",
                platform="linkedin",
                job_title="Backend Intern",
                company="Beta",
                apply_url="https://www.linkedin.com/jobs/view/999/",
                status="interview",
                notes="Recruiter screen scheduled",
                application_id=app_id,
            )
        )
        assert updated["status"] == "interview"
        assert db.get_workflow_state(app_id) == ApplicationState.NEW.value

        # Legal state machine remains unaffected
        transition_application(db, app_id, ApplicationState.ANALYZED, actor="test")
        assert db.get_workflow_state(app_id) == ApplicationState.ANALYZED.value


def test_load_local_dotenv_preserves_existing_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nNVIDIA_MODEL='qwen/custom'\nexport NVIDIA_API_KEY=\"nvapi-from-file\"\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("NVIDIA_MODEL", "existing/model")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    loaded = load_local_dotenv(env_file)
    assert loaded == ["NVIDIA_API_KEY"]
    assert resolve_env_model("nvidia") == "existing/model"
    assert load_local_dotenv(tmp_path / "missing.env") == []
