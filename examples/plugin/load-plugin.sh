#!/usr/bin/env bash
# Load verification-gate as a session-only Claude Code plugin.
#
# This script changes nothing on disk. It:
#   1. resolves the plugin root from its own location,
#   2. puts the repository virtualenv on PATH so the MCP server can find
#      `verification-gate`,
#   3. starts Claude Code with `--plugin-dir` for this session only.
#
# Usage:
#   ./examples/plugin/load-plugin.sh [any arguments for claude]
#
# Run it from the project you want Claude Code to work in, not from this
# repository, unless you want this repository to be the project.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
PLUGIN_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
VENV_BIN="$PLUGIN_ROOT/.venv/bin"

if [ ! -x "$VENV_BIN/verification-gate" ]; then
    printf '%s\n' \
        "verification-gate is not installed in $VENV_BIN." \
        "Run:" \
        "  cd \"$PLUGIN_ROOT\"" \
        "  python3 -m venv .venv" \
        "  .venv/bin/python -m pip install -e '.[dev]'" \
        >&2
    exit 1
fi

if ! command -v claude >/dev/null 2>&1; then
    printf '%s\n' \
        "The claude CLI is not on PATH. Install Claude Code first:" \
        "  https://code.claude.com/docs/en/setup" \
        >&2
    exit 1
fi

PATH="$VENV_BIN:$PATH"
export PATH

exec claude --plugin-dir "$PLUGIN_ROOT" "$@"
