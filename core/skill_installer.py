"""Portable ApplyForge Agent Skill installer for Codex, Claude Code, and OpenCode.

Syncs the single canonical skill bundle (``skills/applyforge/``) deterministically
to target CLI skill directories without maintaining divergent copies.
"""

from __future__ import annotations

import argparse
import importlib.resources
import json
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

SkillTarget = Literal["codex", "claude", "opencode"]
TargetChoice = Literal["codex", "claude", "opencode", "all"]
InstallScope = Literal["project", "user"]
TargetStatus = Literal[
    "installed",
    "would_install",
    "already_canonical",
    "already_up_to_date",
    "conflict",
]

SKILL_NAME = "applyforge"

TARGET_RELATIVE_DIRS: dict[SkillTarget, Path] = {
    "codex": Path(".agents") / "skills" / SKILL_NAME,
    "claude": Path(".claude") / "skills" / SKILL_NAME,
    "opencode": Path(".opencode") / "skills" / SKILL_NAME,
}

_IGNORED_NAMES: frozenset[str] = frozenset({"__pycache__", ".git", ".DS_Store"})


@dataclass(frozen=True)
class InstalledTargetSummary:
    """Result for a single target installation."""

    target: SkillTarget
    scope: InstallScope
    source_dir: str
    destination: str
    file_count: int
    files: tuple[str, ...]
    dry_run: bool
    status: TargetStatus
    conflicting_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary to a JSON-friendly dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class InstallRunSummary:
    """Aggregate summary returned by ``install_skill``."""

    skill: str
    scope: InstallScope
    source_dir: str
    dry_run: bool
    targets: tuple[InstalledTargetSummary, ...]
    total_files_synced: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize aggregate summary to a JSON-friendly dictionary."""
        return {
            "skill": self.skill,
            "scope": self.scope,
            "source_dir": self.source_dir,
            "dry_run": self.dry_run,
            "total_files_synced": self.total_files_synced,
            "targets": [t.to_dict() for t in self.targets],
        }


def _is_valid_skill_dir(path: Path) -> bool:
    return path.is_dir() and (path / "SKILL.md").is_file()


def find_canonical_skill_dir(source_dir: Path | str | None = None) -> Path:
    """Locate the single canonical ``skills/applyforge`` directory.

    Searches relative to the repository root, current working directory,
    installed package data prefix, and ``importlib.resources``.
    """
    if source_dir is not None:
        explicit = Path(source_dir).expanduser().resolve()
        if not _is_valid_skill_dir(explicit):
            raise FileNotFoundError(
                f"Canonical skill directory missing SKILL.md: {explicit}"
            )
        return explicit

    candidates: list[Path] = [
        Path(__file__).resolve().parent.parent / "skills" / SKILL_NAME,
        Path.cwd() / "skills" / SKILL_NAME,
        Path(sys.prefix) / "share" / "applyforge" / "skills" / SKILL_NAME,
        Path(sys.prefix) / "share" / "autoapply" / "skills" / SKILL_NAME,
    ]

    try:
        pkg_skills = importlib.resources.files("skills") / SKILL_NAME
        candidates.append(Path(str(pkg_skills)))
    except Exception:
        pass

    for candidate in candidates:
        resolved = candidate.resolve()
        if _is_valid_skill_dir(resolved):
            return resolved

    raise FileNotFoundError(
        "Could not locate canonical skills/applyforge directory containing SKILL.md."
    )


def _collect_canonical_files(source_dir: Path) -> list[Path]:
    """Return sorted relative file paths under *source_dir*, excluding build artifacts."""
    rel_files: list[Path] = []
    for item in sorted(source_dir.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(source_dir)
        if any(part in _IGNORED_NAMES for part in rel.parts) or item.suffix == ".pyc":
            continue
        rel_files.append(rel)
    if not rel_files:
        raise ValueError(f"Canonical skill directory contains no files: {source_dir}")
    return rel_files


def _resolve_targets(target: TargetChoice) -> tuple[SkillTarget, ...]:
    if target == "all":
        return ("codex", "claude", "opencode")
    if target not in TARGET_RELATIVE_DIRS:
        valid = ", ".join((*TARGET_RELATIVE_DIRS.keys(), "all"))
        raise ValueError(f"Unsupported target '{target}'. Choose from: {valid}")
    return (target,)


def resolve_target_destination(
    target: SkillTarget,
    *,
    scope: InstallScope = "project",
    project_dir: Path | str | None = None,
    home_dir: Path | str | None = None,
) -> Path:
    """Resolve the destination path for *target* under *scope*."""
    rel = TARGET_RELATIVE_DIRS[target]
    if scope == "project":
        root = Path(project_dir).expanduser().resolve() if project_dir else Path.cwd().resolve()
    elif scope == "user":
        root = Path(home_dir).expanduser().resolve() if home_dir else Path.home().resolve()
    else:
        raise ValueError(f"Unsupported scope '{scope}'. Choose 'project' or 'user'.")
    return root / rel


def _detect_conflicts(
    source_dir: Path,
    destination: Path,
    rel_files: list[Path],
) -> tuple[bool, tuple[str, ...]]:
    """Inspect *destination* against *source_dir* without modifying files.

    Returns ``(is_up_to_date, conflicting_rel_paths)``.
    Conflicts include extra files in *destination* not present in *rel_files*
    and existing canonical files whose contents differ from *source_dir*.
    """
    if not destination.exists() and not destination.is_symlink():
        return False, ()

    if destination.is_symlink() or not destination.is_dir():
        return False, (".",)

    canonical_set = {rel.as_posix(): rel for rel in rel_files}
    conflicts: list[str] = []
    existing_files: dict[str, Path] = {}

    for item in sorted(destination.rglob("*")):
        if item.is_symlink() and not item.is_dir():
            rel_posix = item.relative_to(destination).as_posix()
            if not any(part in _IGNORED_NAMES for part in Path(rel_posix).parts):
                conflicts.append(rel_posix)
            continue
        if not item.is_file():
            continue
        rel = item.relative_to(destination)
        if any(part in _IGNORED_NAMES for part in rel.parts) or item.suffix == ".pyc":
            continue
        rel_posix = rel.as_posix()
        existing_files[rel_posix] = item
        if rel_posix not in canonical_set:
            conflicts.append(rel_posix)

    for rel_posix, rel in canonical_set.items():
        dst_file = existing_files.get(rel_posix)
        if dst_file is not None and dst_file.read_bytes() != (source_dir / rel).read_bytes():
            conflicts.append(rel_posix)

    unique_conflicts = tuple(sorted(set(conflicts)))
    if unique_conflicts:
        return False, unique_conflicts

    is_up_to_date = all(rel_posix in existing_files for rel_posix in canonical_set)
    return is_up_to_date, ()


def _sync_directory(source_dir: Path, destination: Path, rel_files: list[Path]) -> None:
    """Replace *destination* cleanly with exact files from *source_dir*."""
    if destination.is_symlink():
        destination.unlink()
    elif destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for rel in rel_files:
        src_file = source_dir / rel
        dst_file = destination / rel
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)


def install_skill(
    target: TargetChoice = "all",
    *,
    scope: InstallScope = "project",
    project_dir: Path | str | None = None,
    home_dir: Path | str | None = None,
    source_dir: Path | str | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> InstallRunSummary:
    """Install the canonical ApplyForge skill into one or more CLI target directories."""
    canonical_src = find_canonical_skill_dir(source_dir)
    rel_files = _collect_canonical_files(canonical_src)
    rel_strs = tuple(rel.as_posix() for rel in rel_files)
    selected_targets = _resolve_targets(target)

    summaries: list[InstalledTargetSummary] = []
    for tgt in selected_targets:
        dest = resolve_target_destination(
            tgt,
            scope=scope,
            project_dir=project_dir,
            home_dir=home_dir,
        )
        if dest.resolve() == canonical_src.resolve():
            summaries.append(
                InstalledTargetSummary(
                    target=tgt,
                    scope=scope,
                    source_dir=str(canonical_src),
                    destination=str(dest),
                    file_count=len(rel_files),
                    files=rel_strs,
                    dry_run=dry_run,
                    status="already_canonical",
                )
            )
            continue

        is_up_to_date, conflicts = _detect_conflicts(canonical_src, dest, rel_files)
        if conflicts and not force:
            summaries.append(
                InstalledTargetSummary(
                    target=tgt,
                    scope=scope,
                    source_dir=str(canonical_src),
                    destination=str(dest),
                    file_count=0,
                    files=(),
                    dry_run=dry_run,
                    status="conflict",
                    conflicting_files=conflicts,
                )
            )
            continue

        if is_up_to_date and not force:
            summaries.append(
                InstalledTargetSummary(
                    target=tgt,
                    scope=scope,
                    source_dir=str(canonical_src),
                    destination=str(dest),
                    file_count=len(rel_files),
                    files=rel_strs,
                    dry_run=dry_run,
                    status="already_up_to_date",
                )
            )
            continue

        if not dry_run:
            _sync_directory(canonical_src, dest, rel_files)

        summaries.append(
            InstalledTargetSummary(
                target=tgt,
                scope=scope,
                source_dir=str(canonical_src),
                destination=str(dest),
                file_count=len(rel_files),
                files=rel_strs,
                dry_run=dry_run,
                status="would_install" if dry_run else "installed",
            )
        )

    total_synced = sum(s.file_count for s in summaries)
    return InstallRunSummary(
        skill=SKILL_NAME,
        scope=scope,
        source_dir=str(canonical_src),
        dry_run=dry_run,
        targets=tuple(summaries),
        total_files_synced=total_synced,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m core.skill_installer",
        description="Install the canonical ApplyForge skill for Codex, Claude Code, and OpenCode.",
    )
    parser.add_argument(
        "--target",
        choices=("codex", "claude", "opencode", "all"),
        default="all",
        help="Target CLI skill directory mapping (default: all).",
    )
    parser.add_argument(
        "--scope",
        choices=("project", "user"),
        default="project",
        help="Install into project root or user home directory (default: project).",
    )
    parser.add_argument(
        "--project-dir",
        type=Path,
        default=None,
        help="Project root directory when --scope=project (default: current working directory).",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Override canonical skills/applyforge source directory.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned skill sync without writing or deleting files.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite customized or conflicting files in destination skill directories.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit installation summary as JSON.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``python -m core.skill_installer``."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    summary = install_skill(
        target=args.target,
        scope=args.scope,
        project_dir=args.project_dir,
        source_dir=args.source_dir,
        dry_run=args.dry_run,
        force=args.force,
    )
    if args.json_output:
        print(json.dumps(summary.to_dict(), indent=2))
    else:
        mode = "DRY RUN" if summary.dry_run else "INSTALLED"
        print(f"[{mode}] skill={summary.skill} scope={summary.scope} source={summary.source_dir}")
        for item in summary.targets:
            conflict_suffix = (
                f", conflicts={list(item.conflicting_files)}; pass --force to overwrite"
                if item.conflicting_files
                else ""
            )
            print(
                f"  - {item.target}: {item.destination} "
                f"({item.file_count} files, status={item.status}{conflict_suffix})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
