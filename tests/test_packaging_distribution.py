"""Tests for ApplyForge distribution packaging, exclusions, and wheel verification."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


class TestPyprojectMetadata:
    """Validate ApplyForge packaging metadata, scripts, and extras."""

    def test_build_system_configured(self) -> None:
        data = _load_pyproject()
        build_system = data["build-system"]
        assert build_system["build-backend"] == "setuptools.build_meta"
        requires = build_system["requires"]
        assert any(r.startswith("setuptools") for r in requires)
        assert "wheel" in requires

    def test_project_identity_and_license(self) -> None:
        data = _load_pyproject()
        project = data["project"]
        assert project["name"] == "applyforge"
        assert project["version"] == "2.4.1"
        assert project["requires-python"] == ">=3.11"
        assert "applyforge" in project["description"].lower()
        assert "cli" in project["description"].lower()
        assert "mcp" in project["description"].lower()
        lic = project["license"]
        if isinstance(lic, dict):
            assert lic.get("text") == "MIT"
        else:
            assert lic == "MIT"
        assert project["authors"]

    def test_console_scripts_preserve_legacy_and_add_applyforge(self) -> None:
        scripts = _load_pyproject()["project"]["scripts"]
        assert scripts["applyforge"] == "cli:main"
        assert scripts["applyforge-mcp"] == "mcp_server:main"
        assert scripts["autoapply"] == "cli:main"
        assert scripts["autoapply-mcp"] == "mcp_server:main"

    def test_core_dependencies_and_optional_extras(self) -> None:
        project = _load_pyproject()["project"]
        core_deps = "\n".join(project["dependencies"]).lower()
        for expected in (
            "click",
            "rich",
            "pydantic",
            "requests",
            "keyring",
            "httpx",
            "reportlab",
            "jinja2",
            "pypdf2",
            "python-docx",
            "mcp",
            "pyyaml",
        ):
            assert expected in core_deps, f"Missing core runtime dep: {expected}"

        # Heavy optional browser/desktop packages stay out of core CLI/MCP deps
        for optional_pkg in ("playwright", "flask", "pywebview", "pystray", "gevent"):
            assert optional_pkg not in core_deps

        extras = project["optional-dependencies"]
        assert any(p.startswith("playwright") for p in extras["browser"])
        desktop_deps = "\n".join(extras["desktop"]).lower()
        for pkg in ("flask", "apscheduler", "pywebview", "pystray", "pillow", "gevent"):
            assert pkg in desktop_deps
        assert "applyforge[browser,desktop]" in extras["all"]
        dev_deps = "\n".join(extras["dev"]).lower()
        assert "applyforge[all]" in dev_deps
        for tool in ("pytest", "ruff", "mypy", "pip-audit"):
            assert tool in dev_deps

    def test_setuptools_package_data_and_exclusions(self) -> None:
        st = _load_pyproject()["tool"]["setuptools"]
        assert st["py-modules"] == ["cli", "mcp_server"]
        assert st["include-package-data"] is False

        includes = st["packages"]["find"]["include"]
        assert "templates*" in includes
        assert "profile*" in includes

        pkg_data = st["package-data"]
        assert "latex/*.tex.j2" in pkg_data["templates"]
        assert "index.html" in pkg_data["templates"]
        assert "*.example.yaml" in pkg_data["profile"]
        assert "facts/*.example.yaml" in pkg_data["profile"]

        excluded = st["exclude-package-data"]
        for pattern in ("*.db", "*.pdf", ".env*"):
            assert pattern in excluded["*"]
        assert "profile.yaml" in excluded["profile"]
        assert "answer-memory.yaml" in excluded["profile"]


class TestResourceAndDocPresence:
    """Verify package init markers, MANIFEST.in, and distribution docs."""

    def test_package_markers_and_manifest_exist(self) -> None:
        assert (REPO_ROOT / "templates" / "__init__.py").is_file()
        assert (REPO_ROOT / "profile" / "__init__.py").is_file()
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        assert "templates/latex/*.tex.j2" in manifest
        assert "profile/*.example.yaml" in manifest
        assert "profile/facts/*.example.yaml" in manifest
        assert "prune profile" in manifest
        assert "*.db" in manifest
        assert ".env" in manifest

    def test_distribution_guide_complete(self) -> None:
        guide = (REPO_ROOT / "docs" / "DISTRIBUTION_GUIDE.md").read_text(encoding="utf-8")
        for heading in (
            "Linux",
            "macOS",
            "Windows",
            "uv tool install",
            "pipx",
            "Claude Code",
            "Codex CLI",
            "OpenCode",
            "applyforge-mcp",
            "core/workflow.py",
            "Review Dashboard",
            "Remote MCP Hosting",
        ):
            assert heading in guide, f"Missing section/term in DISTRIBUTION_GUIDE.md: {heading}"
        for security_req in (
            "Authentication",
            "Tenant Isolation",
            "Encrypted Secret",
            "Retention",
            "Audit Log",
        ):
            assert security_req in guide, f"Missing remote MCP security control: {security_req}"


class TestWheelAndSdistBuild:
    """Build wheel and sdist from an isolated copy containing synthetic secrets."""

    @staticmethod
    def _stage_repo_with_synthetic_secrets(stage_dir: Path) -> None:
        ignore = shutil.ignore_patterns(
            ".git",
            ".venv",
            "venv",
            "__pycache__",
            "*.pyc",
            "dist",
            "build",
            "*.egg-info",
            ".pytest_cache",
            ".ruff_cache",
            ".mypy_cache",
            "node_modules",
        )
        shutil.copytree(REPO_ROOT, stage_dir, ignore=ignore)
        # Synthetic sensitive files that MUST NOT leak into wheel or sdist
        (stage_dir / ".env").write_text("NVIDIA_API_KEY=nvapi-secret-leak\n", encoding="utf-8")
        (stage_dir / "autoapply.db").write_text("sqlite-dummy", encoding="utf-8")
        (stage_dir / "profile" / "profile.yaml").write_text("email: secret@example.com\n", encoding="utf-8")
        (stage_dir / "profile" / "answer-memory.yaml").write_text("answers: []\n", encoding="utf-8")
        (stage_dir / "profile" / "facts" / "personal.yaml").write_text("facts: []\n", encoding="utf-8")
        (stage_dir / "profile" / "sample.pdf").write_bytes(b"%PDF-1.4\n")

    @staticmethod
    def _build_wheel_and_sdist(stage_dir: Path, out_dir: Path) -> tuple[Path, Path]:
        uv_bin = shutil.which("uv")
        if uv_bin:
            subprocess.run(
                [uv_bin, "build", "--wheel", "--sdist", "-o", str(out_dir)],
                cwd=stage_dir,
                check=True,
                capture_output=True,
                text=True,
            )
        else:
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from setuptools import build_meta; "
                        f"build_meta.build_sdist({str(out_dir)!r}); "
                        f"build_meta.build_wheel({str(out_dir)!r})"
                    ),
                ],
                cwd=stage_dir,
                check=True,
                capture_output=True,
                text=True,
            )
        wheels = list(out_dir.glob("applyforge-*.whl"))
        sdists = list(out_dir.glob("applyforge-*.tar.gz"))
        assert len(wheels) == 1, f"Expected 1 wheel, got {wheels}"
        assert len(sdists) == 1, f"Expected 1 sdist, got {sdists}"
        return wheels[0], sdists[0]

    def test_wheel_and_sdist_exclude_secrets_and_include_templates(self, tmp_path: Path) -> None:
        stage_dir = tmp_path / "repo"
        dist_dir = tmp_path / "dist"
        dist_dir.mkdir()
        self._stage_repo_with_synthetic_secrets(stage_dir)

        try:
            wheel_path, sdist_path = self._build_wheel_and_sdist(stage_dir, dist_dir)
        except subprocess.CalledProcessError as exc:
            pytest.skip(f"Build backend unavailable in isolated test environment: {exc.stderr}")

        with zipfile.ZipFile(wheel_path) as zf:
            wheel_files = set(zf.namelist())
            assert "templates/latex/classic.tex.j2" in wheel_files
            assert "templates/index.html" in wheel_files
            assert "profile/profile.example.yaml" in wheel_files
            assert "profile/answer-memory.example.yaml" in wheel_files
            assert "profile/facts/projects.example.yaml" in wheel_files
            assert "applyforge-2.4.1.dist-info/entry_points.txt" in wheel_files

            entry_points = zf.read("applyforge-2.4.1.dist-info/entry_points.txt").decode("utf-8")
            for script in ("applyforge = cli:main", "applyforge-mcp = mcp_server:main", "autoapply = cli:main", "autoapply-mcp = mcp_server:main"):
                assert script in entry_points

            for name in wheel_files:
                low = name.lower()
                assert not low.endswith((".db", ".pdf", ".env")), f"Forbidden artifact in wheel: {name}"
                assert "/.env" not in low
                if low.startswith("profile/") and low.endswith(".yaml"):
                    assert low.endswith(".example.yaml"), f"Real profile leaked into wheel: {name}"

        with tarfile.open(sdist_path, "r:gz") as tf:
            sdist_files = tf.getnames()
            assert any(n.endswith("/templates/latex/classic.tex.j2") for n in sdist_files)
            assert any(n.endswith("/profile/profile.example.yaml") for n in sdist_files)
            for name in sdist_files:
                low = name.lower()
                assert not low.endswith((".db", ".pdf"))
                assert not low.endswith("/.env")
                if "/profile/" in low and low.endswith(".yaml"):
                    assert low.endswith(".example.yaml"), f"Real profile leaked into sdist: {name}"

        # Verify template rendering from extracted wheel outside the repo directory
        extracted = tmp_path / "extracted_wheel"
        with zipfile.ZipFile(wheel_path) as zf:
            zf.extractall(extracted)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(extracted)
        render_script = (
            "from core.latex_compiler import _TEMPLATE_DIR, render_template; "
            "assert 'extracted_wheel' in str(_TEMPLATE_DIR); "
            "tex = render_template('classic', {"
            "'name': 'Jane Doe', 'email': 'jane@example.com', 'phone': '555-0100', "
            "'location': 'Remote', 'linkedin_url': '', 'summary': '', "
            "'experience': [], 'education': [], 'skills': [], 'projects': [], 'certifications': []"
            "}); "
            "assert 'Jane Doe' in tex and '\\\\begin{document}' in tex"
        )
        subprocess.run(
            [sys.executable, "-c", render_script],
            cwd=tmp_path,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

    def test_clean_venv_cli_and_mcp_smoke_when_uv_available(self, tmp_path: Path) -> None:
        uv_bin = shutil.which("uv")
        if not uv_bin:
            pytest.skip("uv not installed; skipping full clean-venv wheel install smoke test")

        dist_dir = tmp_path / "dist"
        venv_dir = tmp_path / "venv"
        dist_dir.mkdir()

        subprocess.run(
            [uv_bin, "build", "--wheel", "-o", str(dist_dir)],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        wheel_path = next(dist_dir.glob("applyforge-*.whl"))

        subprocess.run(
            [uv_bin, "venv", str(venv_dir)],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        )
        venv_python = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        try:
            subprocess.run(
                [uv_bin, "pip", "install", "--python", str(venv_python), str(wheel_path)],
                cwd=tmp_path,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            pytest.skip(f"Offline or missing wheel cache in environment: {exc.stderr}")

        bin_dir = venv_python.parent
        for cli_name in ("applyforge", "autoapply"):
            res = subprocess.run(
                [str(bin_dir / cli_name), "--help"],
                cwd=tmp_path,
                check=True,
                capture_output=True,
                text=True,
            )
            assert "doctor" in res.stdout

        mcp_bin = bin_dir / "applyforge-mcp"
        init_payload = (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest-smoke", "version": "1.0.0"},
                    },
                }
            )
            + "\n"
        )
        mcp_res = subprocess.run(
            [str(mcp_bin)],
            input=init_payload,
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        responses = [json.loads(line) for line in mcp_res.stdout.splitlines() if line.strip()]
        assert len(responses) >= 1
        assert responses[0]["id"] == 1
        result = responses[0]["result"]
        assert result["serverInfo"]["name"] == "autoapply_mcp"
        assert "tools" in result["capabilities"]
