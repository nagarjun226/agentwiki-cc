"""Background worker for AgentWiki-CC.

Reads work items from the spool directory and processes them using
Claude Code in headless/non-interactive mode:
    claude --print --model <model> -p "<prompt>"

Uses a file lock (worker.lock) to prevent concurrent worker runs.
Same durability model as AgentAudit: spool files persist until processed.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

if sys.platform == "win32":
    raise ImportError(
        "AgentWiki-CC requires POSIX file locking and is not supported on Windows. "
        "Please use macOS or Linux."
    )

import fcntl  # noqa: E402 — POSIX only, imported after platform check
from typing import Any

from .config import (
    AGENTWIKI_DIR,
    Config,
    get_wiki_dir,
    get_worker_dir,
    load_config,
)
from .frontmatter import parse_page_file
from .index import log_event, write_index
from .spool import dead_letter_spool, delete_spool_file, read_spool_files
from .storage import get_db, log_access_event, upsert_fts

logger = logging.getLogger("agentwiki.worker")

LOCK_FILE = get_worker_dir() / "worker.lock"
WORKER_LOG = get_worker_dir() / "worker.log"

OPERATIONS = {
    "ingest-initial",
    "ingest-source",
    "ingest-session",
    "update-stale",
    "lint",
    "decay",
    "context-inject-log",
    "source-scan",
}


def run_worker(config: Config | None = None) -> None:
    """Entry point for the background worker. Acquires lock and drains spool."""
    if config is None:
        config = load_config()

    get_worker_dir().mkdir(parents=True, exist_ok=True)

    # Ensure the internal git repo is initialized (idempotent).
    # _git_commit is best-effort, but without git init, every commit silently fails.
    _ensure_git_repo()

    # Set up logging with rotation (5 MB max, 3 backups)
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(
        str(WORKER_LOG),
        maxBytes=5 * 1024 * 1024,  # 5 MB
        backupCount=3,
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if not root_logger.handlers:
        root_logger.addHandler(handler)

    # Pre-flight: verify Claude Code CLI is available before acquiring lock
    if not shutil.which("claude"):
        logger.error(
            "Claude Code CLI ('claude') not found in PATH. "
            "Worker cannot process LLM jobs. Install Claude Code and ensure it is in PATH."
        )
        return

    lock_fd = _acquire_lock()
    if lock_fd is None:
        logger.info("Worker already running — exiting.")
        return

    try:
        _drain_spool(config)
    finally:
        _release_lock(lock_fd)


def _drain_spool(config: Config) -> None:
    """Process all pending spool files."""
    items = read_spool_files()
    if not items:
        logger.info("Spool empty — nothing to do.")
        return

    logger.info(f"Processing {len(items)} spool item(s).")
    for path, data in items:
        operation = data.get("operation", "")
        wiki_name = data.get("wiki_name", "")
        payload = data.get("payload", {})

        try:
            _process_item(config, operation, wiki_name, payload)
            delete_spool_file(path)
            logger.info(f"Processed {operation} for {wiki_name}: {path.name}")
        except Exception as e:
            logger.error(f"Failed {operation} for {wiki_name}: {e}", exc_info=True)
            dead_letter_spool(path, str(e))


def _process_item(config: Config, operation: str, wiki_name: str, payload: dict[str, Any]) -> None:
    """Dispatch a single work item to the appropriate handler."""
    if operation == "ingest-initial":
        _op_ingest_initial(config, wiki_name, payload)
    elif operation == "ingest-source":
        _op_ingest_source(config, wiki_name, payload)
    elif operation == "ingest-session":
        _op_ingest_session(config, wiki_name, payload)
    elif operation == "update-stale":
        _op_update_stale(config, wiki_name, payload)
    elif operation == "lint":
        _op_lint(config, wiki_name, payload)
    elif operation == "decay":
        _op_decay(config, wiki_name, payload)
    elif operation == "context-inject-log":
        _op_context_inject_log(config, wiki_name, payload)
    elif operation == "source-scan":
        _op_source_scan(config, wiki_name, payload)
    else:
        logger.warning(f"Unknown operation: {operation}")


# ---------------------------------------------------------------------------
# Prompt helpers
# ---------------------------------------------------------------------------


def _validate_prompt_vars(template: str, required_vars: list[str], prompt_path: Path) -> None:
    """Warn if any expected template variables are missing from a prompt file.

    Typos like {{wiki-name}} instead of {{wiki_name}} fail silently at render
    time — the variable is never substituted. This catches them at load time.
    """
    for var in required_vars:
        if f"{{{{{var}}}}}" not in template:
            logger.warning(
                "Prompt %s is missing expected variable {{%s}} — "
                "it will not be substituted at render time",
                prompt_path.name,
                var,
            )


# ---------------------------------------------------------------------------
# Operation handlers
# ---------------------------------------------------------------------------


def _op_ingest_initial(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Run initial ingest for a wiki using Claude Code headless."""
    wiki_dir = get_wiki_dir(wiki_name)
    prompt_path = wiki_dir / "worker-prompts" / "ingest-initial.md"
    if not prompt_path.exists():
        logger.error(f"Missing prompt: {prompt_path}")
        return

    prompt_template = prompt_path.read_text()
    _validate_prompt_vars(prompt_template, ["wiki_name", "wiki_dir", "sources"], prompt_path)
    wiki_config_entry = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_config_entry:
        logger.error(f"Wiki not found in config: {wiki_name}")
        return

    # Build the full prompt
    sources_list = "\n".join(f"- {s.path}" for s in wiki_config_entry.sources)
    prompt = (
        prompt_template.replace("{{wiki_name}}", wiki_name)
        .replace("{{wiki_dir}}", str(wiki_dir))
        .replace("{{sources}}", sources_list)
    )

    _invoke_claude(prompt, config.ingest_model)

    # After ingest: rebuild index, update log, commit
    write_index(wiki_name)
    _rebuild_fts(wiki_name)
    log_event(wiki_name, "ingest-initial", "Initial ingest complete.")
    _git_commit(f"[{wiki_name}] ingest: initial scan")

    # Record current HEAD for each source so the next scan is incremental
    from .config import save_config as _save_config
    from .scan import get_current_git_commit, update_last_commit

    reloaded = load_config()
    changed = False
    wiki_cfg_reload = next((w for w in reloaded.wikis if w.name == wiki_name), None)
    if wiki_cfg_reload:
        for source in wiki_cfg_reload.sources:
            from pathlib import Path as _P

            src_path = _P(source.path).expanduser()
            current_commit = get_current_git_commit(src_path)
            if current_commit:
                update_last_commit(reloaded, wiki_name, source.path, current_commit)
                changed = True
        if changed:
            _save_config(reloaded)


def _op_ingest_source(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Ingest a single new source file."""
    wiki_dir = get_wiki_dir(wiki_name)
    prompt_path = wiki_dir / "worker-prompts" / "ingest-source.md"
    if not prompt_path.exists():
        logger.error("Missing ingest-source prompt for wiki %s: %s", wiki_name, prompt_path)
        return

    file_path = payload.get("file", "")
    template = prompt_path.read_text()
    _validate_prompt_vars(template, ["wiki_name", "wiki_dir", "source_file"], prompt_path)
    prompt = (
        template.replace("{{wiki_name}}", wiki_name)
        .replace("{{wiki_dir}}", str(wiki_dir))
        .replace("{{source_file}}", file_path)
    )
    _invoke_claude(prompt, config.ingest_model)
    write_index(wiki_name)
    _rebuild_fts(wiki_name)
    log_event(wiki_name, "ingest-source", f"Ingested: {file_path}")
    _git_commit(f"[{wiki_name}] ingest: new source {Path(file_path).name}")


def _op_ingest_session(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Extract learnings from a session transcript.

    The behavioral graph update runs unconditionally (it reads access events from
    the DB). The Claude invocation only runs when ``transcript_path`` is provided
    and the file actually exists — without it there is nothing to read.
    """
    session_id = payload.get("session_id", "")
    transcript_path = payload.get("transcript_path", "")

    # Behavioral graph: always update from access events stored in DB
    if session_id:
        try:
            from .graph import record_session_graph

            record_session_graph(wiki_name, session_id, config.half_life_days)
        except Exception as e:
            logger.warning(f"Graph update failed for session {session_id}: {e}")

    # Session learning: only if we have a readable transcript
    wiki_dir = get_wiki_dir(wiki_name)
    prompt_path = wiki_dir / "worker-prompts" / "ingest-session.md"
    if transcript_path and Path(transcript_path).exists() and prompt_path.exists():
        template = prompt_path.read_text()
        _validate_prompt_vars(
            template,
            ["wiki_name", "wiki_dir", "session_id", "transcript_path"],
            prompt_path,
        )
        prompt = (
            template.replace("{{wiki_name}}", wiki_name)
            .replace("{{wiki_dir}}", str(wiki_dir))
            .replace("{{session_id}}", session_id)
            .replace("{{transcript_path}}", transcript_path)
        )
        _invoke_claude(prompt, config.ingest_model)
        write_index(wiki_name)
        _rebuild_fts(wiki_name)
        _git_commit(f"[{wiki_name}] session: {session_id}")
    elif transcript_path and not Path(transcript_path).exists():
        logger.warning(
            f"ingest-session: transcript not found at {transcript_path!r} — "
            "skipping Claude invocation; graph update still ran."
        )

    log_event(wiki_name, "ingest-session", f"Session: {session_id}")


def _op_update_stale(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Update a stale wiki page from changed source files."""
    from .scan import mark_page_current

    wiki_dir = get_wiki_dir(wiki_name)
    prompt_path = wiki_dir / "worker-prompts" / "update-stale.md"
    if not prompt_path.exists():
        logger.error("Missing update-stale prompt for wiki %s: %s", wiki_name, prompt_path)
        return

    page = payload.get("page", "")
    changed_files = payload.get("changed_files", [])
    today = __import__("datetime").date.today().isoformat()
    template = prompt_path.read_text()
    _validate_prompt_vars(
        template,
        ["wiki_name", "wiki_dir", "page_path", "changed_files", "today"],
        prompt_path,
    )
    prompt = (
        template.replace("{{wiki_name}}", wiki_name)
        .replace("{{wiki_dir}}", str(wiki_dir))
        .replace("{{page_path}}", page)
        .replace("{{changed_files}}", "\n".join(changed_files))
        .replace("{{today}}", today)
    )
    _invoke_claude(prompt, config.model)
    # Mark page current after Claude updates it
    mark_page_current(wiki_name, page)
    _update_fts_for_page(wiki_name, page)
    log_event(wiki_name, "update-stale", f"Updated: {page}")
    _git_commit(f"[{wiki_name}] update: {page}")


def _op_source_scan(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Hourly source scan: detect changed files, mark pages stale, queue update-stale."""
    from .config import load_config, save_config
    from .scan import (
        get_current_git_commit,
        mark_page_stale,
        scan_wiki_for_changes,
        update_last_commit,
    )

    wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_cfg:
        logger.error(f"Wiki not found in config during scan: {wiki_name}")
        return

    result = scan_wiki_for_changes(wiki_name, wiki_cfg)
    if not result.has_changes:
        logger.info(f"Source scan for {wiki_name}: no changes detected.")
        return

    # Mark stale pages in frontmatter and queue update-stale for each.
    # Queue even when changed_files is empty (already-stale pages): the LLM
    # can still refresh the page using its current content + wiki context.
    from .spool import write_spool

    queued = 0
    for stale in result.stale_pages:
        mark_page_stale(wiki_name, stale.page_path, stale.changed_files)
        write_spool(
            "update-stale",
            wiki_name,
            {
                "page": stale.page_path,
                "changed_files": stale.changed_files,
            },
        )
        queued += 1

    # Update last_commit in config so next scan is incremental
    reloaded = load_config()
    wiki_cfg_reload = next((w for w in reloaded.wikis if w.name == wiki_name), None)
    if wiki_cfg_reload:
        for source in wiki_cfg_reload.sources:
            from pathlib import Path as _P

            src_path = _P(source.path).expanduser()
            current_commit = get_current_git_commit(src_path)
            if current_commit:
                update_last_commit(reloaded, wiki_name, source.path, current_commit)
        save_config(reloaded)

    summary = result.summary()
    log_event(wiki_name, "source-scan", f"{summary}. Queued {queued} update-stale job(s).")
    logger.info(f"Source scan for {wiki_name}: {summary}")


def _op_lint(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Run lint checks on the wiki (pure Python, no LLM needed for basic rules)."""
    from .lint import format_lint_report, run_lint

    issues = run_lint(wiki_name, config)
    summary = format_lint_report(issues, wiki_name)
    log_event(wiki_name, "lint", summary)
    _git_commit(f"[{wiki_name}] lint: nightly scan")


def _op_decay(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Apply time decay to behavioral graph weights (pure Python, no LLM)."""
    from .graph import apply_decay

    apply_decay(wiki_name, config.half_life_days)
    log_event(wiki_name, "decay", "Nightly weight decay applied.")
    _git_commit("[graph] decay: nightly weight decay")


def _op_context_inject_log(config: Config, wiki_name: str, payload: dict[str, Any]) -> None:
    """Backfill access_events for context-injected pages (spooled by hook)."""
    pages_injected = payload.get("pages_injected", [])
    session_id = payload.get("session_id", "unknown")
    task_hint = payload.get("task_hint")
    db = get_db()
    for page in pages_injected:
        log_access_event(
            db,
            session_id=session_id,
            wiki_name=wiki_name,
            page=page,
            event_type="context_inject",
            source="hook",
            task_hint=task_hint,
        )
    db.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _invoke_claude(prompt: str, model: str) -> str:
    """Invoke Claude Code in headless mode. Returns stdout. Raises on failure."""
    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise RuntimeError(
            "Claude Code CLI ('claude') not found in PATH. "
            "Install Claude Code and ensure it is authenticated."
        )
    try:
        result = subprocess.run(
            [claude_bin, "--print", "--model", model, "-p", prompt],
            capture_output=True,
            text=True,
            timeout=300,  # 5-minute timeout per LLM call
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            "Claude Code headless timed out after 300s. "
            "The wiki is large or the model is slow — consider using a faster model in config.yaml."
        )
    if result.returncode != 0:
        raise RuntimeError(f"Claude Code headless failed: {result.stderr[:500]}")
    return result.stdout


def _rebuild_fts(wiki_name: str) -> None:
    """Rebuild FTS5 index for all pages in a wiki."""
    from .frontmatter import extract_title_from_body

    pages_dir = get_wiki_dir(wiki_name) / "pages"
    if not pages_dir.exists():
        return
    db = get_db()
    for md_file in pages_dir.rglob("*.md"):
        rel_path = str(md_file.relative_to(pages_dir))
        try:
            meta, body = parse_page_file(md_file)
            title = meta.title or extract_title_from_body(body) or rel_path
            tags = " ".join(meta.tags)
            upsert_fts(
                db, wiki_name=wiki_name, page_path=rel_path, title=title, body=body, tags=tags
            )
        except Exception as e:
            logger.warning(f"FTS index failed for {rel_path}: {e}")
    db.close()


def _update_fts_for_page(wiki_name: str, page: str) -> None:
    """Update FTS5 index for a single page."""
    from .frontmatter import extract_title_from_body

    page_path = get_wiki_dir(wiki_name) / "pages" / page
    if not page_path.exists():
        return
    db = get_db()
    try:
        meta, body = parse_page_file(page_path)
        title = meta.title or extract_title_from_body(body) or page
        tags = " ".join(meta.tags)
        upsert_fts(db, wiki_name=wiki_name, page_path=page, title=title, body=body, tags=tags)
    except Exception as e:
        logger.warning(f"FTS update failed for {page}: {e}")
    finally:
        db.close()


def _ensure_git_repo() -> None:
    """Idempotently initialize the internal git repository if it doesn't exist."""
    git_dir = AGENTWIKI_DIR / ".git"
    if git_dir.exists():
        return
    try:
        subprocess.run(
            ["git", "-C", str(AGENTWIKI_DIR), "init"], capture_output=True, timeout=10, check=True
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(AGENTWIKI_DIR),
                "commit",
                "--allow-empty",
                "-m",
                "Initial commit",
                "--author",
                "AgentWiki Worker <agentwiki@local>",
            ],
            capture_output=True,
            timeout=10,
        )
        logger.info("Initialized internal git repo at %s", AGENTWIKI_DIR)
    except Exception as e:
        logger.warning("Could not initialize git repo (non-fatal): %s", e)


def _git_commit(message: str) -> None:
    """Commit all changes in ~/.nativeagents/plugins/agentwiki/ to internal git. Best-effort."""
    try:
        subprocess.run(
            ["git", "-C", str(AGENTWIKI_DIR), "add", "-A"], capture_output=True, timeout=10
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(AGENTWIKI_DIR),
                "commit",
                "-m",
                message,
                "--author",
                "AgentWiki Worker <agentwiki@local>",
            ],
            capture_output=True,
            timeout=10,
        )
    except Exception as e:
        logger.warning(f"Git commit failed (non-fatal): {e}")


def _acquire_lock() -> int | None:
    """Try to acquire worker.lock. Returns fd on success, None if already held.

    Handles stale locks left by crashed processes: if the lock file is older
    than 2 hours and still held, the holding process is almost certainly dead.
    On POSIX, flock locks are released when the process dies, so a successful
    LOCK_NB acquire always means the previous holder is gone.
    """
    try:
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Write our PID so other tools can inspect the lock holder
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        return fd
    except (IOError, OSError):
        # Check if the lock file is very old (crashed worker left it held by
        # a dead process on a different OS that doesn't auto-release flock).
        # On Linux/macOS flock is released on process exit, so this is only a
        # safety net for edge cases (e.g. NFS, containers).
        try:
            age_seconds = os.path.getmtime(str(LOCK_FILE))
            import time as _time

            if _time.time() - age_seconds > 2 * 3600:  # 2 hours
                logger.warning(
                    "Worker lock is >2h old — previous worker may have crashed. "
                    "If 'agentwiki worker run' does nothing, delete: %s",
                    LOCK_FILE,
                )
        except OSError:
            pass
        return None


def _release_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    except Exception:
        pass


if __name__ == "__main__":
    run_worker()
