"""AgentWiki-CC CLI — main entry point.

All commands are registered here. The CLI is the primary interface for
humans and agents (via skills). The hook script calls this CLI.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import click
from rich.console import Console

from .config import (
    AGENTWIKI_DIR,
    Config,
    get_bin_dir,
    get_graph_dir,
    get_pages_dir,
    get_spool_dir,
    get_wiki_dir,
    get_worker_dir,
    load_config,
    save_config,
)
from .frontmatter import parse_page_file, render_page
from .index import find_stale_pages, get_page_count, list_pages, write_index
from .storage import get_db, log_access_event, search_fts

console = Console()
err_console = Console(stderr=True)


@click.group()
@click.version_option(package_name="agentwiki-cc")
def main() -> None:
    """AgentWiki-CC — agent-maintained wiki for Claude Code."""
    pass


# ═══════════════════════════════════════════════════════════════
# SETUP & CONFIG
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.option("--type", "wiki_type", default=None, help="Wiki type (skip interactive prompt)")
@click.option("--name", default=None, help="Wiki name")
@click.option("--source", "source_path", default=None, help="Source directory")
@click.option("--non-interactive", is_flag=True, default=False, help="Use defaults for all prompts")
def init(
    wiki_type: str | None, name: str | None, source_path: str | None, non_interactive: bool
) -> None:
    """Interactive setup: create a new wiki and register hooks."""
    from .init_cmd import run_init

    run_init(
        non_interactive=non_interactive,
        wiki_type_name=wiki_type,
        wiki_name=name,
        source_path=source_path,
    )


@main.group()
def hooks() -> None:
    """Manage Claude Code session hooks."""
    pass


@hooks.command(name="install")
def hooks_install() -> None:
    """Install AgentWiki hooks into Claude Code settings.json.

    Adds SessionStart (context injection) and Stop (session recording)
    hooks to ~/.claude/settings.json. Safe to run multiple times.
    """
    from .init_cmd import _create_agentwiki_dir, _install_skills, _register_hooks

    _create_agentwiki_dir()
    _register_hooks()
    _install_skills()
    config = load_config()
    config.hooks_registered = True
    save_config(config)
    click.echo("✓ Hooks installed:")
    click.echo("  SessionStart → agentwiki context  (injects wiki pages)")
    click.echo("  Stop         → agentwiki session-end  (records session for graph)")
    click.echo("  Skills       → ~/.claude/commands/wiki-*.md")
    click.echo("")
    click.echo("Restart Claude Code to activate.")


@hooks.command(name="uninstall")
def hooks_uninstall() -> None:
    """Remove AgentWiki hooks from Claude Code settings.json."""
    from .init_cmd import CLAUDE_SETTINGS_PATHS

    # Match on the hook script filename — handles both old tilde and new expanded paths
    hook_script_name = "agentwiki-hook.sh"

    removed = False
    for settings_path in CLAUDE_SETTINGS_PATHS:
        if not settings_path.exists():
            continue
        try:
            import json as _json

            data = _json.loads(settings_path.read_text())
        except Exception:
            continue
        hooks_data = data.get("hooks", {})

        def _entry_matches(entry: dict) -> bool:
            # New nested schema: {"hooks": [{"type":..., "command":...}, ...]}
            for h in entry.get("hooks", []) or []:
                if isinstance(h, dict) and hook_script_name in h.get("command", ""):
                    return True
            # Legacy flat schema: {"command":..., "timeout":...}
            return hook_script_name in entry.get("command", "")

        for hook_key in ("SessionStart", "Stop"):
            before = hooks_data.get(hook_key, [])
            after = [h for h in before if not (isinstance(h, dict) and _entry_matches(h))]
            if len(after) < len(before):
                hooks_data[hook_key] = after
                removed = True
        data["hooks"] = hooks_data
        settings_path.write_text(_json.dumps(data, indent=2))

    if removed:
        config = load_config()
        config.hooks_registered = False
        save_config(config)
        click.echo("✓ AgentWiki hooks removed from settings.json.")
        click.echo("  Restart Claude Code to deactivate.")
    else:
        click.echo("No AgentWiki hooks found in settings.json.")


@main.command()
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def status(as_json: bool) -> None:
    """Show health and status of all configured wikis."""
    config = load_config()
    if not config.wikis:
        if as_json:
            click.echo(
                json.dumps({"wikis": [], "message": "No wikis configured. Run: agentwiki init"})
            )
        else:
            click.echo("No wikis configured. Run: agentwiki init")
        return

    db = get_db()
    results = []
    for w in config.wikis:
        page_count = get_page_count(w.name)
        stale = find_stale_pages(w.name)
        event_count = db.execute(
            "SELECT COUNT(*) FROM access_events WHERE wiki_name = ?", (w.name,)
        ).fetchone()[0]
        spool_count = len(list(get_spool_dir().glob("*.json"))) if get_spool_dir().exists() else 0
        results.append(
            {
                "name": w.name,
                "type": w.wiki_type,
                "enabled": w.enabled,
                "pages": page_count,
                "stale": len(stale),
                "access_events": event_count,
                "spool_items": spool_count,
                "sources": [s.path for s in w.sources],
            }
        )
    db.close()

    if as_json:
        click.echo(json.dumps({"wikis": results}, indent=2))
        return

    for r in results:
        status_icon = "✓" if r["enabled"] else "✗"
        stale_warning = f" ⚠ {r['stale']} stale" if r["stale"] > 0 else ""
        spool_info = f" [spool: {r['spool_items']}]" if r["spool_items"] > 0 else ""
        click.echo(
            f"{status_icon} {r['name']} ({r['type']}) — "
            f"{r['pages']} pages, {r['access_events']} access events"
            f"{stale_warning}{spool_info}"
        )
        for src in r["sources"]:
            click.echo(f"    source: {src}")


# ═══════════════════════════════════════════════════════════════
# QUERY & NAVIGATE
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.argument("page_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
@click.option(
    "--from-page",
    "from_page",
    default=None,
    hidden=True,
    help="Page that linked here (for behavioral graph edge tracking)",
)
def show(page_path: str, wiki: str | None, as_json: bool, from_page: str | None) -> None:
    """Display a wiki page."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    # Try pages/ prefix first, then direct path (within wiki_dir only)
    wiki_dir = get_wiki_dir(wiki_name)
    pages_dir = wiki_dir / "pages"
    wiki_dir_resolved = str(wiki_dir.resolve())

    def _within_wiki(p: Path) -> bool:
        return (
            str(p.resolve()).startswith(wiki_dir_resolved + os.sep)
            or str(p.resolve()) == wiki_dir_resolved
        )

    raw_candidates = [
        pages_dir / page_path,
        wiki_dir / page_path,
        pages_dir / (page_path + ".md"),
    ]
    candidates = [p for p in raw_candidates if _within_wiki(p)]
    if len(candidates) < len(raw_candidates):
        click.echo(f"Invalid page path (outside wiki): {page_path}", err=True)
        sys.exit(1)
    page_file = next((p for p in candidates if p.exists()), None)

    if not page_file:
        click.echo(f"Page not found: {page_path}", err=True)
        click.echo(f"  Searched in: {wiki_dir / 'pages'}", err=True)
        sys.exit(1)

    meta, body = parse_page_file(page_file)

    # Log access event (include from_page for sequential edge tracking)
    session_id = os.environ.get("CLAUDE_SESSION_ID", "cli")
    db = get_db()
    log_access_event(
        db,
        session_id=session_id,
        wiki_name=wiki_name,
        page=str(page_file.relative_to(wiki_dir / "pages")),
        event_type="page_view",
        source="cli",
        from_page=from_page,
    )
    db.close()

    if as_json:
        click.echo(
            json.dumps(
                {
                    "wiki": wiki_name,
                    "path": page_path,
                    "meta": {
                        "type": meta.page_type,
                        "title": meta.title,
                        "status": meta.status,
                        "tags": meta.tags,
                        "related": meta.related,
                        "pinned": meta.pinned,
                    },
                    "body": body,
                },
                indent=2,
            )
        )
        return

    # Human-readable output
    stale_warning = " ⚠ STALE" if meta.status == "stale" else ""
    click.echo(f"\n{'─' * 60}")
    click.echo(f"  {meta.title or page_path}  [{meta.page_type}]{stale_warning}")
    click.echo(f"{'─' * 60}")
    if meta.tags:
        click.echo(f"  Tags: {', '.join(meta.tags)}")
    click.echo("")
    click.echo(body)
    if meta.related:
        click.echo(f"\nRelated: {', '.join(meta.related)}")
    click.echo(f"{'─' * 60}\n")


@main.command(name="list")
@click.option("--type", "page_type", default=None, help="Filter by page type")
@click.option("--wiki", default=None, help="Wiki name")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def list_cmd(page_type: str | None, wiki: str | None, as_json: bool) -> None:
    """List wiki pages, optionally filtered by type."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    pages = list_pages(wiki_name, page_type=page_type)

    if as_json:
        click.echo(json.dumps({"wiki": wiki_name, "pages": pages, "count": len(pages)}, indent=2))
        return

    if not pages:
        click.echo(f"No pages in '{wiki_name}'" + (f" of type '{page_type}'" if page_type else ""))
        return

    # Group by type
    by_type: dict[str, list[dict]] = {}
    for p in pages:
        by_type.setdefault(p["type"], []).append(p)

    type_order = ["overview", "module", "pattern", "invariant", "decision", "gotcha", "runbook"]
    all_types = type_order + sorted(t for t in by_type if t not in type_order)

    click.echo(f"\n{wiki_name} — {len(pages)} page(s)\n")
    for ptype in all_types:
        if ptype not in by_type:
            continue
        click.echo(f"  {ptype.upper()}")
        for p in by_type[ptype]:
            stale = " ⚠" if p["status"] == "stale" else ""
            pinned = " ★" if p["pinned"] else ""
            click.echo(f"    {p['path']:<50} {p['title'][:40]}{stale}{pinned}")
        click.echo("")


@main.command()
@click.argument("term")
@click.option("--wiki", default=None, help="Wiki name (default: search all)")
@click.option(
    "--all-wikis", "all_wikis", is_flag=True, default=False, help="Search across all wikis"
)
@click.option("--limit", default=10, help="Maximum results to return")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def search(term: str, wiki: str | None, all_wikis: bool, limit: int, as_json: bool) -> None:
    """Full-text search across wiki pages."""
    config = load_config()
    wiki_name = None if all_wikis else (wiki or _default_wiki(config))

    db = get_db()
    results = search_fts(db, term, wiki_name=wiki_name, limit=limit)

    # Log access event for search
    session_id = os.environ.get("CLAUDE_SESSION_ID", "cli")
    for r in results:
        log_access_event(
            db,
            session_id=session_id,
            wiki_name=r["wiki_name"],
            page=r["page_path"],
            event_type="query_result",
            source="cli",
            query=term,
        )
    db.close()

    if as_json:
        click.echo(json.dumps({"query": term, "results": results}, indent=2))
        return

    if not results:
        click.echo(f"No results for: {term}")
        click.echo(
            "  Tip: use simple words without special characters (AND/OR/quotes can cause parse errors)"
        )
        click.echo("  Try: agentwiki list   to browse all pages")
        return

    click.echo(f"\n{len(results)} result(s) for '{term}':\n")
    for r in results:
        click.echo(f"  {r['page_path']:<50} {r['title']}")
    click.echo("")


@main.command()
@click.argument("question")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def query(question: str, wiki: str | None, as_json: bool) -> None:
    """Search wiki and rank by behavioral graph (FTS + weights)."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    db = get_db()
    results = search_fts(db, question, wiki_name=wiki_name, limit=20)

    # Load node weights + recent pages for weight-boosted ranking
    weight_rows = db.execute(
        "SELECT page, composite_weight FROM node_weights WHERE wiki_name = ?", (wiki_name,)
    ).fetchall()
    weights = {r["page"]: r["composite_weight"] for r in weight_rows}

    # Co-access edges for path proximity boost (top 50 edges)
    co_rows = db.execute(
        """SELECT page_a, page_b, weight FROM co_access_edges
           WHERE wiki_a = ? AND wiki_b = ? AND weight > 0.1
           ORDER BY weight DESC LIMIT 50""",
        (wiki_name, wiki_name),
    ).fetchall()
    co_edges = [{"a": r["page_a"], "b": r["page_b"], "w": r["weight"]} for r in co_rows]

    # Recent pages: last 10 access events in this wiki
    recent_rows = db.execute(
        """SELECT DISTINCT page FROM access_events
           WHERE wiki_name = ? ORDER BY timestamp DESC LIMIT 10""",
        (wiki_name,),
    ).fetchall()
    recent_pages = [r["page"] for r in recent_rows]

    from .graph import path_proximity as _calc_proximity

    # Re-rank: FTS BM25 * (1 + 0.5*composite) * (1 + 0.3*path_proximity)
    for r in results:
        bm25 = abs(r.get("rank", 0.0) or 0.0)  # FTS rank is negative; abs for scoring
        composite = weights.get(r["page_path"], 0.0)
        prox = _calc_proximity(r["page_path"], recent_pages, co_edges)
        r["score"] = bm25 * (1 + 0.5 * composite) * (1 + 0.3 * prox)

    results.sort(key=lambda x: -x["score"])
    results = results[:10]  # top 10 after re-ranking

    # Log
    session_id = os.environ.get("CLAUDE_SESSION_ID", "cli")
    for r in results:
        log_access_event(
            db,
            session_id=session_id,
            wiki_name=wiki_name,
            page=r["page_path"],
            event_type="query_result",
            source="cli",
            query=question,
        )
    db.close()

    if as_json:
        click.echo(json.dumps({"query": question, "results": results}, indent=2))
        return

    if not results:
        click.echo(f"No results for: {question}")
        click.echo(
            "  Tip: use simple keywords — special FTS5 operators (AND, OR, quotes) may cause parse errors"
        )
        click.echo("  Try: agentwiki list   to browse all pages")
        return

    click.echo(f"\n{len(results)} result(s) for '{question}':\n")
    for r in results:
        score_str = f"(score: {r.get('score', 0.0):.2f})" if r.get("score") else ""
        click.echo(f"  {r['page_path']:<50} {r['title']:<40} {score_str}")
    click.echo("")


# ═══════════════════════════════════════════════════════════════
# CONTEXT (SESSIONSTART HOOK)
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def context(as_json: bool) -> None:
    """Output SessionStart context block (what the hook injects).

    Fast path: reads files + pre-computed weights, no SQLite in hot path.
    Always exits 0 — never blocks Claude Code.
    """
    try:
        from .context import format_context

        config = load_config()
        output = format_context(config)
        if output:
            click.echo(output)
        elif not config.wikis:
            # Only show hint when run interactively (not from hook)
            session_id = os.environ.get("CLAUDE_SESSION_ID", "")
            if not session_id or session_id == "cli":
                click.echo(
                    "No wiki configured — nothing to inject.\nRun: agentwiki init",
                    err=True,
                )

        # Spool context-inject events for worker to backfill access_events.
        # Extract .md paths from output and attribute each page only to the wiki
        # whose pages/ directory actually contains it (avoids cross-wiki pollution).
        if output and config.wikis:
            import re

            from .config import get_pages_dir
            from .spool import write_spool

            session_id = os.environ.get("CLAUDE_SESSION_ID", "cli")
            all_pages_in_output = re.findall(r"\b(\S+\.md)\b", output)
            for wiki in config.wikis:
                pages_dir = get_pages_dir(wiki.name)
                wiki_pages = [p for p in all_pages_in_output if (pages_dir / p).exists()]
                if wiki_pages:
                    write_spool(
                        "context-inject-log",
                        wiki.name,
                        {
                            "pages_injected": wiki_pages[:10],
                            "session_id": session_id,
                        },
                    )
    except Exception:
        pass  # Never block Claude Code


@main.command(name="session-end")
@click.argument("session_id", required=False)
def session_end(session_id: str | None) -> None:
    """Stop hook: spool session info, kick worker. Always exits 0."""
    try:
        from .spool import write_spool

        config = load_config()
        sid = session_id or os.environ.get("CLAUDE_SESSION_ID", "unknown")

        # Try to locate the Claude Code session transcript.
        # Claude Code stores transcripts at:
        #   ~/.claude/projects/<mangled-cwd>/<session_id>.jsonl
        # where the mangled CWD replaces '/' with '-' and strips the leading '/'.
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

        # Kick worker in background
        _kick_worker_bg()
    except Exception:
        pass  # Never block Claude Code
    finally:
        sys.exit(0)


# ═══════════════════════════════════════════════════════════════
# AGENT WRITES
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.argument("page_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--content-file", "content_file", default=None, help="Path to file with page content")
@click.option(
    "--stdin", "use_stdin", is_flag=True, default=False, help="Read page content from stdin"
)
def update(page_path: str, wiki: str | None, content_file: str | None, use_stdin: bool) -> None:
    """Write or update a wiki page (agent use — validates frontmatter)."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    # Read content
    if use_stdin:
        content = sys.stdin.read()
    elif content_file:
        try:
            content = Path(content_file).read_text()
        except FileNotFoundError:
            click.echo(f"File not found: {content_file}", err=True)
            sys.exit(1)
    else:
        click.echo("Provide --content-file or --stdin", err=True)
        sys.exit(1)

    # Validate frontmatter
    meta, body = _parse_or_fail(content)
    if not meta.title:
        click.echo("Error: page must have a title in frontmatter", err=True)
        sys.exit(1)
    if meta.page_type == "unknown":
        click.echo("Error: page must have a type in frontmatter", err=True)
        sys.exit(1)

    # Write page
    pages_dir = get_pages_dir(wiki_name)
    page_file = _safe_page_file(pages_dir, page_path)
    page_file.parent.mkdir(parents=True, exist_ok=True)

    from .frontmatter import render_page

    page_file.write_text(render_page(meta, body))

    # Update index + FTS
    write_index(wiki_name)
    from .storage import upsert_fts

    db = get_db()
    upsert_fts(
        db,
        wiki_name=wiki_name,
        page_path=page_path,
        title=meta.title,
        body=body,
        tags=" ".join(meta.tags),
    )

    # Log access event
    session_id = os.environ.get("CLAUDE_SESSION_ID", "cli")
    log_access_event(
        db,
        session_id=session_id,
        wiki_name=wiki_name,
        page=page_path,
        event_type="page_update",
        source="cli",
    )
    db.close()

    click.echo(f"✓ Updated: {page_path}")


@main.command()
@click.argument("from_page")
@click.argument("to_page")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def link(from_page: str, to_page: str, wiki: str | None) -> None:
    """Add an explicit backlink between two pages."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    pages_dir = get_pages_dir(wiki_name)
    page_file = _safe_page_file(pages_dir, from_page)
    if not page_file.exists():
        click.echo(f"Page not found: {from_page}", err=True)
        sys.exit(1)

    meta, body = parse_page_file(page_file)
    if to_page not in meta.related:
        meta.related.append(to_page)
        from .frontmatter import render_page

        page_file.write_text(render_page(meta, body))
        click.echo(f"✓ Linked {from_page} → {to_page}")
    else:
        click.echo(f"Link already exists: {from_page} → {to_page}")


# ═══════════════════════════════════════════════════════════════
# MAINTENANCE
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--file", "source_file", default=None, help="Single file to ingest")
@click.option(
    "--full",
    "full_ingest",
    is_flag=True,
    default=False,
    help="Force full re-ingest (wipes existing pages)",
)
@click.option(
    "--yes",
    "-y",
    "confirmed",
    is_flag=True,
    default=False,
    help="Skip confirmation prompt for --full",
)
def ingest(wiki: str | None, source_file: str | None, full_ingest: bool, confirmed: bool) -> None:
    """Queue source ingest for background worker.

    With no flags: detects changed source files and queues update-stale jobs.
    First run (no pages yet) or --full: queues full ingest-initial job.
    --file <path>: queues ingest-source for a single file.
    """
    from .index import get_page_count
    from .spool import write_spool

    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    if source_file:
        write_spool("ingest-source", wiki_name, {"file": source_file})
        click.echo(f"Queued ingest-source for: {source_file}")
    elif full_ingest or get_page_count(wiki_name) == 0:
        # Confirm destructive full re-ingest when pages already exist
        if full_ingest and get_page_count(wiki_name) > 0 and not confirmed:
            click.confirm(
                f"Full re-ingest will wipe and rebuild all pages for '{wiki_name}'. Continue?",
                abort=True,
            )
        # Wipe existing pages so the worker starts from a clean slate
        if full_ingest:
            import shutil

            pages_dir = get_pages_dir(wiki_name)
            if pages_dir.exists():
                shutil.rmtree(pages_dir)
            pages_dir.mkdir(parents=True, exist_ok=True)
            # Clear stale FTS and graph data for this wiki
            from .storage import delete_wiki_from_fts, get_db

            with get_db() as db:
                delete_wiki_from_fts(db, wiki_name)
                db.execute("DELETE FROM node_weights WHERE wiki_name=?", (wiki_name,))
        # First run or forced full re-ingest
        write_spool("ingest-initial", wiki_name, {})
        click.echo(f"Queued full ingest for: {wiki_name}")
    else:
        # Incremental: detect changed source files and queue update-stale jobs
        from .config import save_config
        from .scan import (
            get_current_git_commit,
            mark_page_stale,
            scan_wiki_for_changes,
            update_last_commit,
        )

        wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
        if not wiki_cfg:
            click.echo(f"Wiki not found: {wiki_name}", err=True)
            sys.exit(1)

        result = scan_wiki_for_changes(wiki_name, wiki_cfg)
        if not result.has_changes:
            click.echo(f"No changes detected for {wiki_name}.")
        else:
            queued = 0
            for stale in result.stale_pages:
                mark_page_stale(wiki_name, stale.page_path, stale.changed_files)
                if stale.changed_files:
                    write_spool(
                        "update-stale",
                        wiki_name,
                        {
                            "page": stale.page_path,
                            "changed_files": stale.changed_files,
                        },
                    )
                    queued += 1
            click.echo(f"{result.summary()}. Queued {queued} update-stale job(s).")

            # Update last_commit so next scan is incremental
            from pathlib import Path as _P

            for source in wiki_cfg.sources:
                src_path = _P(source.path).expanduser()
                commit = get_current_git_commit(src_path)
                if commit:
                    update_last_commit(config, wiki_name, source.path, commit)
            save_config(config)

    _kick_worker_bg()
    click.echo("Worker launched. Check: agentwiki worker status")


@main.command()
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--all", "all_wikis", is_flag=True, default=False, help="Lint all configured wikis")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def lint(wiki: str | None, all_wikis: bool, as_json: bool) -> None:
    """Run lint checks on the wiki."""
    from .lint import run_lint

    config = load_config()

    wikis_to_lint = [w.name for w in config.wikis] if all_wikis else [wiki or _default_wiki(config)]

    all_issues = []
    for wiki_name in wikis_to_lint:
        if not wiki_name:
            continue
        issues = run_lint(wiki_name)
        for i in issues:
            i["wiki"] = wiki_name
        all_issues.extend(issues)

    if as_json:
        click.echo(json.dumps({"issues": all_issues}, indent=2))
        return

    if not all_issues:
        click.echo("✓ No lint issues found.")
        return

    for i in all_issues:
        sev = i["severity"].upper()
        click.echo(f"  [{sev}] {i['message']}")


# ═══════════════════════════════════════════════════════════════
# SOURCE MANAGEMENT
# ═══════════════════════════════════════════════════════════════


@main.group()
def source() -> None:
    """Manage source directories for a wiki."""
    pass


@source.command(name="add")
@click.argument("path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def source_add(path: str, wiki: str | None) -> None:
    """Register a new source directory."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_cfg:
        click.echo(f"Wiki not found: {wiki_name}", err=True)
        sys.exit(1)

    # Warn if the source directory doesn't exist yet (saves config anyway —
    # the directory may be created later, e.g. a project not yet cloned)
    source_path = Path(path).expanduser()
    if not source_path.exists():
        click.echo(
            f"Warning: directory does not exist: {path}\n"
            "The source was saved but ingest will skip it until the path exists.",
            err=True,
        )

    from .config import WikiSource

    wiki_cfg.sources.append(WikiSource(path=path))
    save_config(config)
    click.echo(f"✓ Added source: {path}")


@source.command(name="list")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def source_list(wiki: str | None, as_json: bool) -> None:
    """List registered source directories."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_cfg:
        click.echo(f"Wiki not found: {wiki_name}", err=True)
        sys.exit(1)

    sources = [{"path": s.path, "last_ingest": s.last_ingest} for s in wiki_cfg.sources]
    if as_json:
        click.echo(json.dumps(sources, indent=2))
        return
    for s in wiki_cfg.sources:
        last = s.last_ingest or "never"
        click.echo(f"  {s.path}  (last ingested: {last})")


@source.command(name="remove")
@click.argument("path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def source_remove(path: str, wiki: str | None) -> None:
    """Remove a source directory from a wiki."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_cfg:
        click.echo(f"Wiki not found: {wiki_name}", err=True)
        sys.exit(1)

    before = len(wiki_cfg.sources)
    wiki_cfg.sources = [s for s in wiki_cfg.sources if s.path != path]
    if len(wiki_cfg.sources) == before:
        click.echo(f"Source not found: {path}", err=True)
        sys.exit(1)

    save_config(config)
    click.echo(f"✓ Removed source: {path}")


# ═══════════════════════════════════════════════════════════════
# WIKI MANAGEMENT
# ═══════════════════════════════════════════════════════════════


@main.group(name="wiki")
def wiki_group() -> None:
    """Manage wikis."""
    pass


@wiki_group.command(name="list")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def wiki_list(as_json: bool) -> None:
    """List all configured wikis."""
    config = load_config()
    wikis = [
        {"name": w.name, "type": w.wiki_type, "enabled": w.enabled, "created_at": w.created_at}
        for w in config.wikis
    ]
    if as_json:
        click.echo(json.dumps(wikis, indent=2))
        return
    if not wikis:
        click.echo("No wikis configured. Run: agentwiki init")
        return
    for w in wikis:
        status_icon = "✓" if w["enabled"] else "✗"
        click.echo(f"  {status_icon} {w['name']} ({w['type']})")


@wiki_group.command(name="delete")
@click.argument("name")
@click.option("--yes", is_flag=True, default=False, help="Skip confirmation prompt")
def wiki_delete(name: str, yes: bool) -> None:
    """Delete a wiki (pages deleted, access events preserved)."""
    config = load_config()
    wiki_cfg = next((w for w in config.wikis if w.name == name), None)
    if not wiki_cfg:
        click.echo(f"Wiki not found: {name}", err=True)
        sys.exit(1)

    if not yes:
        click.confirm(f"Delete wiki '{name}'? This removes all pages.", abort=True)

    import shutil

    wiki_dir = get_wiki_dir(name)
    if wiki_dir.exists():
        shutil.rmtree(wiki_dir)

    # Clean up all DB state for this wiki
    from .storage import delete_wiki_from_fts

    db = get_db()
    delete_wiki_from_fts(db, name)
    db.execute("DELETE FROM node_weights WHERE wiki_name = ?", (name,))
    db.execute("DELETE FROM co_access_edges WHERE wiki_a = ? OR wiki_b = ?", (name, name))
    db.execute("DELETE FROM sequential_edges WHERE from_wiki = ? OR to_wiki = ?", (name, name))
    db.commit()
    db.close()

    config.wikis = [w for w in config.wikis if w.name != name]
    save_config(config)
    click.echo(f"✓ Deleted wiki: {name}")


# ═══════════════════════════════════════════════════════════════
# PAGE MANAGEMENT
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.argument("page_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--yes", is_flag=True, default=False, help="Skip confirmation prompt")
def delete(page_path: str, wiki: str | None, yes: bool) -> None:
    """Remove a wiki page and update index."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    pages_dir = get_pages_dir(wiki_name)
    page_file = _safe_page_file(pages_dir, page_path)
    if not page_file.exists():
        click.echo(f"Page not found: {page_path}", err=True)
        sys.exit(1)

    if not yes:
        click.confirm(f"Delete page '{page_path}'?", abort=True)

    page_file.unlink()
    from .storage import delete_from_fts

    db = get_db()
    delete_from_fts(db, wiki_name, page_path)
    db.execute(
        "DELETE FROM node_weights WHERE wiki_name = ? AND page = ?",
        (wiki_name, page_path),
    )
    db.commit()
    db.close()
    write_index(wiki_name)
    click.echo(f"✓ Deleted: {page_path}")


@main.command()
@click.argument("old_path")
@click.argument("new_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def rename(old_path: str, new_path: str, wiki: str | None) -> None:
    """Rename/move a wiki page and update all backlinks."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    pages_dir = get_pages_dir(wiki_name)
    old_file = _safe_page_file(pages_dir, old_path)
    new_file = _safe_page_file(pages_dir, new_path)

    if not old_file.exists():
        click.echo(f"Page not found: {old_path}", err=True)
        sys.exit(1)

    new_file.parent.mkdir(parents=True, exist_ok=True)
    old_file.rename(new_file)

    # Update backlinks in all pages
    _update_backlinks(wiki_name, old_path, new_path)

    # Update FTS
    meta, body = parse_page_file(new_file)
    from .storage import delete_from_fts, upsert_fts

    db = get_db()
    delete_from_fts(db, wiki_name, old_path)
    db.execute(
        "DELETE FROM node_weights WHERE wiki_name = ? AND page = ?",
        (wiki_name, old_path),
    )
    db.commit()
    upsert_fts(
        db,
        wiki_name=wiki_name,
        page_path=new_path,
        title=meta.title,
        body=body,
        tags=" ".join(meta.tags),
    )
    db.close()

    write_index(wiki_name)
    click.echo(f"✓ Renamed: {old_path} → {new_path}")


@main.command()
@click.argument("page_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def pin(page_path: str, wiki: str | None) -> None:
    """Pin a page so it always appears in context injection."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    pages_dir = get_pages_dir(wiki_name)
    page_file = _safe_page_file(pages_dir, page_path)
    if not page_file.exists():
        click.echo(f"Page not found: {page_path}", err=True)
        sys.exit(1)

    meta, body = parse_page_file(page_file)
    if meta.pinned:
        click.echo(f"Already pinned: {page_path}")
        return
    meta.pinned = True
    page_file.write_text(render_page(meta, body))
    click.echo(f"✓ Pinned: {page_path}")


@main.command()
@click.argument("page_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def unpin(page_path: str, wiki: str | None) -> None:
    """Unpin a page from always-on context injection."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    pages_dir = get_pages_dir(wiki_name)
    page_file = _safe_page_file(pages_dir, page_path)
    if not page_file.exists():
        click.echo(f"Page not found: {page_path}", err=True)
        sys.exit(1)

    meta, body = parse_page_file(page_file)
    if not meta.pinned:
        click.echo(f"Not pinned: {page_path}")
        return
    meta.pinned = False
    page_file.write_text(render_page(meta, body))
    click.echo(f"✓ Unpinned: {page_path}")


# ═══════════════════════════════════════════════════════════════
# SCHEMA
# ═══════════════════════════════════════════════════════════════


@main.group()
def schema() -> None:
    """Manage wiki schema (WIKI.md, page types, worker prompts)."""
    pass


@schema.command(name="edit")
@click.argument("wiki_name")
def schema_edit(wiki_name: str) -> None:
    """Open WIKI.md schema definition in $EDITOR.

    WIKI.md defines the page types, their descriptions, and maintenance rules
    for the wiki. Editing it lets you customize what the agent writes and how
    the worker maintains the wiki over time.
    """
    wiki_dir = get_wiki_dir(wiki_name)
    wiki_md = wiki_dir / "WIKI.md"
    if not wiki_md.exists():
        click.echo(f"WIKI.md not found for: {wiki_name}", err=True)
        sys.exit(1)
    editor = os.environ.get("EDITOR", "vim")
    os.execvp(editor, [editor, str(wiki_md)])


@schema.command(name="add-type")
@click.argument("wiki_name")
@click.option("--name", "type_name", required=True, help="Name for the new page type")
def schema_add_type(wiki_name: str, type_name: str) -> None:
    """Add a new page type to the wiki schema.

    Creates a page-type template file that the agent uses as a starting point
    when writing pages of this type. Edit the generated template to define the
    expected structure and frontmatter fields for the new type.
    """
    wiki_dir = get_wiki_dir(wiki_name)
    pt_dir = wiki_dir / "page-types"
    pt_dir.mkdir(exist_ok=True)
    template = pt_dir / f"{type_name}.md"
    if template.exists():
        click.echo(f"Page type already exists: {type_name}")
        return
    template.write_text(
        f'---\ntype: {type_name}\ntitle: ""\nstatus: current\ntags: []\n---\n\n'
        f"## Description\n[What this {type_name} covers.]\n"
    )
    click.echo(f"✓ Created page type: {type_name}")
    click.echo(f"  Edit template: {template}")


@schema.command(name="edit-prompt")
@click.argument("wiki_name")
@click.option(
    "--prompt", "prompt_name", required=True, help="Prompt name (e.g. ingest-initial, update-stale)"
)
def schema_edit_prompt(wiki_name: str, prompt_name: str) -> None:
    """Open a worker prompt in $EDITOR.

    Worker prompts are the instructions sent to Claude Code headless when the
    background worker processes a spool job. Available prompts: ingest-initial,
    ingest-session, ingest-source, update-stale, lint, refine-schema.
    """
    wiki_dir = get_wiki_dir(wiki_name)
    prompt_file = wiki_dir / "worker-prompts" / f"{prompt_name}.md"
    if not prompt_file.exists():
        click.echo(f"Prompt not found: {prompt_name}", err=True)
        sys.exit(1)
    editor = os.environ.get("EDITOR", "vim")
    os.execvp(editor, [editor, str(prompt_file)])


# ═══════════════════════════════════════════════════════════════
# GRAPH
# ═══════════════════════════════════════════════════════════════


@main.group()
def graph() -> None:
    """Inspect the behavioral graph (access patterns, weights, paths)."""
    pass


@graph.command(name="stats")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def graph_stats(wiki: str | None, as_json: bool) -> None:
    """Show node/edge/path counts and strongest paths."""
    from .graph import get_graph_stats

    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    stats = get_graph_stats(wiki_name)
    if as_json:
        click.echo(json.dumps(stats, indent=2))
        return

    click.echo(f"\nGraph stats for '{wiki_name}':")
    click.echo(f"  Nodes with weights: {stats['nodes']}")
    click.echo(f"  Co-access edges:    {stats['co_access_edges']}")
    click.echo(f"  Sequential edges:   {stats['sequential_edges']}")
    click.echo(f"  Myelinated paths:   {stats['paths']}")
    click.echo("")


@graph.command(name="show")
@click.argument("page")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def graph_show(page: str, wiki: str | None, as_json: bool) -> None:
    """Show weights and connections for a specific page."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)

    db = get_db()
    row = db.execute(
        "SELECT * FROM node_weights WHERE wiki_name = ? AND page = ?", (wiki_name, page)
    ).fetchone()

    co_edges = db.execute(
        """SELECT page_b, weight, session_count FROM co_access_edges
           WHERE wiki_a = ? AND page_a = ? ORDER BY weight DESC LIMIT 5""",
        (wiki_name, page),
    ).fetchall()

    seq_edges = db.execute(
        """SELECT to_page, weight, traversal_count FROM sequential_edges
           WHERE from_wiki = ? AND from_page = ? ORDER BY weight DESC LIMIT 5""",
        (wiki_name, page),
    ).fetchall()
    db.close()

    if not row:
        click.echo(f"No graph data for: {page}")
        return

    data = {
        "page": page,
        "composite": row["composite_weight"],
        "structural": row["structural_weight"],
        "access": row["access_weight"],
        "recency": row["recency_weight"],
        "access_count": row["access_count"],
        "co_access": [dict(e) for e in co_edges],
        "sequential": [dict(e) for e in seq_edges],
    }

    if as_json:
        click.echo(json.dumps(data, indent=2))
        return

    click.echo(f"\n{page}")
    click.echo(
        f"  composite: {row['composite_weight']:.3f}  "
        f"(structural: {row['structural_weight']:.3f}, "
        f"access: {row['access_weight']:.3f}, "
        f"recency: {row['recency_weight']:.3f})"
    )
    click.echo(f"  access count: {row['access_count']}")
    if co_edges:
        click.echo("  Co-accessed with:")
        for e in co_edges:
            click.echo(f"    {e['page_b']:<50} w={e['weight']:.3f}")
    if seq_edges:
        click.echo("  Often leads to:")
        for e in seq_edges:
            click.echo(f"    {e['to_page']:<50} w={e['weight']:.3f}")


@graph.command(name="decay")
@click.option("--wiki", default=None, help="Wiki name to decay (default: all wikis)")
def graph_decay(wiki: str | None) -> None:
    """Apply time-decay to behavioral graph weights.

    Reduces weights for pages not recently accessed so the most relevant
    knowledge rises to the top over time. Run periodically or after a
    long break to re-calibrate weights.
    """
    from .graph import apply_decay

    config = load_config()
    half_life = config.half_life_days

    wikis_to_decay = [wiki] if wiki else [w.name for w in config.wikis if w.enabled]
    if not wikis_to_decay:
        click.echo("No wikis configured. Run: agentwiki init", err=True)
        sys.exit(1)

    for wiki_name in wikis_to_decay:
        apply_decay(wiki_name, half_life)
        click.echo(f"✓ Decay applied: {wiki_name}  (half-life={half_life}d)")


# ═══════════════════════════════════════════════════════════════
# WORKER
# ═══════════════════════════════════════════════════════════════


@main.group()
def worker() -> None:
    """Manage the background worker."""
    pass


@worker.command(name="status")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def worker_status(as_json: bool) -> None:
    """Show worker status: running, last run, queue depth."""
    lock_file = get_worker_dir() / "worker.lock"
    is_running = _is_worker_running(lock_file)
    spool_count = len(list(get_spool_dir().glob("*.json"))) if get_spool_dir().exists() else 0
    log_file = get_worker_dir() / "worker.log"
    last_run = None
    if log_file.exists():
        import re

        content = log_file.read_text()
        dates = re.findall(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", content)
        if dates:
            last_run = dates[-1]

    data = {"running": is_running, "spool_items": spool_count, "last_run": last_run}
    if as_json:
        click.echo(json.dumps(data, indent=2))
        return

    status_str = "running" if is_running else "idle"
    click.echo(f"Worker: {status_str}")
    click.echo(f"  Spool queue: {spool_count} item(s)")
    click.echo(f"  Last run:    {last_run or 'never'}")


@worker.command(name="run")
def worker_run() -> None:
    """Manually trigger the worker (runs in foreground)."""
    from .worker import run_worker

    click.echo("Running worker...")
    run_worker()
    click.echo("Worker done.")


@worker.command(name="log")
@click.option("--tail", default=20, help="Number of lines to show")
def worker_log(tail: int) -> None:
    """Show recent worker activity."""
    log_file = get_worker_dir() / "worker.log"
    if not log_file.exists():
        click.echo("No worker log found.")
        return
    lines = log_file.read_text().splitlines()
    for line in lines[-tail:]:
        click.echo(line)


@worker.command(name="dead-letters")
@click.option(
    "--show",
    "show_item",
    default=None,
    metavar="FILE",
    help="Print the full payload of a dead-letter file",
)
@click.option(
    "--clear", is_flag=True, default=False, help="Delete ALL dead-letter files (after review)"
)
def worker_dead_letters(show_item: str | None, clear: bool) -> None:
    """Inspect failed spool jobs in the dead-letter queue.

    Failed jobs land in ~/.agentwiki/spool/dead-letter/ with a .json payload.
    Use --show <filename> to read the full payload, or --clear to purge all.
    """
    dead_letter_dir = get_spool_dir() / "dead-letter"
    if not dead_letter_dir.exists() or not list(dead_letter_dir.glob("*.json")):
        click.echo("Dead-letter queue is empty.")
        return

    if show_item:
        target = dead_letter_dir / show_item
        if not target.exists():
            click.echo(f"File not found: {target}", err=True)
            sys.exit(1)
        click.echo(target.read_text())
        return

    if clear:
        files = list(dead_letter_dir.glob("*.json"))
        for f in files:
            f.unlink()
        click.echo(f"Cleared {len(files)} dead-letter file(s).")
        return

    # Default: list all dead-letter files
    files = sorted(dead_letter_dir.glob("*.json"))
    click.echo(f"Dead-letter queue: {len(files)} failed job(s)\n")
    for f in files:
        try:
            payload = json.loads(f.read_text())
            op = payload.get("operation", "?")
            wiki = payload.get("wiki_name", "?")
            ts = payload.get("timestamp", "?")
            click.echo(f"  {f.name}  [{op}] wiki={wiki}  at={ts}")
        except Exception:
            click.echo(f"  {f.name}  (unreadable payload)")
    click.echo("\nUse --show <filename> to inspect, --clear to purge all.")


# ═══════════════════════════════════════════════════════════════
# DIAGNOSTICS
# ═══════════════════════════════════════════════════════════════


@main.command()
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON")
def doctor(as_json: bool) -> None:
    """Verify installation health: SQLite, git, hooks, permissions."""
    checks = []

    # Check ~/.agentwiki/ exists
    checks.append(
        {
            "check": "agentwiki_dir",
            "ok": AGENTWIKI_DIR.exists(),
            "detail": str(AGENTWIKI_DIR),
        }
    )

    # Check git repo
    git_ok = (AGENTWIKI_DIR / ".git").exists()
    checks.append({"check": "internal_git", "ok": git_ok, "detail": str(AGENTWIKI_DIR / ".git")})

    # Check SQLite (access.db)
    try:
        db = get_db()
        db.close()
        sqlite_ok = True
        sqlite_detail = "OK"
    except Exception as e:
        sqlite_ok = False
        sqlite_detail = str(e)
    checks.append({"check": "sqlite", "ok": sqlite_ok, "detail": sqlite_detail})

    # Check Claude Code binary
    import shutil

    claude_bin = shutil.which("claude")
    checks.append(
        {
            "check": "claude_binary",
            "ok": claude_bin is not None,
            "detail": claude_bin or "Not found in PATH",
        }
    )

    # Check hook script
    hook_script = get_bin_dir() / "agentwiki-hook.sh"
    checks.append(
        {
            "check": "hook_script",
            "ok": hook_script.exists() and os.access(hook_script, os.X_OK),
            "detail": str(hook_script),
        }
    )

    # Check config
    config = load_config()
    checks.append(
        {
            "check": "config",
            "ok": True,
            "detail": f"{len(config.wikis)} wiki(s) configured",
        }
    )
    checks.append(
        {
            "check": "context_settings",
            "ok": True,
            "detail": (
                f"token_budget={config.token_budget}, "
                f"max_pages={config.max_pages_in_context}, "
                f"cold_start_min={config.cold_start_min_pages}p/{config.cold_start_min_events}e"
            ),
        }
    )

    # Check hooks actually present in settings.json (not just config flag)
    from .init_cmd import CLAUDE_SETTINGS_PATHS

    hooks_ok = False
    hooks_detail = "hooks not found in settings.json — run 'agentwiki hooks install'"
    for sp in CLAUDE_SETTINGS_PATHS:
        if sp.exists():
            try:
                sdata = json.loads(sp.read_text())
                session_start_hooks = sdata.get("hooks", {}).get("SessionStart", [])
                stop_hooks = sdata.get("hooks", {}).get("Stop", [])

                def _has_agentwiki(entries: list) -> bool:
                    for e in entries:
                        if not isinstance(e, dict):
                            continue
                        # New nested schema
                        for h in e.get("hooks", []) or []:
                            if isinstance(h, dict) and "agentwiki" in h.get("command", ""):
                                return True
                        # Legacy flat schema
                        if "agentwiki" in e.get("command", ""):
                            return True
                    return False

                has_start = _has_agentwiki(session_start_hooks)
                has_stop = _has_agentwiki(stop_hooks)
                if has_start and has_stop:
                    hooks_ok = True
                    hooks_detail = f"SessionStart + Stop hooks installed ({sp.name})"
                    break
                elif has_start or has_stop:
                    hooks_detail = f"Partial hooks in {sp.name} — run 'agentwiki hooks install'"
            except (json.JSONDecodeError, OSError):
                pass
    checks.append({"check": "hooks_installed", "ok": hooks_ok, "detail": hooks_detail})

    # Check cron registered
    checks.append(
        {
            "check": "cron_registered",
            "ok": config.cron_registered,
            "detail": "cron job registered" if config.cron_registered else "run 'agentwiki init'",
        }
    )

    # Check weights.json freshness (should be < 25 hours old)
    import time as _time

    weights_path = get_graph_dir() / "weights.json"
    if weights_path.exists():
        age_hours = (_time.time() - weights_path.stat().st_mtime) / 3600
        weights_fresh = age_hours < 25
        weights_detail = (
            f"Last generated {age_hours:.1f}h ago"
            if weights_fresh
            else f"Stale ({age_hours:.1f}h old) — run: agentwiki worker run"
        )
    else:
        weights_fresh = len(config.wikis) == 0  # OK if no wikis configured yet
        weights_detail = (
            "Not generated yet — run: agentwiki ingest" if config.wikis else "No wikis configured"
        )
    checks.append({"check": "weights_json", "ok": weights_fresh, "detail": weights_detail})

    # Check spool dead-letters
    dead_letter_dir = get_spool_dir() / "dead-letter"
    dead_count = len(list(dead_letter_dir.glob("*.json"))) if dead_letter_dir.exists() else 0
    checks.append(
        {
            "check": "spool_dead_letters",
            "ok": dead_count == 0,
            "detail": f"{dead_count} failed item(s) in dead-letter queue"
            if dead_count > 0
            else "None",
        }
    )

    if as_json:
        all_ok_json = all(c["ok"] for c in checks)
        click.echo(
            json.dumps(
                {
                    "status": "healthy" if all_ok_json else "degraded",
                    "checks": checks,
                },
                indent=2,
            )
        )
        return

    all_ok = all(c["ok"] for c in checks)
    for c in checks:
        icon = "✓" if c["ok"] else "✗"
        click.echo(f"  {icon} {c['check']:<25} {c['detail']}")

    click.echo("")
    if all_ok:
        click.echo("✓ All checks passed.")
    else:
        failed = [str(c["check"]) for c in checks if not c["ok"]]
        click.echo(f"✗ {len(failed)} check(s) failed: {', '.join(failed)}")
        sys.exit(1)


@main.command(name="log")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
@click.option("--tail", default=10, help="Number of recent entries to show")
def log_cmd(wiki: str | None, tail: int) -> None:
    """Show wiki activity log."""
    from .index import read_log_tail

    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)
    content = read_log_tail(wiki_name, n=tail)
    click.echo(content or "(empty log)")


@main.command(name="git")
@click.argument("args", nargs=-1)
def git_cmd(args: tuple) -> None:
    """Run git commands against the internal ~/.agentwiki/ repo."""
    cmd = ["git", "-C", str(AGENTWIKI_DIR)] + list(args)
    result = subprocess.run(cmd)
    sys.exit(result.returncode)


# ═══════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════


def _default_wiki(config: Config) -> str | None:
    """Return the first enabled wiki name, or None."""
    for w in config.wikis:
        if w.enabled:
            return w.name
    return None


def _safe_page_file(pages_dir: Path, page_path: str) -> Path:
    """Resolve page path and verify it stays within pages_dir (path traversal guard)."""
    page_file = (pages_dir / page_path).resolve()
    if not str(page_file).startswith(str(pages_dir.resolve()) + os.sep):
        click.echo(f"Invalid page path (outside wiki): {page_path}", err=True)
        sys.exit(1)
    return page_file


def _parse_or_fail(content: str):
    """Parse page content or sys.exit(1) with a helpful message."""
    from .frontmatter import parse_page

    meta, body = parse_page(content)
    return meta, body


def _is_worker_running(lock_file: Path) -> bool:
    """Check if worker is running by trying the lock."""
    import fcntl

    if not lock_file.exists():
        return False
    try:
        fd = os.open(str(lock_file), os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
        return False
    except (IOError, OSError):
        return True


def _update_backlinks(wiki_name: str, old_path: str, new_path: str) -> None:
    """Update all pages that reference old_path to use new_path."""
    pages_dir = get_pages_dir(wiki_name)
    for md_file in pages_dir.rglob("*.md"):
        try:
            meta, body = parse_page_file(md_file)
            changed = False
            if old_path in meta.related:
                meta.related = [new_path if r == old_path else r for r in meta.related]
                changed = True
            if changed:
                from .frontmatter import render_page

                md_file.write_text(render_page(meta, body))
        except Exception:
            pass


def _kick_worker_bg() -> None:
    """Start the background worker process (non-blocking)."""
    python = sys.executable
    subprocess.Popen(
        [python, "-m", "agentwiki.worker"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
