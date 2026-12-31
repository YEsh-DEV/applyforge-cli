"""Tests for restrictive local storage permissions (0o700 dirs / 0o600 sensitive files)."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from config.settings import (
    AppConfig,
    BotConfig,
    LLMConfig,
    SearchCriteria,
    UserProfile,
    _save_config_raw,
    restrict_local_permissions,
)
from core.state_machine import ApplicationState, transition_application
from core.workflow import (
    _load_optional_answer_memory,
    _load_optional_fact_bank,
    _load_optional_profile,
    prepare_application_package,
)
from db.database import Database

POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason="POSIX permissions only apply on POSIX OSes")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode) & 0o777


def _sample_config() -> AppConfig:
    return AppConfig(
        profile=UserProfile(
            first_name="Example",
            last_name="Candidate",
            email="example@example.com",
            phone="5550100",
            city="Bengaluru",
            state="KA",
            bio="Backend engineer.",
        ),
        search_criteria=SearchCriteria(job_titles=["Backend Engineer"], locations=["Remote"]),
        bot=BotConfig(),
        llm=LLMConfig(),
    )


class TestRestrictLocalPermissionsHelper:
    @POSIX_ONLY
    def test_sets_0700_on_dir_and_0600_on_file(self, tmp_path: Path) -> None:
        secret_dir = tmp_path / "private_dir"
        secret_dir.mkdir()
        secret_dir.chmod(0o755)

        secret_file = secret_dir / "secrets.json"
        secret_file.write_text("{}", encoding="utf-8")
        secret_file.chmod(0o644)

        restrict_local_permissions(secret_dir, is_dir=True)
        restrict_local_permissions(secret_file, is_dir=False)

        assert _mode(secret_dir) == 0o700
        assert _mode(secret_file) == 0o600

    def test_noop_on_missing_mock_non_posix_and_oserror(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        missing = tmp_path / "does_not_exist"
        restrict_local_permissions(missing, is_dir=False)
        restrict_local_permissions(MagicMock())

        existing = tmp_path / "file.txt"
        existing.write_text("ok", encoding="utf-8")
        with patch.object(Path, "chmod", side_effect=OSError("unsupported filesystem")):
            restrict_local_permissions(existing, is_dir=False)

        if os.name == "posix":
            existing.chmod(0o644)
            monkeypatch.setattr("config.settings.os.name", "nt")
            restrict_local_permissions(existing, is_dir=False)
            assert _mode(existing) == 0o644


class TestStoragePermissionsIntegration:
    @POSIX_ONLY
    def test_save_config_raw_restricts_data_dir_and_config_json(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data_dir = tmp_path / "autoapply_data"
        data_dir.mkdir(mode=0o755)
        monkeypatch.setattr("config.settings.get_data_dir", lambda: data_dir)

        _save_config_raw(_sample_config(), strip_api_key=True)

        cfg_path = data_dir / "config.json"
        assert cfg_path.is_file()
        assert _mode(data_dir) == 0o700
        assert _mode(cfg_path) == 0o600

    @POSIX_ONLY
    def test_database_restricts_parent_dir_and_sqlite_file(self, tmp_path: Path) -> None:
        db_dir = tmp_path / "db_home"
        db_dir.mkdir(mode=0o755)
        db_path = db_dir / "autoapply.db"

        db = Database(db_path)
        assert db_path.is_file()
        assert _mode(db_dir) == 0o700
        assert _mode(db_path) == 0o600

        # Subsequent operations keep restrictive mode
        db.save_application(
            external_id="job-perm-1",
            platform="greenhouse",
            job_title="Backend Engineer",
            company="Acme",
            location="Remote",
            salary=None,
            apply_url="https://boards.greenhouse.io/acme/jobs/1",
            match_score=88,
            resume_path=None,
            cover_letter_path=None,
            cover_letter_text=None,
            status="discovered",
            error_message=None,
        )
        assert _mode(db_path) == 0o600

    @POSIX_ONLY
    def test_prepare_application_package_and_user_yamls_restricted_while_examples_untouched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data_dir = tmp_path / "app_data"
        data_dir.mkdir(mode=0o755)
        monkeypatch.setattr("config.settings.get_data_dir", lambda: data_dir)
        monkeypatch.setattr("core.package_builder.get_data_dir", lambda: data_dir)

        # Copy example templates into a temp profile alongside real user YAMLs with permissive 0644 modes
        prof_dir = data_dir / "profile"
        facts_dir = prof_dir / "facts"
        facts_dir.mkdir(parents=True, exist_ok=True, mode=0o755)

        repo_root = Path(__file__).resolve().parent.parent
        example_profile = prof_dir / "profile.example.yaml"
        shutil.copy2(repo_root / "profile" / "profile.example.yaml", example_profile)
        example_profile.chmod(0o644)

        example_facts = facts_dir / "projects.example.yaml"
        shutil.copy2(repo_root / "profile" / "facts" / "projects.example.yaml", example_facts)
        example_facts.chmod(0o644)

        user_profile = prof_dir / "profile.yaml"
        user_profile.write_text(
            'personal:\n  full_name: "Example Candidate"\n  email: "example@example.com"\n  phone: "5550100"\npreferences:\n  locations: ["Remote"]\n  work_types: ["full_time"]\n',
            encoding="utf-8",
        )
        user_profile.chmod(0o644)

        user_facts = facts_dir / "skills.yaml"
        user_facts.write_text(
            'facts:\n  - id: "SKILL_001"\n    category: "skill"\n    title: "Backend Stack"\n    technologies: ["Python", "SQL"]\n    claims:\n      - id: "CLAIM_001"\n        text: "Built Python and SQL backend services"\n        evidence:\n          - type: "repo"\n            reference: "ex/backend"\n        verified: true\n',
            encoding="utf-8",
        )
        user_facts.chmod(0o644)

        user_answer_mem = prof_dir / "answer-memory.yaml"
        user_answer_mem.write_text("answers: []\n", encoding="utf-8")
        user_answer_mem.chmod(0o644)

        # Touch user-layer YAML loaders
        assert _load_optional_profile(user_profile) is not None
        assert _load_optional_profile(example_profile) is not None
        assert _load_optional_fact_bank(facts_dir) is not None
        assert _load_optional_answer_memory(user_answer_mem) is not None

        assert _mode(user_profile) == 0o600
        assert _mode(user_facts) == 0o600
        assert _mode(user_answer_mem) == 0o600
        assert _mode(facts_dir) == 0o700
        # Example templates MUST NEVER have permissions altered
        assert _mode(example_profile) == 0o644
        assert _mode(example_facts) == 0o644

        db = Database(data_dir / "autoapply.db")
        app_id = db.save_application(
            external_id="pkg-sec-1",
            platform="greenhouse",
            job_title="Backend Engineer",
            company="Example Corp",
            location="Remote",
            salary=None,
            apply_url="https://boards.greenhouse.io/example/jobs/1",
            match_score=90,
            resume_path=None,
            cover_letter_path=None,
            cover_letter_text=None,
            status="discovered",
            error_message=None,
        )
        transition_application(db, app_id, ApplicationState.ANALYZED, actor="test")
        transition_application(db, app_id, ApplicationState.FIT_APPROVED, actor="test")

        resume_md = (
            "# Example Candidate\n\n## Experience\n"
            "### Example | Remote\n**Backend Engineer** | 2024 - 2025\n"
            "- Built Python and SQL backend services\n\n## Skills\nPython, SQL\n"
        )
        with patch("core.latex_compiler.find_latex_compiler", return_value=None):
            out = prepare_application_package(
                db,
                app_id,
                resume_markdown=resume_md,
                cover_letter_text="Excited to build Python and SQL systems.",
                facts_dir=facts_dir,
                data_dir=data_dir,
            )

        assert _mode(data_dir) == 0o700
        assert _mode(prof_dir) == 0o700
        assert _mode(prof_dir / "experiences") == 0o700
        assert _mode(prof_dir / "resumes") == 0o700
        assert _mode(prof_dir / "cover_letters") == 0o700

        for path_key in (
            "resume_md_path",
            "resume_tex_path",
            "resume_pdf_path",
            "cover_letter_txt_path",
            "cover_letter_tex_path",
            "cover_letter_pdf_path",
        ):
            file_path = Path(out["paths"][path_key])
            assert file_path.is_file(), f"Missing generated file: {file_path}"
            assert _mode(file_path) == 0o600

        bundle_path = Path(out["paths"]["resume_pdf_path"]).with_suffix(".bundle.json")
        assert bundle_path.is_file()
        assert _mode(bundle_path) == 0o600
        # Double-check example templates stayed 0644
        assert _mode(example_profile) == 0o644
        assert _mode(example_facts) == 0o644
