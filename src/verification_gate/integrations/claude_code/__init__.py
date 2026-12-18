"""Official Claude Code hook integration (adapter + parsers).

Importable without the optional ``mcp`` extra installed.
"""

from .adapter import (
    DEFAULT_MODE,
    DEFAULT_STOP_BLOCK_CAP,
    EVENT_POST_TOOL_USE,
    EVENT_POST_TOOL_USE_FAILURE,
    EVENT_STOP,
    EVENT_SUBAGENT_STOP,
    MAX_STDIN_BYTES,
    MODE_ADVISORY,
    MODE_DISABLED,
    MODE_ENV,
    MODE_STRICT,
    MODES,
    HookDecision,
    run_hook,
)
from .parsing import (
    classify_command,
    has_truncation_marker,
    parse_git_push,
    parse_git_push_args,
    parse_test_counts,
    parse_test_counts_from_text,
)

__all__ = [
    "DEFAULT_MODE",
    "DEFAULT_STOP_BLOCK_CAP",
    "EVENT_POST_TOOL_USE",
    "EVENT_POST_TOOL_USE_FAILURE",
    "EVENT_STOP",
    "EVENT_SUBAGENT_STOP",
    "MAX_STDIN_BYTES",
    "MODE_ADVISORY",
    "MODE_DISABLED",
    "MODE_ENV",
    "MODE_STRICT",
    "MODES",
    "HookDecision",
    "run_hook",
    "classify_command",
    "has_truncation_marker",
    "parse_git_push",
    "parse_git_push_args",
    "parse_test_counts",
    "parse_test_counts_from_text",
]
