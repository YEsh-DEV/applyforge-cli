"""Tests for ApplyForge canonical Agent Skill, Claude Code plugin, and installer."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from core.security_guard import contains_forbidden_secrets
from core.skill_installer import (
    TARGET_RELATIVE_DIRS,
    find_canonical_skill_dir,
    install_skill,
    main,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
CANONICAL_SKILL_DIR = REPO_ROOT / "skills" / "applyforge"
EXPECTED_REFERENCES: tuple[str, ...] = (
    "operating-principles.md",
    "job-analysis.md",
    "company-research.md",
    "resume-engineering.md",
    "fact-provenance.md",
    "ats-validation.md",
    "cover-letter-guidelines.md",
    "application-form-guidelines.md",
    "application-answer-taxonomy.md",
    "recruiter-communication.md",
    "portal-permissions.md",
    "security-boundaries.md",
    "approval-protocol.md",
    "interview-preparation.md",
    "troubleshooting.md",
)
EXPECTED_BUNDLE_FILES: tuple[str, ...] = (
    "SKILL.md",
    *(f"references/{name}" for name in EXPECTED_REFERENCES),
    "workflows/answer-application-questions.md",
    "workflows/recruiter-communication.md",
    "templates/application-answer-template.md",
    "templates/recruiter-emails.md",
    "templates/resume-profile-presets.md",
    "scripts/inspect_pdf.py",
)
EXPECTED_FILE_COUNT = len(EXPECTED_BUNDLE_FILES)


def _parse_frontmatter(markdown: str) -> tuple[dict, str]:
    assert markdown.startswith("---\n"), "SKILL.md must begin with YAML frontmatter"
    _, rest = markdown.split("---\n", 1)
    fm_raw, body = rest.split("\n---\n", 1)
    data = yaml.safe_load(fm_raw)
    assert isinstance(data, dict)
    return data, body


def test_canonical_skill_and_references_exist_with_progressive_disclosure() -> None:
    skill_md = CANONICAL_SKILL_DIR / "SKILL.md"
    assert skill_md.is_file()

    content = skill_md.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert 60 <= len(lines) <= 140, f"SKILL.md should stay concise (got {len(lines)} lines)"

    frontmatter, body = _parse_frontmatter(content)
    assert frontmatter.get("name") == "applyforge"
    assert isinstance(frontmatter.get("description"), str)
    assert len(frontmatter["description"].strip()) >= 30

    assert "applyforge-mcp" in body
    assert "job_get_context" in body
    assert "CAPTCHA" in body
    assert "CONFIRMED" in body
    assert "FactBank" in body

    refs_dir = CANONICAL_SKILL_DIR / "references"
    assert refs_dir.is_dir()
    actual_refs = sorted(p.name for p in refs_dir.glob("*.md"))
    assert actual_refs == sorted(EXPECTED_REFERENCES)

    for ref_name in EXPECTED_REFERENCES:
        assert f"references/{ref_name}" in body, f"SKILL.md must link references/{ref_name}"
        ref_text = (refs_dir / ref_name).read_text(encoding="utf-8")
        assert len(ref_text.strip()) > 100
        assert not contains_forbidden_secrets({"text": ref_text}), f"Secret detected in {ref_name}"
        assert "/home/" not in ref_text and "/Users/" not in ref_text


def test_skill_files_contain_no_hardcoded_secrets_or_pii() -> None:
    email_re = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
    for md_file in CANONICAL_SKILL_DIR.rglob("*.md"):
        text = md_file.read_text(encoding="utf-8")
        assert not contains_forbidden_secrets({"content": text}), f"Secret in {md_file}"
        assert not email_re.search(text), f"Hardcoded email PII in {md_file}"
        assert "/home/" not in text and "/Users/" not in text, f"Local path leak in {md_file}"


def test_security_rules_present_in_key_references() -> None:
    sec_text = (CANONICAL_SKILL_DIR / "references" / "security-boundaries.md").read_text(encoding="utf-8")
    portal_text = (CANONICAL_SKILL_DIR / "references" / "portal-permissions.md").read_text(encoding="utf-8")
    approval_text = (CANONICAL_SKILL_DIR / "references" / "approval-protocol.md").read_text(encoding="utf-8")

    assert "FORBIDDEN_FIELD_NAMES" in sec_text
    assert "wrap_untrusted_content" in sec_text
    assert "CAPTCHA" in sec_text

    assert "PREPARE_ONLY" in portal_text
    assert "NO_AUTOMATED_APPLY" in portal_text
    assert "linkedin" in portal_text.lower()
    assert "naukri" in portal_text.lower()
    assert "indeed" in portal_text.lower()

    assert "ApprovalSnapshot" in approval_text
    assert "confirmation_evidence" in approval_text
    assert "UNKNOWN" in approval_text


def test_find_canonical_skill_dir() -> None:
    found = find_canonical_skill_dir()
    assert found.resolve() == CANONICAL_SKILL_DIR.resolve()
    with pytest.raises(FileNotFoundError):
        find_canonical_skill_dir(CANONICAL_SKILL_DIR / "nonexistent")


def test_installer_dry_run_does_not_create_files(tmp_path: Path) -> None:
    summary = install_skill("all", scope="project", project_dir=tmp_path, dry_run=True)
    assert summary.dry_run is True
    assert len(summary.targets) == 3
    expected_count = EXPECTED_FILE_COUNT
    for item in summary.targets:
        assert item.status == "would_install"
        assert item.file_count == expected_count
        assert not Path(item.destination).exists()
    assert not (tmp_path / ".agents").exists()
    assert not (tmp_path / ".claude").exists()
    assert not (tmp_path / ".opencode").exists()


@pytest.mark.parametrize("target", ["codex", "claude", "opencode"])
def test_installer_single_target_parity(tmp_path: Path, target: str) -> None:
    summary = install_skill(target, scope="project", project_dir=tmp_path)  # type: ignore[arg-type]
    assert len(summary.targets) == 1
    item = summary.targets[0]
    dest = tmp_path / TARGET_RELATIVE_DIRS[target]  # type: ignore[index]
    assert Path(item.destination) == dest
    assert item.status == "installed"
    assert item.file_count == EXPECTED_FILE_COUNT

    for rel in item.files:
        src_bytes = (CANONICAL_SKILL_DIR / rel).read_bytes()
        dst_bytes = (dest / rel).read_bytes()
        assert dst_bytes == src_bytes


def test_installer_all_replaces_stale_files_cleanly(tmp_path: Path) -> None:
    for rel in TARGET_RELATIVE_DIRS.values():
        stale_file = tmp_path / rel / "references" / "stale-obsolete.md"
        stale_file.parent.mkdir(parents=True, exist_ok=True)
        stale_file.write_text("stale", encoding="utf-8")

    # Safe default (force=False) refuses to overwrite extra/stale files
    conflict_summary = install_skill("all", scope="project", project_dir=tmp_path)
    assert conflict_summary.total_files_synced == 0
    for item in conflict_summary.targets:
        assert item.status == "conflict"
        assert "references/stale-obsolete.md" in item.conflicting_files
    for rel in TARGET_RELATIVE_DIRS.values():
        assert (tmp_path / rel / "references" / "stale-obsolete.md").read_text(encoding="utf-8") == "stale"

    # Explicit force=True replaces stale files cleanly
    summary = install_skill("all", scope="project", project_dir=tmp_path, force=True)
    assert summary.total_files_synced == 3 * EXPECTED_FILE_COUNT
    for item in summary.targets:
        assert item.status == "installed"
        assert item.conflicting_files == ()
    for rel in TARGET_RELATIVE_DIRS.values():
        dest = tmp_path / rel
        assert not (dest / "references" / "stale-obsolete.md").exists()
        assert (dest / "SKILL.md").read_bytes() == (CANONICAL_SKILL_DIR / "SKILL.md").read_bytes()


def test_installer_protects_customized_skill_md_and_extra_files(tmp_path: Path) -> None:
    install_skill("codex", scope="project", project_dir=tmp_path)
    dest = tmp_path / TARGET_RELATIVE_DIRS["codex"]

    custom_skill_text = "# Customized Local SKILL.md\nDo not clobber me.\n"
    (dest / "SKILL.md").write_text(custom_skill_text, encoding="utf-8")
    extra_file = dest / "custom-notes.md"
    extra_file.write_text("User-owned local notes\n", encoding="utf-8")

    dry_summary = install_skill("codex", scope="project", project_dir=tmp_path, dry_run=True)
    assert dry_summary.targets[0].status == "conflict"
    assert dry_summary.targets[0].conflicting_files == ("SKILL.md", "custom-notes.md")
    assert dry_summary.targets[0].file_count == 0

    blocked = install_skill("codex", scope="project", project_dir=tmp_path, force=False)
    assert blocked.targets[0].status == "conflict"
    assert blocked.targets[0].conflicting_files == ("SKILL.md", "custom-notes.md")
    assert blocked.total_files_synced == 0
    assert (dest / "SKILL.md").read_text(encoding="utf-8") == custom_skill_text
    assert extra_file.read_text(encoding="utf-8") == "User-owned local notes\n"

    forced = install_skill("codex", scope="project", project_dir=tmp_path, force=True)
    assert forced.targets[0].status == "installed"
    assert forced.targets[0].conflicting_files == ()
    assert forced.total_files_synced == EXPECTED_FILE_COUNT
    assert (dest / "SKILL.md").read_bytes() == (CANONICAL_SKILL_DIR / "SKILL.md").read_bytes()
    assert not extra_file.exists()


def test_installer_idempotent_when_up_to_date(tmp_path: Path) -> None:
    first = install_skill("claude", scope="project", project_dir=tmp_path)
    assert first.targets[0].status == "installed"

    second = install_skill("claude", scope="project", project_dir=tmp_path)
    assert second.targets[0].status == "already_up_to_date"
    assert second.targets[0].conflicting_files == ()
    assert second.total_files_synced == EXPECTED_FILE_COUNT


def test_cli_install_skills_conflict_and_force_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from click.testing import CliRunner

    import cli

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    res_init = runner.invoke(cli.cli, ["install-skills", "--target", "codex", "--scope", "project", "--json"])
    assert res_init.exit_code == 0, res_init.output
    assert json.loads(res_init.output)["targets"][0]["status"] == "installed"

    dest = tmp_path / TARGET_RELATIVE_DIRS["codex"]
    (dest / "SKILL.md").write_text("custom override", encoding="utf-8")

    # cli install-skills without --force reports conflict and preserves customization
    res_conflict = runner.invoke(cli.cli, ["install-skills", "--target", "codex", "--scope", "project", "--json"])
    assert res_conflict.exit_code == 0, res_conflict.output
    conflict_payload = json.loads(res_conflict.output)
    assert conflict_payload["targets"][0]["status"] == "conflict"
    assert conflict_payload["targets"][0]["conflicting_files"] == ["SKILL.md"]
    assert (dest / "SKILL.md").read_text(encoding="utf-8") == "custom override"

    # cli install-skills --force overwrites intentionally
    res_force = runner.invoke(
        cli.cli, ["install-skills", "--target", "codex", "--scope", "project", "--force", "--json"]
    )
    assert res_force.exit_code == 0, res_force.output
    force_payload = json.loads(res_force.output)
    assert force_payload["targets"][0]["status"] == "installed"
    assert force_payload["targets"][0]["conflicting_files"] == []
    assert (dest / "SKILL.md").read_bytes() == (CANONICAL_SKILL_DIR / "SKILL.md").read_bytes()

    # python -m core.skill_installer --force also works
    (dest / "extra.md").write_text("extra", encoding="utf-8")
    rc = main(["--target", "codex", "--scope", "project", "--project-dir", str(tmp_path), "--force", "--json"])
    assert rc == 0
    mod_payload = json.loads(capsys.readouterr().out)
    assert mod_payload["targets"][0]["status"] == "installed"
    assert not (dest / "extra.md").exists()


def test_installer_user_scope_and_cli_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    user_summary = install_skill("codex", scope="user", home_dir=tmp_path)
    assert Path(user_summary.targets[0].destination) == tmp_path / ".agents" / "skills" / "applyforge"
    assert (tmp_path / ".agents" / "skills" / "applyforge" / "SKILL.md").is_file()

    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    rc = main(["--target", "all", "--scope", "project", "--project-dir", str(proj_dir), "--json"])
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["skill"] == "applyforge"
    assert len(captured["targets"]) == 3
    assert captured["total_files_synced"] == 3 * EXPECTED_FILE_COUNT


def test_claude_plugin_manifests_and_guide() -> None:
    plugin_json_path = REPO_ROOT / ".claude-plugin" / "plugin.json"
    mcp_json_path = REPO_ROOT / ".claude-plugin" / ".mcp.json"
    guide_path = REPO_ROOT / "docs" / "AGENT_SKILLS_GUIDE.md"

    assert plugin_json_path.is_file()
    assert mcp_json_path.is_file()
    assert guide_path.is_file()

    plugin_data = json.loads(plugin_json_path.read_text(encoding="utf-8"))
    mcp_data = json.loads(mcp_json_path.read_text(encoding="utf-8"))

    assert plugin_data["name"] == "applyforge"
    assert "applyforge-mcp" in plugin_data["description"]
    assert plugin_data["skills"] == "./skills/applyforge"
    assert plugin_data["mcpServers"] == "./.claude-plugin/.mcp.json"

    servers = mcp_data["mcpServers"]
    assert "applyforge" in servers
    assert servers["applyforge"]["command"] == "applyforge-mcp"
    assert servers["applyforge"]["args"] == []
    assert not contains_forbidden_secrets(mcp_data)

    guide_text = guide_path.read_text(encoding="utf-8")
    for required in ("Codex CLI", "Claude Code", "OpenCode", "applyforge-mcp", "core.skill_installer"):
        assert required in guide_text
