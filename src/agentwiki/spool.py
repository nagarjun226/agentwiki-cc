"""Spool file management — same pattern as AgentAudit-CC.

Work items are written atomically (atomic rename) before the caller returns.
File naming: <unix_seconds>-<pid>-<rand16hex>.json
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

from .config import get_spool_dir

logger = logging.getLogger(__name__)


def write_spool(operation: str, wiki_name: str, payload: dict[str, Any]) -> Path:
    """Atomically write a spool file. Returns the final path.

    Uses tmp file + rename — safe against crashes and concurrent writers.
    """
    spool_dir = get_spool_dir()
    spool_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{int(time.time())}-{os.getpid()}-{secrets.token_hex(8)}.json"
    final_path = spool_dir / filename
    tmp_path = spool_dir / (filename + ".tmp")

    data = {
        "operation": operation,
        "wiki_name": wiki_name,
        "timestamp": _iso_now(),
        "payload": payload,
    }
    tmp_path.write_text(json.dumps(data, indent=2))
    tmp_path.rename(final_path)  # atomic on POSIX
    return final_path


def read_spool_files() -> list[tuple[Path, dict[str, Any]]]:
    """Return all pending spool files, sorted by creation time (oldest first).

    Skips .tmp files (in-flight writes by another process).
    """
    spool_dir = get_spool_dir()
    if not spool_dir.exists():
        return []
    items = []
    for p in sorted(spool_dir.glob("*.json")):
        try:
            data = json.loads(p.read_text())
            items.append((p, data))
        except json.JSONDecodeError as e:
            logger.warning(
                "Corrupt spool file %s (bad JSON: %s) — moving to dead-letter", p.name, e
            )
            dead_letter_spool(p, f"JSONDecodeError: {e}")
        except OSError as e:
            logger.warning("Cannot read spool file %s (%s) — skipping", p.name, e)
    return items


def delete_spool_file(path: Path) -> None:
    """Remove a spool file after successful processing."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def dead_letter_spool(path: Path, error: str) -> None:
    """Move a failed spool file to dead-letter location."""
    dlq_dir = get_spool_dir() / "dead-letter"
    dlq_dir.mkdir(exist_ok=True)
    dlq_path = dlq_dir / path.name
    try:
        # Write error alongside the file
        error_path = dlq_dir / (path.name + ".error")
        error_path.write_text(error)
        path.rename(dlq_path)
    except OSError:
        pass


def _iso_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
