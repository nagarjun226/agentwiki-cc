#!/usr/bin/env bash
# AgentWiki-CC Setup Script
#
# Installs AgentWiki and registers Claude Code hooks. Zero-infrastructure:
# no Docker, no server. Everything stores locally under ~/.nativeagents/.
#
# Usage:
#   bash setup.sh                  # interactive wiki setup
#   bash setup.sh --non-interactive  # create blank wiki, skip interview

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"
NATIVEAGENTS_HOME="${NATIVEAGENTS_HOME:-$HOME/.nativeagents}"
AGENTWIKI_HOME="${AGENTWIKI_HOME:-$NATIVEAGENTS_HOME/plugins/agentwiki}"
STABLE_BIN_DIR="$AGENTWIKI_HOME/bin"
CLAUDE_SETTINGS="$HOME/.claude/settings.json"

NON_INTERACTIVE=0
for arg in "$@"; do
    case "$arg" in
        --non-interactive) NON_INTERACTIVE=1 ;;
    esac
done

echo "=== AgentWiki-CC Setup ==="
echo ""

# Step 0: Python version check
if command -v python3 &>/dev/null; then
    PY_VERSION=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>/dev/null || echo "0.0")
    PY_MAJOR=$(echo "$PY_VERSION" | cut -d. -f1)
    PY_MINOR=$(echo "$PY_VERSION" | cut -d. -f2)
    if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 11 ]; }; then
        echo "  ERROR: Python $PY_VERSION found, but AgentWiki requires Python 3.11+."
        echo "  Please upgrade Python: https://www.python.org/downloads/"
        exit 1
    fi
    echo "  Python $PY_VERSION detected ✓"
fi

# Step 0b: Verify Claude Code is present
if ! command -v claude &>/dev/null && [ ! -d "$HOME/.claude" ]; then
    echo ""
    echo "  WARNING: Claude Code does not appear to be installed."
    echo "  AgentWiki injects knowledge via Claude Code hooks — it requires Claude Code to function."
    echo "  Install Claude Code: https://claude.ai/code"
    echo "  Continuing setup (hooks will activate once Claude Code is installed)."
    echo ""
fi

# Step 1: Install package
echo "[1/3] Installing agentwiki..."

if command -v uv &>/dev/null; then
    if [ ! -d "$VENV_DIR" ]; then
        uv venv "$VENV_DIR" --quiet
    fi
    # shellcheck disable=SC1091
    source "$VENV_DIR/bin/activate"
    uv pip install --quiet "git+https://github.com/nativeagents/nativeagents-sdk-py.git@main"
    uv pip install -e "$SCRIPT_DIR" --quiet
elif command -v python3 &>/dev/null; then
    if [ ! -d "$VENV_DIR" ]; then
        python3 -m venv "$VENV_DIR"
    fi
    source "$VENV_DIR/bin/activate"
    python3 -m pip install --quiet "git+https://github.com/nativeagents/nativeagents-sdk-py.git@main"
    python3 -m pip install -e "$SCRIPT_DIR" --quiet
else
    echo "  ERROR: Neither uv nor python3 found. Please install Python 3.11+."
    exit 1
fi
echo "  Installed into $VENV_DIR ✓"

# Step 2: Create stable bin dir and symlink Python interpreter
mkdir -p "$STABLE_BIN_DIR"
ln -sf "$VENV_DIR/bin/python3" "$STABLE_BIN_DIR/python3"
echo "  Stable bin:     $STABLE_BIN_DIR ✓"

# Add $STABLE_BIN_DIR to PATH in shell rc so `agentwiki` works everywhere
SHELL_RC=""
if [ -f "$HOME/.zshrc" ]; then
    SHELL_RC="$HOME/.zshrc"
elif [ -f "$HOME/.bashrc" ]; then
    SHELL_RC="$HOME/.bashrc"
elif [ -f "$HOME/.bash_profile" ]; then
    SHELL_RC="$HOME/.bash_profile"
fi

_PATH_MARKER="nativeagents/plugins/agentwiki/bin"
SHELL_RC_UPDATED=""
if [ -n "$SHELL_RC" ]; then
    if ! grep -q "$_PATH_MARKER" "$SHELL_RC" 2>/dev/null; then
        printf '\n# AgentWiki CLI\nexport PATH="%s:$PATH"\n' "$STABLE_BIN_DIR" >> "$SHELL_RC"
        echo "  PATH updated:   added $STABLE_BIN_DIR to $SHELL_RC"
        SHELL_RC_UPDATED="$SHELL_RC"
    else
        echo "  PATH:           $STABLE_BIN_DIR already in $SHELL_RC ✓"
    fi
else
    echo "  NOTE: Could not detect shell rc — add manually:"
    echo "    export PATH=\"$STABLE_BIN_DIR:\$PATH\""
fi

# Write CLI wrapper to stable bin
CLI_WRAPPER="$STABLE_BIN_DIR/agentwiki"
if [ ! -f "$CLI_WRAPPER" ]; then
    cat > "$CLI_WRAPPER" << 'WRAPPER_EOF'
#!/usr/bin/env bash
# AgentWiki CLI wrapper — resolves venv Python from installation.json.
_REG="$HOME/.nativeagents/plugins/agentwiki/installation.json"
_read_field() {
    local file="$1" field="$2"
    if command -v jq &>/dev/null; then
        jq -r ".$field // \"\"" "$file" 2>/dev/null && return
    fi
    if command -v python3 &>/dev/null; then
        python3 -c "import json; print(json.load(open('$file')).get('$field',''))" 2>/dev/null && return
    fi
    grep -o "\"${field}\"[[:space:]]*:[[:space:]]*\"[^\"]*\"" "$file" 2>/dev/null \
        | head -1 | sed "s/.*\"${field}\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/" && return
    echo ""
}
if [ -f "$_REG" ]; then
    _PROJ=$(_read_field "$_REG" "project_dir")
    _PY="$_PROJ/.venv/bin/python3"
    if [ -x "$_PY" ]; then
        exec "$_PY" -m agentwiki.cli "$@"
    fi
fi
# Fallback to stable Python symlink
_STABLE_PY="$(dirname "$0")/python3"
if [ -x "$_STABLE_PY" ]; then
    exec "$_STABLE_PY" -m agentwiki.cli "$@"
fi
echo "agentwiki: installation not found. Run 'bash setup.sh' to reinstall." >&2
exit 1
WRAPPER_EOF
    chmod +x "$CLI_WRAPPER"
fi
echo "  CLI wrapper:    $CLI_WRAPPER ✓"

# Step 3: Init wiki + register hooks
echo "[2/3] Initialising wiki and registering hooks..."

CLI="$VENV_DIR/bin/agentwiki"
if [ "$NON_INTERACTIVE" -eq 1 ]; then
    "$CLI" init --non-interactive 2>/dev/null || true
else
    "$CLI" init 2>/dev/null || true
fi

"$CLI" hooks install || {
    echo "  WARNING: Hook registration failed — you can retry with: agentwiki hooks install"
}

# Step 4: Health check
echo "[3/3] Running health check..."
"$CLI" status 2>/dev/null || true

echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║              AgentWiki-CC Setup Complete ✓                  ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""
if [ -n "$SHELL_RC_UPDATED" ]; then
    echo "  1. Reload your shell:"
    echo "       source $SHELL_RC_UPDATED"
    echo ""
fi
echo "  2. Restart Claude Code so the hooks take effect."
echo ""
echo "  3. Start using AgentWiki:"
echo "       agentwiki list                — list wiki pages"
echo "       agentwiki update <page-path>  — add or update a page"
echo "       agentwiki context             — preview what gets injected"
echo "       agentwiki status              — health check"
echo ""
echo "Storage: $AGENTWIKI_HOME"
