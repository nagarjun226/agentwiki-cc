"""agentwiki init — interactive setup for a new wiki.

Creates ~/.nativeagents/plugins/agentwiki/ structure, copies template, registers hooks, queues ingest.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import click

from .config import (
    AGENTWIKI_DIR,
    WikiConfig,
    WikiSource,
    get_bin_dir,
    get_graph_dir,
    get_spool_dir,
    get_wiki_dir,
    get_worker_dir,
    load_config,
    save_config,
)
from .spool import write_spool

WIKI_TYPES = {
    "1": ("codebase", "code architecture, patterns, decisions, gotchas"),
    "2": ("product", "features, specs, roadmap, product decisions"),
    "3": ("customer", "personas, pain points, feature requests"),
    "4": ("team", "norms, ceremonies, working agreements"),
    "5": ("directory", "people, teams, expertise maps"),
}

TEMPLATE_VERSION = {
    "codebase": "codebase-v1",
    "product": "generic-v1",
    "customer": "generic-v1",
    "team": "generic-v1",
    "directory": "generic-v1",
}

# Path to bundled templates inside the package
TEMPLATES_SRC = Path(__file__).parent / "templates"

CLAUDE_SETTINGS_PATHS = [
    Path("~/.claude/settings.json").expanduser(),
    Path("~/.config/claude/settings.json").expanduser(),
]

SKILLS_DEST = Path("~/.claude/commands").expanduser()


def run_init(
    non_interactive: bool = False,
    wiki_type_name: str | None = None,
    wiki_name: str | None = None,
    source_path: str | None = None,
) -> None:
    """Main init flow."""
    click.echo("")

    # ── Step 1: Choose wiki type ──────────────────────────────────────────
    if wiki_type_name:
        wiki_type = wiki_type_name
    elif non_interactive:
        wiki_type = "codebase"
    else:
        click.echo("Wiki type:")
        for key, (name, desc) in WIKI_TYPES.items():
            click.echo(f"  {key}. {name:<12} — {desc}")
        click.echo("")
        choice = click.prompt("> ", default="1").strip()
        if choice in WIKI_TYPES:
            wiki_type, _ = WIKI_TYPES[choice]
        elif choice in {v[0] for v in WIKI_TYPES.values()}:
            wiki_type = choice
        else:
            click.echo("Invalid choice. Using 'codebase'.")
            wiki_type = "codebase"

    template_version = TEMPLATE_VERSION.get(wiki_type, "codebase-v1")

    # ── Step 2: Wiki name ─────────────────────────────────────────────────
    cwd_name = Path.cwd().name
    default_name = f"{cwd_name}-{wiki_type}"
    import re as _re

    _VALID_NAME_RE = _re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

    if wiki_name:
        name = wiki_name
    elif non_interactive:
        name = default_name
    else:
        while True:
            name = click.prompt(f"Wiki name [{default_name}]", default=default_name).strip()
            if _VALID_NAME_RE.match(name):
                break
            click.echo(
                "  Wiki name must be lowercase alphanumeric, hyphens, or underscores "
                "(no spaces). Example: my-project"
            )

    # Normalize: lowercase, replace spaces with hyphens
    name = name.lower().replace(" ", "-")
    if not _VALID_NAME_RE.match(name):
        click.echo(
            f"Invalid wiki name: '{name}'. Use lowercase letters, numbers, hyphens, underscores.",
            err=True,
        )
        return

    # Check for existing wiki
    config = load_config()
    if any(w.name == name for w in config.wikis):
        click.echo(f"Wiki '{name}' already exists. Use 'agentwiki status' to check it.")
        return

    # ── Step 3: Source directory ──────────────────────────────────────────
    if source_path:
        src = Path(source_path).expanduser().resolve()
    elif non_interactive:
        src = Path.cwd()
    else:
        src_input = click.prompt(
            f"Source directory [{Path.cwd()}]", default=str(Path.cwd())
        ).strip()
        src = Path(src_input).expanduser().resolve()

    if not src.exists():
        click.echo(f"Warning: source directory does not exist: {src}")
    else:
        is_git = (src / ".git").exists()
        if is_git:
            click.echo(f"  Git repo detected at {src}. Change tracking: git-based.")

    # Allow additional sources
    sources = [WikiSource(path=str(src))]
    if not non_interactive:
        while click.confirm("Add another source?", default=False):
            extra = click.prompt("  Source directory").strip()
            sources.append(WikiSource(path=extra))

    # ── Step 4: Create directory structure ───────────────────────────────
    _create_agentwiki_dir()
    wiki_dir = _create_wiki_dir(name, wiki_type, template_version)
    click.echo(f"  Created {wiki_dir}")

    # ── Step 5: Register in config ────────────────────────────────────────
    wiki_cfg = WikiConfig(
        name=name,
        wiki_type=wiki_type,
        template_version=template_version,
        sources=sources,
        enabled=True,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    config.wikis.append(wiki_cfg)

    # ── Step 6: Register hooks ────────────────────────────────────────────
    if non_interactive or click.confirm("Register Claude Code hooks?", default=True):
        _register_hooks()
        config.hooks_registered = True
        click.echo("  Added SessionStart hook → agentwiki context")
        click.echo("  Added Stop hook → agentwiki session-end")

    # ── Step 7: Install skills ────────────────────────────────────────────
    _install_skills()
    click.echo("  Installed wiki skills to ~/.claude/commands/")

    save_config(config)
    click.echo(f"  Config saved to {AGENTWIKI_DIR / 'config.yaml'}")

    # ── Step 8: Setup cron (optional) ─────────────────────────────────────
    if not non_interactive and click.confirm("Set up background worker?", default=True):
        cron_ok = _setup_cron(name)
        if cron_ok:
            config.cron_registered = True
            save_config(config)
            click.echo("  Hourly source scan: scheduled")
            click.echo("  Nightly lint + decay: scheduled")
        else:
            click.echo(
                "  Warning: could not schedule background worker automatically.\n"
                "  Run manually: agentwiki worker run\n"
                "  Or add to crontab: 0 * * * * agentwiki ingest",
                err=True,
            )

    # ── Step 9: Initial ingest ────────────────────────────────────────────
    do_ingest = non_interactive or click.confirm("Run initial ingest now?", default=True)
    if do_ingest:
        write_spool(
            "ingest-initial",
            name,
            {
                "sources": [s.path for s in sources],
            },
        )
        _kick_worker()
        click.echo("  Background worker launched. Check progress: agentwiki status")

    click.echo("")
    click.echo(f"✓ Wiki '{name}' created. Try:")
    click.echo("    agentwiki status")
    click.echo("    agentwiki list")
    click.echo("    agentwiki context")


def _create_agentwiki_dir() -> None:
    """Create ~/.nativeagents/plugins/agentwiki/ and initialize internal git if first time."""
    AGENTWIKI_DIR.mkdir(parents=True, exist_ok=True)
    get_spool_dir().mkdir(exist_ok=True)
    get_graph_dir().mkdir(exist_ok=True)
    get_worker_dir().mkdir(exist_ok=True)
    get_bin_dir().mkdir(exist_ok=True)
    (AGENTWIKI_DIR / "wikis").mkdir(exist_ok=True)

    # Initialize internal git repo if not already done
    if not (AGENTWIKI_DIR / ".git").exists():
        subprocess.run(["git", "init", str(AGENTWIKI_DIR)], capture_output=True)
        subprocess.run(
            ["git", "-C", str(AGENTWIKI_DIR), "config", "user.email", "agentwiki@local"],
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(AGENTWIKI_DIR), "config", "user.name", "AgentWiki"],
            capture_output=True,
        )
        # Initial commit
        (AGENTWIKI_DIR / ".gitignore").write_text("worker/worker.lock\nspool/*.tmp\n")
        subprocess.run(["git", "-C", str(AGENTWIKI_DIR), "add", "-A"], capture_output=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(AGENTWIKI_DIR),
                "commit",
                "-m",
                "init: create ~/.nativeagents/plugins/agentwiki/",
                "--author",
                "AgentWiki <agentwiki@local>",
            ],
            capture_output=True,
        )

    # Create hook script using the full path to the agentwiki binary so it
    # works regardless of how Claude Code's shell resolves PATH.
    agentwiki_bin = shutil.which("agentwiki") or "agentwiki"
    hook_script = get_bin_dir() / "agentwiki-hook.sh"
    hook_script.write_text(
        "#!/bin/bash\n"
        "# AgentWiki-CC hook script — always exits 0, never blocks Claude Code\n"
        f'"{agentwiki_bin}" "$@" 2>/dev/null || true\n'
    )
    hook_script.chmod(0o755)


def _create_wiki_dir(name: str, wiki_type: str, template_version: str) -> Path:
    """Copy the selected template into ~/.nativeagents/plugins/agentwiki/wikis/<name>/."""
    wiki_dir = get_wiki_dir(name)
    wiki_dir.mkdir(parents=True, exist_ok=True)

    # Copy template files
    tmpl_src = TEMPLATES_SRC / template_version
    if tmpl_src.exists():
        for item in tmpl_src.rglob("*"):
            dest = wiki_dir / item.relative_to(tmpl_src)
            if item.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                shutil.copy2(item, dest)
    else:
        # Fallback: create minimal structure
        _create_minimal_wiki_structure(wiki_dir, name, wiki_type)

    # Create pages directory with subdirs appropriate to the template
    (wiki_dir / "pages").mkdir(exist_ok=True)
    if template_version.startswith("codebase"):
        subdirs = ["modules", "patterns", "invariants", "decisions", "gotchas", "runbooks"]
    else:
        subdirs = ["concepts", "how-to", "reference", "decisions", "gotchas"]
    for page_type in subdirs:
        (wiki_dir / "pages" / page_type).mkdir(exist_ok=True)

    if not (wiki_dir / "index.md").exists():
        (wiki_dir / "index.md").write_text(
            f"# Index — {name}\n\n*(no pages yet — ingest in progress)*\n"
        )

    if not (wiki_dir / "log.md").exists():
        (wiki_dir / "log.md").write_text(f"# Log — {name}\n")

    return wiki_dir


def _create_minimal_wiki_structure(wiki_dir: Path, name: str, wiki_type: str) -> None:
    """Create minimal files when template isn't found."""
    wiki_dir.mkdir(parents=True, exist_ok=True)
    (wiki_dir / "WIKI.md").write_text(f"# {name} Wiki Schema\n\nType: {wiki_type}\n")
    (wiki_dir / "lint-rules.yaml").write_text("rules:\n  staleness:\n    enabled: true\n")
    (wiki_dir / "context-format.md").write_text("# Context Format\nDefault format.\n")
    wp = wiki_dir / "worker-prompts"
    wp.mkdir(exist_ok=True)
    for prompt in [
        "ingest-initial",
        "ingest-source",
        "ingest-session",
        "update-stale",
        "lint",
        "refine-schema",
    ]:
        (wp / f"{prompt}.md").write_text(f"# {prompt}\n\n{{{{wiki_name}}}}\n{{{{wiki_dir}}}}\n")


def _register_hooks() -> None:
    """Add agentwiki hooks to Claude Code's settings.json."""
    # Use expanded absolute path — Claude Code does NOT expand ~ in hook commands
    hook_script = str(get_bin_dir() / "agentwiki-hook.sh")
    hook_cmd_ctx = f"{hook_script} context"
    hook_cmd_stop = f"{hook_script} session-end $SESSION_ID"

    def _entry(cmd: str) -> dict[str, Any]:
        return {"hooks": [{"type": "command", "command": cmd, "timeout": 5000}]}

    def _has_cmd(entries: list[Any], cmd: str) -> bool:
        for e in entries:
            if not isinstance(e, dict):
                continue
            for h in e.get("hooks", []) or []:
                if isinstance(h, dict) and h.get("command") == cmd:
                    return True
        return False

    for settings_path in CLAUDE_SETTINGS_PATHS:
        if settings_path.exists():
            try:
                data = json.loads(settings_path.read_text())
            except (json.JSONDecodeError, OSError):
                data = {}

            hooks = data.setdefault("hooks", {})

            # SessionStart
            ss_hooks = hooks.setdefault("SessionStart", [])
            if not _has_cmd(ss_hooks, hook_cmd_ctx):
                ss_hooks.append(_entry(hook_cmd_ctx))

            # Stop
            stop_hooks = hooks.setdefault("Stop", [])
            if not _has_cmd(stop_hooks, hook_cmd_stop):
                stop_hooks.append(_entry(hook_cmd_stop))

            settings_path.write_text(json.dumps(data, indent=2))
            return

    # No existing settings.json found — create at default location
    default = CLAUDE_SETTINGS_PATHS[0]
    default.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "hooks": {
            "SessionStart": [_entry(hook_cmd_ctx)],
            "Stop": [_entry(hook_cmd_stop)],
        }
    }
    default.write_text(json.dumps(data, indent=2))


def _install_skills() -> None:
    """Write skill files to ~/.claude/commands/ (generated from inline templates)."""
    SKILLS_DEST.mkdir(parents=True, exist_ok=True)

    skill_files = [
        ("wiki-query.md", _skill_wiki_query()),
        ("wiki-show.md", _skill_wiki_show()),
        ("wiki-list.md", _skill_wiki_list()),
        ("wiki-search.md", _skill_wiki_search()),
        ("wiki-update.md", _skill_wiki_update()),
        ("wiki-refine.md", _skill_wiki_refine()),
        ("wiki-design.md", _skill_wiki_design()),
    ]
    for filename, content in skill_files:
        dest = SKILLS_DEST / filename
        if not dest.exists():
            dest.write_text(content)


def _setup_cron(wiki_name: str) -> bool:
    """Set up hourly + nightly cron jobs. Returns True if scheduling succeeded."""
    agentwiki_bin = shutil.which("agentwiki") or "agentwiki"

    # Try launchd on macOS first
    if _setup_launchd(wiki_name, agentwiki_bin):
        return True
    # Fallback to crontab on Linux
    return _setup_crontab(wiki_name, agentwiki_bin)


def _setup_launchd(wiki_name: str, agentwiki_bin: str) -> bool:
    """Create launchd plists for macOS. Returns True if successful."""
    launch_agents = Path("~/Library/LaunchAgents").expanduser()
    if not launch_agents.exists():
        return False

    for label, interval, args in [
        ("com.agentwiki.hourly-scan", 3600, ["ingest"]),
        ("com.agentwiki.nightly-maintenance", 86400, ["lint", "--all"]),
    ]:
        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
    "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{label}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{agentwiki_bin}</string>
        {"".join(f"<string>{a}</string>" for a in args)}
    </array>
    <key>StartInterval</key>
    <integer>{interval}</integer>
    <key>RunAtLoad</key>
    <false/>
</dict>
</plist>
"""
        plist_path = launch_agents / f"{label}.plist"
        plist_path.write_text(plist)
        # Unload first if already registered (idempotent re-init)
        list_result = subprocess.run(["launchctl", "list", label], capture_output=True)
        if list_result.returncode == 0:
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
        subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True)

    return True


def _setup_crontab(wiki_name: str, agentwiki_bin: str) -> bool:
    """Add crontab entries on Linux. Returns True if entries were added."""
    try:
        existing = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        new_entries = f"0 * * * * {agentwiki_bin} ingest\n0 3 * * * {agentwiki_bin} lint --all\n"
        if new_entries not in existing:
            new_crontab = existing.rstrip() + "\n" + new_entries
            proc = subprocess.run(
                ["crontab", "-"], input=new_crontab, text=True, capture_output=True
            )
            return proc.returncode == 0
        return True  # already present
    except Exception:
        return False


def _kick_worker() -> None:
    """Start the background worker process."""
    import sys

    python = sys.executable
    subprocess.Popen(
        [python, "-m", "agentwiki.worker"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


# ---------------------------------------------------------------------------
# Skill file content (inline to avoid file distribution complexity)
# ---------------------------------------------------------------------------


def _skill_wiki_query() -> str:
    return """\
Search the wiki and return a synthesized answer with page references.
Usage: /wiki-query <question>

Run: `agentwiki query "$ARGUMENTS" --json`

Parse the JSON output and present:
1. A brief answer synthesized from the matched pages
2. The source pages with their paths and relevance scores
3. Suggest related pages if any are listed

If no results found, say so clearly and suggest `agentwiki list` to browse.
"""


def _skill_wiki_show() -> str:
    return """\
Show a wiki page.
Usage: /wiki-show <page-path>

Run: `agentwiki show $ARGUMENTS`

Display the output to the user. If the page has related pages listed in its
frontmatter, mention them as "Related pages" at the end. If the page is
marked stale, note this prominently.
"""


def _skill_wiki_list() -> str:
    return """\
List wiki pages, optionally filtered by type or wiki.
Usage: /wiki-list [--type <type>] [--wiki <name>]

Run: `agentwiki list $ARGUMENTS`

Display the results grouped by page type. Highlight any stale pages.
Mention the total count.
"""


def _skill_wiki_search() -> str:
    return """\
Full-text search across all wiki pages.
Usage: /wiki-search <term>

Run: `agentwiki search "$ARGUMENTS"`

Display matching pages with their titles and paths. If there are many results,
show the top 10 and mention the total.
"""


def _skill_wiki_update() -> str:
    return """\
Create or update a wiki page with new knowledge discovered in this session.
Usage: /wiki-update <page-path>

This is used when you discover something worth recording in the wiki —
a new pattern, a gotcha, a decision, or an update to existing knowledge.

Steps:
1. Write the page content to /tmp/wiki-update-<timestamp>.md following the
   template format from `agentwiki show WIKI.md`
2. Run: `agentwiki update $ARGUMENTS --content-file /tmp/wiki-update-<timestamp>.md`
3. Confirm the page was written with `agentwiki show $ARGUMENTS`

The page must include proper frontmatter (type, title, status, source_files).
"""


def _skill_wiki_refine() -> str:
    return """\
Review the wiki schema and propose improvements based on the actual codebase.
Usage: /wiki-refine [--wiki <name>]

Steps:
1. Run `agentwiki list --json` to see all pages and their types
2. Run `agentwiki lint` to see current issues
3. Read the WIKI.md schema: `agentwiki show WIKI.md`
4. Analyze the patterns in the wiki and the codebase
5. Propose specific schema improvements:
   - New page types that would be useful
   - Fields to add to existing frontmatter
   - Worker prompt improvements
   - Context format adjustments
6. Ask the user before making any changes
7. Apply approved changes with `agentwiki schema edit <wiki-name>`
"""


def _skill_wiki_design() -> str:
    return """\
Help the user design a custom wiki type from scratch.
Usage: /wiki-design <name>

Steps:
1. Ask the user: What knowledge are you trying to capture?
2. Ask: Who/what will be reading this wiki?
3. Ask: What are the main "objects" or concepts you want to track?
4. Propose a page type schema based on their answers
5. Show a sample page template
6. If approved, run `agentwiki init` interactively (choose "generic" template
   as the starting point, then customize)
7. Edit the WIKI.md schema: `agentwiki schema edit <wiki-name>`
8. Add custom page types: `agentwiki schema add-type <wiki-name> --name <type>`
"""
