"""Source change detection for AgentWiki-CC.

Compares source directories against wiki pages' last_source_change timestamps
to find stale pages and new files with no wiki coverage.

Two detection strategies:
  - git-based: `git log <last_commit>..HEAD --name-status` (preferred for git repos)
  - mtime-based: compare file mtime against page's last_source_change (fallback)
"""

from __future__ import annotations

import logging
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config, WikiConfig, WikiSource, get_pages_dir
from .frontmatter import PageMeta, parse_page_file, render_page
from .index import list_pages

logger = logging.getLogger(__name__)

# Source file extensions to scan
SOURCE_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".swift",
    ".c",
    ".cpp",
    ".h",
    ".md",
    ".yaml",
    ".yml",
    ".toml",
    ".json",
    ".sh",
}

# Directories to always skip
SKIP_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".tox",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".eggs",
    "*.egg-info",
}


def scan_wiki_for_changes(wiki_name: str, wiki_cfg: WikiConfig) -> "ScanResult":
    """Scan all sources for a wiki and return what needs updating.

    Returns a ScanResult with:
      - stale_pages: pages whose source files changed
      - new_files: source files with no wiki page
      - unchanged_pages: pages still current
    """
    result = ScanResult(wiki_name=wiki_name)

    all_source_files: set[Path] = set()
    for source in wiki_cfg.sources:
        src_path = Path(source.path).expanduser()
        if not src_path.exists():
            logger.warning("Source directory not found, skipping: %s", src_path)
            continue
        changed = _detect_changed_files(src_path, source)
        all_source_files.update(_walk_source_files(src_path))
        for f in changed:
            result.changed_source_files.add(f)

    # Build reverse map: source_file → [wiki_pages]
    pages = list_pages(wiki_name)
    pages_dir = get_pages_dir(wiki_name)
    file_to_pages: dict[Path, list[str]] = {}

    for page in pages:
        page_file = pages_dir / page["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for sf in meta.source_files:
            abs_sf = Path(sf).expanduser()
            file_to_pages.setdefault(abs_sf, []).append(page["path"])

    # Find stale pages (source files changed → mark page stale)
    stale_page_set: set[str] = set()
    for changed_file in result.changed_source_files:
        for page_path in file_to_pages.get(changed_file, []):
            if page_path not in stale_page_set:
                stale_page_set.add(page_path)
                result.stale_pages.append(
                    StalePage(
                        page_path=page_path,
                        changed_files=[str(changed_file)],
                    )
                )

    # Also mark pages stale via mtime comparison (catches non-git cases)
    for page in pages:
        if page["path"] in stale_page_set:
            continue
        if page["status"] == "stale":
            # Already known stale
            result.stale_pages.append(
                StalePage(
                    page_path=page["path"],
                    changed_files=[],
                )
            )
            stale_page_set.add(page["path"])
            continue
        page_file = pages_dir / page["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        if _is_stale_by_mtime(meta):
            result.stale_pages.append(
                StalePage(
                    page_path=page["path"],
                    changed_files=_get_changed_source_files_by_mtime(meta),
                )
            )
            stale_page_set.add(page["path"])

    # Find source files with no wiki coverage
    covered_files: set[Path] = set()
    for page in pages:
        page_file = pages_dir / page["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for sf in meta.source_files:
            covered_files.add(Path(sf).expanduser())

    for src_file in all_source_files:
        if src_file not in covered_files:
            result.uncovered_files.append(src_file)

    # Unchanged pages
    covered_page_paths = {p.page_path for p in result.stale_pages}
    result.unchanged_pages = [p["path"] for p in pages if p["path"] not in covered_page_paths]

    return result


def mark_page_stale(wiki_name: str, page_path: str, changed_files: list[str]) -> None:
    """Update a page's frontmatter to status: stale in-place."""
    page_file = get_pages_dir(wiki_name) / page_path
    if not page_file.exists():
        return
    try:
        meta, body = parse_page_file(page_file)
        if meta.status != "stale":
            meta.status = "stale"
            page_file.write_text(render_page(meta, body))
    except Exception:
        pass


def mark_page_current(wiki_name: str, page_path: str) -> None:
    """Update a page's frontmatter to status: current, set last_reviewed."""
    page_file = get_pages_dir(wiki_name) / page_path
    if not page_file.exists():
        return
    try:
        meta, body = parse_page_file(page_file)
        meta.status = "current"
        meta.last_reviewed = datetime.now(timezone.utc).date().isoformat()
        # Update last_source_change to current mtime of source files
        latest_mtime = _get_latest_source_mtime(meta.source_files)
        if latest_mtime:
            meta.last_source_change = latest_mtime
        page_file.write_text(render_page(meta, body))
    except Exception:
        pass


def update_last_commit(config: Config, wiki_name: str, source_path: str, commit: str) -> None:
    """Store the last processed git commit SHA for a source directory."""
    wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_cfg:
        return
    for source in wiki_cfg.sources:
        if source.path == source_path:
            source.last_commit = commit
            source.last_ingest = datetime.now(timezone.utc).isoformat()
            break


def get_current_git_commit(path: Path) -> str | None:
    """Return HEAD commit SHA for a git repo, or None if not a git repo."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None


def is_git_repo(path: Path) -> bool:
    """Check if path is inside a git repository."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return result.returncode == 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _detect_changed_files(src_path: Path, source: WikiSource) -> set[Path]:
    """Return set of changed files since last ingest."""
    if is_git_repo(src_path) and source.last_commit:
        return _git_changed_files(src_path, source.last_commit)
    else:
        # Fallback: all files (will be filtered by mtime per page)
        return set()


def _git_changed_files(src_path: Path, since_commit: str) -> set[Path]:
    """Return set of files changed since since_commit using git log."""
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(src_path),
                "log",
                f"{since_commit}..HEAD",
                "--name-only",
                "--format=",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return set()
        changed = set()
        for line in result.stdout.splitlines():
            line = line.strip()
            if line:
                abs_path = (src_path / line).resolve()
                if abs_path.exists():
                    changed.add(abs_path)
        return changed
    except Exception:
        return set()


def _walk_source_files(src_path: Path) -> set[Path]:
    """Walk src_path and return all source files (respecting SKIP_DIRS)."""
    files: set[Path] = set()
    for root, dirs, filenames in os.walk(src_path):
        # Prune skip dirs in-place
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for filename in filenames:
            fp = Path(root) / filename
            if fp.suffix in SOURCE_EXTENSIONS:
                files.add(fp.resolve())
    return files


def _is_stale_by_mtime(meta: PageMeta) -> bool:
    """Check if any source file's mtime is newer than page's last_source_change."""
    if not meta.source_files or not meta.last_source_change:
        return False
    try:
        last_change_ts = datetime.fromisoformat(meta.last_source_change.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return False
    for sf in meta.source_files:
        sf_path = Path(sf).expanduser()
        if not sf_path.exists():
            continue
        mtime = datetime.fromtimestamp(sf_path.stat().st_mtime, tz=timezone.utc)
        if mtime > last_change_ts:
            return True
    return False


def _get_changed_source_files_by_mtime(meta: PageMeta) -> list[str]:
    """Return source files that are newer than page's last_source_change."""
    if not meta.source_files or not meta.last_source_change:
        return []
    try:
        last_change_ts = datetime.fromisoformat(meta.last_source_change.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return []
    changed = []
    for sf in meta.source_files:
        sf_path = Path(sf).expanduser()
        if not sf_path.exists():
            continue
        mtime = datetime.fromtimestamp(sf_path.stat().st_mtime, tz=timezone.utc)
        if mtime > last_change_ts:
            changed.append(sf)
    return changed


def _get_latest_source_mtime(source_files: list[str]) -> str | None:
    """Return ISO timestamp of newest source file's mtime."""
    latest: datetime | None = None
    for sf in source_files:
        sf_path = Path(sf).expanduser()
        if not sf_path.exists():
            continue
        mtime = datetime.fromtimestamp(sf_path.stat().st_mtime, tz=timezone.utc)
        if latest is None or mtime > latest:
            latest = mtime
    return latest.isoformat() if latest else None


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


class StalePage:
    def __init__(self, page_path: str, changed_files: list[str]):
        self.page_path = page_path
        self.changed_files = changed_files

    def to_dict(self) -> dict[str, Any]:
        return {"page_path": self.page_path, "changed_files": self.changed_files}


class ScanResult:
    def __init__(self, wiki_name: str):
        self.wiki_name = wiki_name
        self.changed_source_files: set[Path] = set()
        self.stale_pages: list[StalePage] = []
        self.uncovered_files: list[Path] = []
        self.unchanged_pages: list[str] = []

    @property
    def has_changes(self) -> bool:
        return bool(self.stale_pages or self.uncovered_files)

    def summary(self) -> str:
        parts = []
        if self.stale_pages:
            parts.append(f"{len(self.stale_pages)} stale page(s)")
        if self.uncovered_files:
            parts.append(f"{len(self.uncovered_files)} uncovered file(s)")
        if not parts:
            return "No changes detected."
        return ", ".join(parts)
