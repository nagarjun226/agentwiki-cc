"""Claude Code hook entry point for AgentWiki-CC.

Called as: python -m agentwiki.hook
Dispatches on HOOK_EVENT_NAME env var (Claude Code >= 0.2.0).
Always exits 0 — never blocks Claude Code.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


def _handle_session_start() -> None:
    try:
        from .config import get_pages_dir, load_config
        from .context import format_context
        from .spool import write_spool

        config = load_config()
        output = format_context(config)
        if output:
            print(output)
        if output and config.wikis:
            session_id = os.environ.get("CLAUDE_SESSION_ID", "cli")
            for wiki in config.wikis:
                pages_dir = get_pages_dir(wiki.name)
                wiki_pages = [
                    p for p in re.findall(r"\b(\S+\.md)\b", output) if (pages_dir / p).exists()
                ]
                if wiki_pages:
                    write_spool(
                        "context-inject-log",
                        wiki.name,
                        {"pages_injected": wiki_pages[:10], "session_id": session_id},
                    )
    except Exception:  # noqa: BLE001 — hooks must never block Claude Code
        pass


def _handle_stop() -> None:
    try:
        from .config import load_config
        from .spool import write_spool

        config = load_config()
        sid = os.environ.get("CLAUDE_SESSION_ID", "unknown")

        transcript_path = ""
        if sid and sid != "unknown":
            cwd_mangled = str(Path.cwd()).lstrip("/").replace("/", "-")
            candidate = Path.home() / ".claude" / "projects" / f"-{cwd_mangled}" / f"{sid}.jsonl"
            if candidate.exists():
                transcript_path = str(candidate)

        for wiki in config.wikis:
            write_spool(
                "ingest-session",
                wiki.name,
                {
                    "session_id": sid,
                    "cwd": str(Path.cwd()),
                    "transcript_path": transcript_path,
                },
            )

        subprocess.Popen(
            [sys.executable, "-m", "agentwiki.worker"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:  # noqa: BLE001 — hooks must never block Claude Code
        pass


def main() -> None:
    event = os.environ.get("HOOK_EVENT_NAME", "")
    if event == "SessionStart":
        _handle_session_start()
    elif event in ("Stop", "SessionEnd"):
        _handle_stop()
    sys.exit(0)


if __name__ == "__main__":
    main()
