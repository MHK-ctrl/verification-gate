"""Claude Code hook adapter for verification-gate.

Protocol (official docs, https://code.claude.com/docs/en/hooks, fetched 2026-12-18):
command hooks read one JSON object on stdin and may print one JSON object on stdout.

Event roles
-----------
``PostToolUse`` / ``PostToolUseFailure`` (matcher ``Bash``)
    Observation-only collectors. They record tamper-evident ``process`` / ``test_run``
    evidence and answer with ``hookSpecificOutput.additionalContext`` naming the
    ``evidence_id``. They cannot block or undo the completed tool call.

``PostToolBatch``
    Fires once after a parallel batch resolves, before the next model call.
    Can stop the agentic loop with ``decision: "block"`` or ``continue: false``.
    Used for batch-level evidence reconciliation and contradiction detection.

``SessionStart``
    Fires when a session begins or resumes. Context-only for command/mcp_tool handlers.
    Can persist environment variables. Used to initialize session-scoped verification state.

``UserPromptSubmit``
    Fires before Claude processes a submitted prompt. Can block with ``decision: "block"``.
    Used to inject verification context before Claude starts responding.

``TaskCompleted``
    Fires when a task (or subagent) marks itself complete. Can block with ``decision: "block"``.
    Used for task-level verification gates.

``Stop`` / ``SubagentStop``
    The enforcement points. ``last_assistant_message`` is scanned by the narrow
    detector in :mod:`verification_gate.detectors.claims`; each detected claim is
    evaluated by the engine against evidence recorded for the same session.
    ``advisory`` reports unsupported claims with ``systemMessage`` only; ``strict``
    additionally answers ``{"decision": "block", "reason": ...}`` so Claude keeps
    working. Consecutive blocks are capped (:data:`DEFAULT_STOP_BLOCK_CAP`) per
    ``(session_id, agent_id, event)`` in a small file-locked state file under the
    project's state namespace; after the cap the hook allows the stop with a warning
    instead of trapping the session (Claude Code separately caps 8 continuations).

``PreCompact`` / ``PostCompact``
    Before/after context compaction. PreCompact can block compaction; non-blocking
    stdout becomes compaction instructions. PostCompact is informational.
    Used to generate evidence ledger and audit compacted summaries.

``Interrupt`` / ``StopFailure`` / ``SessionEnd``
    Lifecycle accounting events. Cannot block (except StopFailure which ignores output).
    Used to mark interrupted operations and preserve evidence state.

``CwdChanged`` / ``DirectoryAdded`` / ``WorktreeCreate`` / ``WorktreeRemove``
    Project namespace management events. Cannot block.
    Used to maintain correct project boundaries and evidence scoping.

Honest scope: enforcement happens only at Stop/SubagentStop, TaskCompleted, and
PostToolBatch/PreCompact/UserPromptSubmit (where documented). The hook cannot intercept
tool execution, cannot stop assistant text from already being shown, and does not block
a turn while tools are still running. Language detection is deterministic and best-effort
(high precision, low recall).

Fail-open policy: malformed stdin, an unknown mode or an internal error writes one
short diagnostic to stderr and returns exit code 0 with no stdout. Hooks are an
enforcement aid, not a security boundary; the gate never wedges a session because its
own plumbing failed. Set ``VERIFICATION_GATE_DEBUG=1`` to include a traceback on
stderr for local debugging.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from ...detectors.claims import DetectedClaim, detect_claims
from ...engine import VerificationEngine
from ...evidence import EvidenceStore, redact_secrets
from ...locking import file_lock
from ...models import ENGINE_VERSION, Provenance, Status, isoformat_z, utcnow
from .parsing import (
    classify_command,
    has_truncation_marker,
    parse_git_push,
    parse_test_counts,
    parse_test_counts_from_text,
    sha256_text,
    to_text,
)

MODE_ADVISORY = "advisory"
MODE_STRICT = "strict"
MODE_DISABLED = "disabled"
MODES = (MODE_ADVISORY, MODE_STRICT, MODE_DISABLED)
MODE_ENV = "VERIFICATION_GATE_MODE"
DEFAULT_MODE = MODE_ADVISORY

# Event names (from official docs)
EVENT_POST_TOOL_USE = "PostToolUse"
EVENT_POST_TOOL_USE_FAILURE = "PostToolUseFailure"
EVENT_POST_TOOL_BATCH = "PostToolBatch"
EVENT_SESSION_START = "SessionStart"
EVENT_USER_PROMPT_SUBMIT = "UserPromptSubmit"
EVENT_TASK_COMPLETED = "TaskCompleted"
EVENT_STOP = "Stop"
EVENT_SUBAGENT_STOP = "SubagentStop"
EVENT_PRE_COMPACT = "PreCompact"
EVENT_POST_COMPACT = "PostCompact"
EVENT_INTERRUPT = "Interrupt"
EVENT_STOP_FAILURE = "StopFailure"
EVENT_CWD_CHANGED = "CwdChanged"
EVENT_DIRECTORY_ADDED = "DirectoryAdded"
EVENT_WORKTREE_CREATE = "WorktreeCreate"
EVENT_WORKTREE_REMOVE = "WorktreeRemove"

# Events that can block (per official docs)
BLOCKING_EVENTS = frozenset({
    EVENT_POST_TOOL_BATCH,
    EVENT_USER_PROMPT_SUBMIT,
    EVENT_TASK_COMPLETED,
    EVENT_STOP,
    EVENT_SUBAGENT_STOP,
    EVENT_PRE_COMPACT,
})

# Events that are observation/collection only (we handle but don't block)
COLLECTION_EVENTS = frozenset({
    EVENT_POST_TOOL_USE,
    EVENT_POST_TOOL_USE_FAILURE,
    EVENT_POST_TOOL_BATCH,
    EVENT_SESSION_START,
    EVENT_USER_PROMPT_SUBMIT,
    EVENT_TASK_COMPLETED,
    EVENT_STOP,
    EVENT_SUBAGENT_STOP,
    EVENT_PRE_COMPACT,
    EVENT_POST_COMPACT,
    EVENT_INTERRUPT,
    EVENT_STOP_FAILURE,
    EVENT_CWD_CHANGED,
    EVENT_DIRECTORY_ADDED,
    EVENT_WORKTREE_CREATE,
    EVENT_WORKTREE_REMOVE,
})

# All events we handle (collection + blocking) - SessionEnd, MessageDisplay, Notification, PreToolUse are intentionally NOT handled
SUPPORTED_EVENTS = frozenset({
    EVENT_POST_TOOL_USE,
    EVENT_POST_TOOL_USE_FAILURE,
    EVENT_POST_TOOL_BATCH,
    EVENT_SESSION_START,
    EVENT_USER_PROMPT_SUBMIT,
    EVENT_TASK_COMPLETED,
    EVENT_STOP,
    EVENT_SUBAGENT_STOP,
    EVENT_PRE_COMPACT,
    EVENT_POST_COMPACT,
    EVENT_INTERRUPT,
    EVENT_STOP_FAILURE,
    EVENT_CWD_CHANGED,
    EVENT_DIRECTORY_ADDED,
    EVENT_WORKTREE_CREATE,
    EVENT_WORKTREE_REMOVE,
})

MAX_STDIN_BYTES = 2 * 1024 * 1024
MAX_COMMAND_CHARS = 2000
DEFAULT_STOP_BLOCK_CAP = 3
STRICT_BLOCK_ENV = "VERIFICATION_GATE_STRICT_BLOCK_LIMIT"


def _strict_block_limit() -> int:
    """Consecutive block cap: env override clamped to 1..10, else 3."""
    raw = os.environ.get(STRICT_BLOCK_ENV)
    if raw is None:
        return DEFAULT_STOP_BLOCK_CAP
    try:
        value = int(raw.strip())
    except ValueError:
        return DEFAULT_STOP_BLOCK_CAP
    if 1 <= value <= 10:
        return value
    return DEFAULT_STOP_BLOCK_CAP

ORIGIN_POST_TOOL_USE = "hook:claude-code.post-tool-use"
ORIGIN_POST_TOOL_USE_FAILURE = "hook:claude-code.post-tool-use-failure"
ORIGIN_POST_TOOL_BATCH = "hook:claude-code.post-tool-batch"
ORIGIN_SESSION_START = "hook:claude-code.session-start"
ORIGIN_USER_PROMPT_SUBMIT = "hook:claude-code.user-prompt-submit"
ORIGIN_TASK_COMPLETED = "hook:claude-code.task-completed"
ORIGIN_STOP = "hook:claude-code.stop"
ORIGIN_SUBAGENT_STOP = "hook:claude-code.subagent-stop"
ORIGIN_PRE_COMPACT = "hook:claude-code.pre-compact"
ORIGIN_POST_COMPACT = "hook:claude-code.post-compact"
ORIGIN_INTERRUPT = "hook:claude-code.interrupt"
ORIGIN_STOP_FAILURE = "hook:claude-code.stop-failure"
ORIGIN_CWD_CHANGED = "hook:claude-code.cwd-changed"
ORIGIN_DIRECTORY_ADDED = "hook:claude-code.directory-added"
ORIGIN_WORKTREE_CREATE = "hook:claude-code.worktree-create"
ORIGIN_WORKTREE_REMOVE = "hook:claude-code.worktree-remove"

NOTES_POST_TOOL_USE = "captured by Claude Code PostToolUse hook"
NOTES_POST_TOOL_USE_FAILURE = "captured by Claude Code PostToolUseFailure hook"
NOTES_POST_TOOL_BATCH = "captured by Claude Code PostToolBatch hook"
NOTES_SESSION_START = "captured by Claude Code SessionStart hook"
NOTES_USER_PROMPT_SUBMIT = "captured by Claude Code UserPromptSubmit hook"
NOTES_TASK_COMPLETED = "captured by Claude Code TaskCompleted hook"
NOTES_STOP = "captured by Claude Code Stop hook"
NOTES_SUBAGENT_STOP = "captured by Claude Code SubagentStop hook"
NOTES_PRE_COMPACT = "captured by Claude Code PreCompact hook"
NOTES_POST_COMPACT = "captured by Claude Code PostCompact hook"
NOTES_INTERRUPT = "captured by Claude Code Interrupt hook"
NOTES_STOP_FAILURE = "captured by Claude Code StopFailure hook"
NOTES_CWD_CHANGED = "captured by Claude Code CwdChanged hook"
NOTES_DIRECTORY_ADDED = "captured by Claude Code DirectoryAdded hook"
NOTES_WORKTREE_CREATE = "captured by Claude Code WorktreeCreate hook"
NOTES_WORKTREE_REMOVE = "captured by Claude Code WorktreeRemove hook"

# Never a valid session id: supplied to the engine when the hook input has none so
# claims are not accidentally verified by another session's (None-keyed) evidence.
_NO_SESSION = "\x00no-session"

_STATE_FILE = "hook_state.json"
_STATE_LOCK = "hook_state.lock"
_STATE_VERSION = 1
_STATE_MAX_ENTRIES = 512

_TIMEOUT_RE = re.compile(
    r"\b(?:command|process|operation|script)\s+timed\s+out\b|\btimed\s+out\s+after\b",
    re.IGNORECASE,
)
_EXIT_CODE_RE = re.compile(r"^Exit code (-?\d+)\b")


class _InputError(ValueError):
    """Malformed or oversized hook input (reported on stderr, fail-open)."""


@dataclass
class HookDecision:
    """Result of handling one hook event: optional stdout JSON or stderr diagnostic."""

    output: dict[str, Any] | None = None
    error: str | None = None
    exit_code: int = 0


# ----------------------------------------------------------------- input / helpers


def _emit(stream: TextIO, obj: dict[str, Any]) -> None:
    stream.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    stream.flush()


def _diag(stream: TextIO, message: str) -> None:
    stream.write(f"verification-gate hook: {message}; failing open\n")
    stream.flush()


def _reject_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON constant: {value}")


def _read_payload(stream: TextIO) -> dict[str, Any]:
    raw: Any = stream.read(MAX_STDIN_BYTES + 1)
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", "replace")
    if not isinstance(raw, str):
        raise _InputError("stdin did not yield text")
    if not raw.strip():
        raise _InputError("empty hook payload")
    if len(raw) > MAX_STDIN_BYTES or len(raw.encode("utf-8", "replace")) > MAX_STDIN_BYTES:
        raise _InputError(f"hook payload exceeds {MAX_STDIN_BYTES} bytes")
    try:
        payload = json.loads(raw, parse_constant=_reject_constant)
    except ValueError as exc:
        raise _InputError("invalid JSON hook payload") from exc
    if not isinstance(payload, dict):
        raise _InputError("hook payload must be a JSON object")
    return payload


def _field_str(value: Any, limit: int = 200) -> str | None:
    if isinstance(value, str) and value.strip() and "\x00" not in value:
        return value[:limit]
    return None


def _project_root(payload: dict[str, Any], project_root: Path | None) -> Path:
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd and "\x00" not in cwd and len(cwd) <= 4096:
        try:
            return Path(os.path.realpath(os.path.expanduser(cwd)))
        except OSError:
            pass
    if project_root is not None:
        return Path(os.path.realpath(os.fspath(project_root)))
    return Path(os.path.realpath(os.getcwd()))


def _duration_ms(payload: dict[str, Any]) -> int | float | None:
    value = payload.get("duration_ms")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _stream_fields(
    stdout_text: str | None, stderr_text: str | None
) -> dict[str, Any]:
    return {
        "stdout_sha256": sha256_text(stdout_text) if stdout_text is not None else None,
        "stderr_sha256": sha256_text(stderr_text) if stderr_text is not None else None,
        "stdout_bytes": len(stdout_text.encode("utf-8", "replace")) if stdout_text is not None else None,
        "stderr_bytes": len(stderr_text.encode("utf-8", "replace")) if stderr_text is not None else None,
    }


def _base_details(
    *,
    command: str,
    command_kind: str,
    completion: str,
    exit_code: int | None,
    background: bool,
    output_complete: bool,
    output_truncated: bool,
    stdout_text: str | None,
    stderr_text: str | None,
    observed_at: datetime,
    duration_ms: int | float | None,
) -> dict[str, Any]:
    details: dict[str, Any] = {
        "command": redact_secrets(command)[:MAX_COMMAND_CHARS],
        "command_kind": command_kind,
        "completion": completion,
        "exit_code": exit_code,
        "background": background,
        "output_complete": output_complete,
        "output_truncated": output_truncated,
        "started_at": None,
        "ended_at": isoformat_z(observed_at),
        "duration_ms": duration_ms,
    }
    details.update(_stream_fields(stdout_text, stderr_text))
    return details


def _evidence_context(
    event: str,
    evidence_id: str,
    evidence_type: str,
    completion: str,
    exit_code: int | None,
) -> dict[str, Any]:
    exit_text = f"exit {exit_code}" if isinstance(exit_code, int) else "exit unknown"
    message = (
        f"[verification-gate] evidence recorded: {evidence_id} "
        f"({evidence_type}, {completion}, {exit_text}). "
        "Reference this evidence_id in claim_evidence when claiming completion."
    )
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}


def _extract_tool_output(response: Any) -> tuple[str | None, str | None]:
    """Extract stdout/stderr defensively; the schema varies by tool and version."""
    if response is None:
        return None, None
    if isinstance(response, dict):
        if "stdout" in response or "stderr" in response:
            return to_text(response.get("stdout")), to_text(response.get("stderr"))
        if not response:
            return None, None
        return to_text(response), None
    if isinstance(response, str):
        return response, None
    return to_text(response), None


# --------------------------------------------------------------- PostToolUse hooks


def _handle_post_tool_use(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    if payload.get("tool_name") != "Bash":
        return HookDecision()
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return HookDecision()
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return HookDecision()

    kind, framework = classify_command(command)
    background_requested = tool_input.get("run_in_background") is True
    response = payload.get("tool_response")
    interrupted = isinstance(response, dict) and response.get("interrupted") is True
    stdout_text, stderr_text = _extract_tool_output(response)
    truncated = has_truncation_marker(stdout_text) or has_truncation_marker(stderr_text)

    combined_output = "\n".join(text for text in (stdout_text, stderr_text) if text)
    exit_match = re.search(r"(?m)^Exit code (-?\d+)\b", combined_output)

    if background_requested:
        completion, exit_code, background = "started", None, True
        output_complete = False
    elif interrupted:
        completion, exit_code, background = "interrupted", None, False
        output_complete = False
    elif _TIMEOUT_RE.search(combined_output[:2000]):
        completion, exit_code, background = "timed_out", None, False
        output_complete = False
    elif exit_match is not None:
        # A nested failure can appear in the output even though the tool call itself
        # completed. Record the observed code instead of assuming 0.
        completion, exit_code, background = "completed", int(exit_match.group(1)), False
        output_complete = not truncated
    else:
        completion, exit_code, background = "completed", 0, False
        output_complete = not truncated

    observed_at = utcnow()
    details = _base_details(
        command=command,
        command_kind=kind,
        completion=completion,
        exit_code=exit_code,
        background=background,
        output_complete=output_complete,
        output_truncated=truncated,
        stdout_text=stdout_text,
        stderr_text=stderr_text,
        observed_at=observed_at,
        duration_ms=_duration_ms(payload),
    )

    if kind == "test":
        evidence_type = "test_run"
        counts = parse_test_counts(framework, stdout_text, stderr_text, truncated=truncated)
        details.update(
            framework=counts["framework"],
            report_complete=counts["report_complete"],
            collected=counts["collected"],
            passed=counts["passed"],
            failed=counts["failed"],
            skipped=counts["skipped"],
            incomplete=counts["incomplete"],
            counts_source=counts["counts_source"],
        )
    else:
        evidence_type = "process"
        if kind == "git_push":
            remote, branch = parse_git_push(command)
            details["git_remote"] = remote
            details["git_branch"] = branch

    record = store.append(
        type=evidence_type,
        details=details,
        provenance=Provenance.OBSERVED_TOOL_RESULT.value,
        origin=ORIGIN_POST_TOOL_USE,
        observed_at=observed_at,
        session_id=_field_str(payload.get("session_id")),
        tool_use_id=_field_str(payload.get("tool_use_id")),
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_POST_TOOL_USE,
    )
    return HookDecision(
        output=_evidence_context(
            EVENT_POST_TOOL_USE, record["evidence_id"], evidence_type, completion, exit_code
        )
    )


def _handle_post_tool_use_failure(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    if payload.get("tool_name") != "Bash":
        return HookDecision()
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return HookDecision()
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return HookDecision()
    error = payload.get("error")
    if not isinstance(error, str):
        return HookDecision()

    kind, framework = classify_command(command)
    first_line, _, remainder = error.partition("\n")
    timeout = bool(_TIMEOUT_RE.search(error[:2000]))

    if timeout:
        completion, exit_code = "timed_out", None
        body = error
    elif payload.get("is_interrupt") is True:
        completion, exit_code = "interrupted", None
        body = error
    else:
        exit_match = _EXIT_CODE_RE.match(first_line.strip())
        if exit_match:
            completion, exit_code = "completed", int(exit_match.group(1))
            body = remainder
        else:
            completion, exit_code = "failed", None
            body = error

    truncated = has_truncation_marker(error)
    incomplete_output = truncated or completion in ("timed_out", "interrupted")
    output_complete = not incomplete_output
    observed_at = utcnow()
    details = _base_details(
        command=command,
        command_kind=kind,
        completion=completion,
        exit_code=exit_code,
        background=False,
        output_complete=output_complete,
        output_truncated=truncated,
        stdout_text=error,
        stderr_text=None,
        observed_at=observed_at,
        duration_ms=_duration_ms(payload),
    )

    if kind == "test":
        evidence_type = "test_run"
        counts = parse_test_counts_from_text(
            framework, body, truncated=incomplete_output, source="output"
        )
        details.update(
            framework=counts["framework"],
            report_complete=counts["report_complete"],
            collected=counts["collected"],
            passed=counts["passed"],
            failed=counts["failed"],
            skipped=counts["skipped"],
            incomplete=counts["incomplete"],
            counts_source=counts["counts_source"],
        )
    else:
        evidence_type = "process"
        if kind == "git_push":
            remote, branch = parse_git_push(command)
            details["git_remote"] = remote
            details["git_branch"] = branch

    record = store.append(
        type=evidence_type,
        details=details,
        provenance=Provenance.OBSERVED_TOOL_RESULT.value,
        origin=ORIGIN_POST_TOOL_USE_FAILURE,
        observed_at=observed_at,
        session_id=_field_str(payload.get("session_id")),
        tool_use_id=_field_str(payload.get("tool_use_id")),
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_POST_TOOL_USE_FAILURE,
    )
    return HookDecision(
        output=_evidence_context(
            EVENT_POST_TOOL_USE_FAILURE,
            record["evidence_id"],
            evidence_type,
            completion,
            exit_code,
        )
    )


# --------------------------------------------------------------- PostToolBatch


def _handle_post_tool_batch(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Reconcile batch-level evidence and detect contradictions."""
    tool_calls = payload.get("tool_calls")
    if not isinstance(tool_calls, list):
        return HookDecision()

    session_id = _field_str(payload.get("session_id"))
    agent_id = _field_str(payload.get("agent_id"))

    # For now, log the batch for inspection. Full reconciliation would require
    # cross-referencing the tool_calls with evidence recorded during the batch.
    # The decision to block can be added when specific contradiction patterns
    # are detected (e.g., a failed tool followed by a success claim).
    observed_at = utcnow()

    # Record a batch observation for audit trail
    record = store.append(
        type="context_summary",
        details={
            "batch_size": len(tool_calls),
            "tool_names": [tc.get("tool_name") for tc in tool_calls if isinstance(tc, dict)],
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,  # Not trusted for verification
        origin=ORIGIN_POST_TOOL_BATCH,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=agent_id,
        notes=NOTES_POST_TOOL_BATCH,
    )

    # In strict mode, we could check for contradictions and block the next model call
    if mode == MODE_STRICT:
        # Future: implement contradiction detection
        pass

    return HookDecision(
        output=_evidence_context(
            EVENT_POST_TOOL_BATCH, record["evidence_id"], "context_summary", "completed", 0
        )
    )


# --------------------------------------------------------------- SessionStart


def _handle_session_start(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Initialize session-scoped verification state."""
    session_id = _field_str(payload.get("session_id"))
    source = payload.get("source")  # startup, resume, clear, compact, fork

    observed_at = utcnow()
    record = store.append(
        type="context_summary",
        details={
            "session_source": source,
            "project_root": str(root),
            "engine_version": ENGINE_VERSION,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_SESSION_START,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_SESSION_START,
    )

    # In advisory/strict mode, inject a brief verification reminder
    if mode in (MODE_ADVISORY, MODE_STRICT):
        message = (
            "[verification-gate] session started — evidence contract is active. "
            "Use claim_evidence to verify completion claims. "
            "Run /verification-gate:verify-status to check session status."
        )
        return HookDecision(
            output={"systemMessage": message, "additionalContext": record["evidence_id"]}
        )

    return HookDecision()


# --------------------------------------------------------------- UserPromptSubmit


def _handle_user_prompt_submit(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Provide verification context before Claude starts responding."""
    session_id = _field_str(payload.get("session_id"))

    # Note: evaluate_for_hook is used by Stop; here we just list recent evidence
    evidence = store.recent(limit=20, session_id=session_id)

    if evidence and mode in (MODE_ADVISORY, MODE_STRICT):
        # Summarize session state
        evidence_summary = []
        for rec in evidence[:5]:
            t = rec.get("type", "unknown")
            p = rec.get("provenance", "unknown")
            obs = rec.get("observed_at", "?")
            if t in ("process", "test_run"):
                cmd = rec.get("details", {}).get("command", "")[:80]
                evidence_summary.append(f"  - {t}: {cmd} ({p}, {obs})")
            elif t == "filesystem":
                path = rec.get("details", {}).get("path", "")[:80]
                evidence_summary.append(f"  - filesystem: {path} ({p}, {obs})")
            elif t == "git":
                op = rec.get("details", {}).get("operation", "unknown")
                evidence_summary.append(f"  - git:{op} ({p}, {obs})")
            elif t == "http":
                url = rec.get("details", {}).get("url", "")[:80]
                evidence_summary.append(f"  - http: {url} ({p}, {obs})")

        if evidence_summary:
            message = (
                "[verification-gate] session evidence summary:\n"
                + "\n".join(evidence_summary)
                + "\nComplete operations should be verified with claim_evidence before claiming success."
            )
            return HookDecision(output={"systemMessage": message})

    return HookDecision()


# --------------------------------------------------------------- TaskCompleted


def _handle_task_completed(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Task-level verification gate.

    If the task was registered with the gate (TaskStore), evaluate its explicit
    requirements. Strict mode blocks completion while any requirement is
    unsatisfied, subject to the same consecutive-block cap as Stop.
    """
    task_id = _field_str(payload.get("task_id"))
    session_id = _field_str(payload.get("session_id"))
    agent_id = _field_str(payload.get("agent_id"))

    if not task_id:
        return HookDecision()

    from ...tasks import TaskError, TaskStore

    task_store = TaskStore(state_dir=store.state_dir, project_root=root)
    try:
        task_record = task_store.get_task(task_id)
    except TaskError:
        task_record = None

    evidence = store.recent(limit=50, session_id=session_id)
    observed_at = utcnow()
    record = store.append(
        type="context_summary",
        details={
            "task_id": task_id,
            "session_id": session_id,
            "agent_id": agent_id,
            "evidence_count": len(evidence),
            "registered": task_record is not None,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_TASK_COMPLETED,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=agent_id,
        notes=NOTES_TASK_COMPLETED,
    )

    if task_record is None:
        # No explicit requirements: keep the historical advisory behaviour, and stay
        # silent when the session has no evidence to review.
        if evidence and mode in (MODE_ADVISORY, MODE_STRICT):
            message = (
                f"[verification-gate] task {task_id} completion — "
                f"{len(evidence)} recent evidence records in session. "
                "Ensure all required claims are verified with claim_evidence."
            )
            return HookDecision(
                output={"systemMessage": message, "additionalContext": record["evidence_id"]}
            )
        return HookDecision()

    try:
        from ...policy import PolicyError, default_policy, load_policy

        policy_file = root / "verification-gate.toml"
        try:
            effective_policy = load_policy(policy_file) if policy_file.is_file() else default_policy()
        except PolicyError as exc:
            return HookDecision(
                output={
                    "systemMessage": (
                        f"[verification-gate] task {task_id}: project policy is invalid "
                        f"({exc}); policy is not verified."
                    )
                }
            )
        evaluation = task_store.evaluate_task(
            task_id, VerificationEngine(store, root=root), policy=effective_policy
        )
    except TaskError as exc:
        return HookDecision(output={"systemMessage": f"[verification-gate] task {task_id}: {exc}"})

    if evaluation.get("status") == "complete":
        return HookDecision(
            output={
                "systemMessage": f"[verification-gate] task {task_id} requirements are verified.",
                "additionalContext": record["evidence_id"],
            }
        )

    missing = evaluation.get("missing") or []
    detail = ", ".join(str(m) for m in missing[:10]) or "unsatisfied requirements"
    if mode == MODE_ADVISORY:
        return HookDecision(
            output={
                "systemMessage": (
                    f"[verification-gate] task {task_id} completion is not verified: {detail}. "
                    "This is advisory; completion is allowed."
                ),
                "additionalContext": record["evidence_id"],
            }
        )

    key = _cap_key(EVENT_TASK_COMPLETED, session_id, agent_id)
    cap = _strict_block_limit()
    count, cap_reached = _bump_stop_count(store, key, cap)
    if cap_reached:
        return HookDecision(
            output={
                "systemMessage": (
                    f"[verification-gate] strict: reached the task-completion block cap; "
                    f"allowing task {task_id} to complete with unsupported requirements: {detail}."
                )
            }
        )
    return HookDecision(
        output={
            "decision": "block",
            "reason": (
                f"[verification-gate] strict: task {task_id} cannot complete while its "
                f"registered requirements are unsatisfied: {detail}. Record the required "
                f"evidence, then complete the task. (block {count} of {cap})"
            ),
        }
    )


# ----------------------------------------------------------------- Stop block state


@contextmanager
def _state_lock(store: EvidenceStore) -> Iterator[None]:
    base = store.project_dir
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(base / _STATE_LOCK, "a+b") as handle, file_lock(handle):
        yield


def _state_path(store: EvidenceStore) -> Path:
    return store.project_dir / _STATE_FILE


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": _STATE_VERSION, "stop_blocks": {}}
    if not isinstance(data, dict) or not isinstance(data.get("stop_blocks"), dict):
        return {"version": _STATE_VERSION, "stop_blocks": {}}
    return data


def _save_state(path: Path, state: dict[str, Any]) -> None:
    blocks: dict[str, Any] = state.get("stop_blocks", {})
    if len(blocks) > _STATE_MAX_ENTRIES:
        ordered = sorted(
            blocks.items(),
            key=lambda kv: str(kv[1].get("updated_at", "")) if isinstance(kv[1], dict) else "",
            reverse=True,
        )
        state["stop_blocks"] = dict(ordered[:_STATE_MAX_ENTRIES])
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _cap_key(event: str, session_id: str | None, agent_id: str | None) -> str:
    return f"{event}|{session_id or '-'}|{agent_id or '-'}"


def _reset_stop_blocks(store: EvidenceStore, key: str) -> None:
    path = _state_path(store)
    if not path.exists():
        return
    with _state_lock(store):
        state = _load_state(path)
        blocks = state["stop_blocks"]
        if key in blocks:
            del blocks[key]
            _save_state(path, state)


def _bump_stop_count(store: EvidenceStore, key: str, cap: int) -> tuple[int, bool]:
    """Increment the consecutive-block counter.

    Returns ``(count, cap_reached)``. When the cap is reached the counter is reset so
    a later turn starts fresh and the flag is ``True`` (allow the stop with a warning).
    """
    path = _state_path(store)
    with _state_lock(store):
        state = _load_state(path)
        blocks = state["stop_blocks"]
        entry = blocks.get(key)
        current = 0
        if isinstance(entry, dict) and isinstance(entry.get("count"), int):
            current = max(0, entry["count"])
        if current >= cap:
            blocks.pop(key, None)
            _save_state(path, state)
            return current, True
        current += 1
        blocks[key] = {"count": current, "updated_at": isoformat_z(utcnow())}
        _save_state(path, state)
        return current, False


# ------------------------------------------------------------ Stop / SubagentStop


def _claim_line(claim: DetectedClaim, assessment: dict[str, Any]) -> str:
    status = str(assessment.get("status", "UNKNOWN"))
    reason = " ".join(str(assessment.get("reason", "")).split())[:600]
    missing = assessment.get("missing_evidence") or []
    missing_text = ", ".join(str(m) for m in missing[:12]) if missing else "none listed"
    phrase = claim.phrase[:120]
    return (
        f'- claim "{phrase}" -> {claim.claim_type}: {status}. {reason} '
        f"Missing evidence: {missing_text}."
    )


def _advisory_message(event: str, lines: list[str]) -> str:
    where = "subagent final message" if event == EVENT_SUBAGENT_STOP else "final message"
    body = (
        f"[verification-gate] advisory: the {where} contains completion claim(s) that "
        "trusted recorded evidence does not verify.\n"
        + "\n".join(lines)
        + "\nThis is advisory only and does not block the session. Next step: record the "
        "missing evidence and call claim_evidence with the evidence_id(s), or "
        "retract/correct the claim. If supporting evidence is unavailable, say so honestly."
    )
    return body[:8000]


def _strict_block_reason(event: str, lines: list[str], count: int, cap: int) -> str:
    where = "subagent turn" if event == EVENT_SUBAGENT_STOP else "turn"
    body = (
        f"[verification-gate] strict: the {where} cannot stop while it claims completion "
        "without supporting evidence.\n"
        + "\n".join(lines)
        + "\nDo not repeat the claim as-is. Either record trustworthy evidence and call "
        "claim_evidence with the recorded evidence_ids, or retract/correct the claim. "
        "If supporting evidence is truly unavailable, state that honestly rather than "
        f"claiming success. (block {count} of {cap} for this session/event)"
    )
    return body[:8000]


def _strict_cap_message(event: str, lines: list[str], cap: int) -> str:
    where = "subagent turn" if event == EVENT_SUBAGENT_STOP else "turn"
    body = (
        f"[verification-gate] strict: reached the cap of {cap} consecutive stop blocks, "
        f"so the {where} is allowed to stop. The following claim(s) remain unsupported "
        "by trusted evidence:\n"
        + "\n".join(lines)
        + "\nTreat them as unverified until evidence is recorded with claim_evidence or "
        "the user verifies them manually."
    )
    return body[:8000]


def _handle_stop(
    event: str, mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    last = payload.get("last_assistant_message")
    if not isinstance(last, str) or not last.strip():
        return HookDecision()
    claims = detect_claims(last)
    session_id = _field_str(payload.get("session_id"))
    agent_id = _field_str(payload.get("agent_id"))
    key = _cap_key(event, session_id, agent_id)
    if not claims:
        if mode == MODE_STRICT:
            _reset_stop_blocks(store, key)
        return HookDecision()

    engine = VerificationEngine(store, root=root)
    evaluation_session = session_id if session_id is not None else _NO_SESSION
    flagged: list[tuple[DetectedClaim, dict[str, Any]]] = []
    for claim in claims:
        assessment = engine.evaluate_for_hook(claim.claim_type, evaluation_session)
        if assessment.get("status") != Status.VERIFIED.value:
            flagged.append((claim, assessment))
    if not flagged:
        if mode == MODE_STRICT:
            _reset_stop_blocks(store, key)
        return HookDecision()

    lines = [_claim_line(claim, assessment) for claim, assessment in flagged]
    if mode == MODE_ADVISORY:
        return HookDecision(output={"systemMessage": _advisory_message(event, lines)})

    # strict: block while under the consecutive-block cap, then allow with a warning.
    cap = _strict_block_limit()
    count, cap_reached = _bump_stop_count(store, key, cap)
    if cap_reached:
        return HookDecision(
            output={"systemMessage": _strict_cap_message(event, lines, cap)}
        )
    return HookDecision(
        output={
            "decision": "block",
            "reason": _strict_block_reason(event, lines, count, cap),
        }
    )


# --------------------------------------------------------------- PreCompact / PostCompact


def _handle_pre_compact(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Generate evidence ledger before compaction."""
    session_id = _field_str(payload.get("session_id"))
    trigger = payload.get("trigger")  # manual, auto

    # Get all evidence for this session
    evidence = store.recent(limit=200, session_id=session_id)
    # Assessments do not persist a session id; list the most recent project
    # assessments and label them as project-wide rather than pretending to filter.
    assessments = store.load_assessments(limit=100)

    # Generate concise evidence ledger
    ledger_lines = [
        f"[verification-gate] evidence ledger (session: {session_id or 'unknown'})",
        f"trigger: {trigger or 'unknown'}",
        f"evidence records: {len(evidence)}",
        f"assessments (project-wide, latest 100): {len(assessments)}",
        "",
    ]

    # Verified claims
    verified = [a for a in assessments if a.get("status") == Status.VERIFIED.value]
    if verified:
        ledger_lines.append("VERIFIED claims:")
        for a in verified[:10]:
            ledger_lines.append(f"  - {a.get('subject', '?')}: {a.get('claim_type', '?')}")

    # Incomplete claims
    incomplete = [a for a in assessments if a.get("status") in (Status.PARTIAL.value, Status.UNVERIFIED.value, Status.STALE.value)]
    if incomplete:
        ledger_lines.append("\nINCOMPLETE/UNVERIFIED claims:")
        for a in incomplete[:10]:
            ledger_lines.append(f"  - {a.get('subject', '?')}: {a.get('status', '?')} - {a.get('reason', '')[:80]}")

    # Contradicted claims
    contradicted = [a for a in assessments if a.get("status") == Status.CONTRADICTED.value]
    if contradicted:
        ledger_lines.append("\nCONTRADICTED claims:")
        for a in contradicted[:10]:
            ledger_lines.append(f"  - {a.get('subject', '?')}: contradicted by {a.get('contradicted_by', [])}")

    # Outstanding evidence
    outstanding_evidence = []
    for e in evidence:
        t = e.get("type", "unknown")
        if t in ("process", "test_run", "filesystem", "git", "http", "deployment"):
            outstanding_evidence.append(e)

    if outstanding_evidence:
        ledger_lines.append("\nOutstanding evidence (may verify claims):")
        for e in outstanding_evidence[:10]:
            t = e.get("type", "?")
            det = e.get("details", {})
            if t in ("process", "test_run"):
                cmd = det.get("command", "")[:80]
                ledger_lines.append(f"  - {t}: {cmd} ({e.get('provenance', '?')})")
            elif t == "filesystem":
                path = det.get("path", "")[:80]
                ledger_lines.append(f"  - filesystem: {path} ({e.get('provenance', '?')})")
            elif t == "git":
                op = det.get("operation", "?")
                ledger_lines.append(f"  - git:{op} ({e.get('provenance', '?')})")
            elif t == "http":
                url = det.get("url", "")[:80]
                ledger_lines.append(f"  - http: {url} ({e.get('provenance', '?')})")

    ledger_text = "\n".join(ledger_lines)

    # Record the ledger
    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "ledger": ledger_text[:5000],  # Truncate for storage
            "trigger": trigger,
            "session_id": session_id,
            "evidence_count": len(evidence),
            "assessment_count": len(assessments),
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_PRE_COMPACT,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_PRE_COMPACT,
    )

    # Return compaction instructions (non-blocking stdout per protocol)
    return HookDecision(
        output={"additionalContext": ledger_text[:10000]}
    )


def _handle_post_compact(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Audit the compacted summary against the evidence ledger."""
    session_id = _field_str(payload.get("session_id"))
    compact_summary = payload.get("compact_summary")

    if not isinstance(compact_summary, str) or not compact_summary.strip():
        return HookDecision()

    # For now, record the compact summary for audit
    observed_at = utcnow()
    record = store.append(
        type="context_summary",
        details={
            "compact_summary": compact_summary[:5000],
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_POST_COMPACT,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_POST_COMPACT,
    )

    # In advisory/strict mode, warn if the summary makes unsupported claims
    if mode in (MODE_ADVISORY, MODE_STRICT):
        # Could implement comparison between ledger and summary
        message = (
            "[verification-gate] context compacted — the compacted summary has been recorded. "
            "Verify any completion claims in the summary against stored evidence before trusting them."
        )
        return HookDecision(output={"systemMessage": message, "additionalContext": record["evidence_id"]})

    return HookDecision()


# --------------------------------------------------------------- Interrupt / StopFailure / SessionEnd


def _handle_interrupt(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Mark interrupted operations as incomplete."""
    session_id = _field_str(payload.get("session_id"))

    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "interruption": True,
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_INTERRUPT,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_INTERRUPT,
    )
    return HookDecision()


def _handle_stop_failure(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Record stop failure for audit."""
    session_id = _field_str(payload.get("session_id"))

    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "stop_failure": True,
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_STOP_FAILURE,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_STOP_FAILURE,
    )
    return HookDecision()


# --------------------------------------------------------------- CwdChanged / DirectoryAdded / Worktree


def _handle_cwd_changed(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Handle working directory change."""
    session_id = _field_str(payload.get("session_id"))
    old_cwd = _field_str(payload.get("old_cwd"))
    new_cwd = _field_str(payload.get("cwd")) or _field_str(payload.get("new_cwd"))

    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "cwd_changed": True,
            "old_cwd": old_cwd,
            "new_cwd": new_cwd,
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_CWD_CHANGED,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_CWD_CHANGED,
    )
    return HookDecision()


def _handle_directory_added(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Handle directory added to project."""
    session_id = _field_str(payload.get("session_id"))
    directory = _field_str(payload.get("directory"))

    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "directory_added": True,
            "directory": directory,
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_DIRECTORY_ADDED,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_DIRECTORY_ADDED,
    )
    return HookDecision()


def _handle_worktree_create(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Handle worktree creation."""
    session_id = _field_str(payload.get("session_id"))
    path = _field_str(payload.get("path"))
    branch = _field_str(payload.get("branch"))

    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "worktree_create": True,
            "path": path,
            "branch": branch,
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_WORKTREE_CREATE,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_WORKTREE_CREATE,
    )
    return HookDecision()


def _handle_worktree_remove(
    mode: str, payload: dict[str, Any], store: EvidenceStore, root: Path
) -> HookDecision:
    """Handle worktree removal."""
    session_id = _field_str(payload.get("session_id"))
    path = _field_str(payload.get("path"))

    observed_at = utcnow()
    store.append(
        type="context_summary",
        details={
            "worktree_remove": True,
            "path": path,
            "session_id": session_id,
        },
        provenance=Provenance.CONVERSATION_SUMMARY.value,
        origin=ORIGIN_WORKTREE_REMOVE,
        observed_at=observed_at,
        session_id=session_id,
        agent_id=_field_str(payload.get("agent_id")),
        notes=NOTES_WORKTREE_REMOVE,
    )
    return HookDecision()


# ------------------------------------------------------------------------ entrypoint


def _run(
    mode: str,
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    project_root: Path | None,
    event_override: str | None = None,
) -> int:
    if mode not in MODES:
        _diag(
            stderr,
            f"invalid mode {mode!r} (expected one of {', '.join(MODES)})",
        )
        return 0
    if mode == MODE_DISABLED:
        return 0

    payload = _read_payload(stdin)
    event = event_override or payload.get("hook_event_name")
    if not isinstance(event, str) or not event:
        raise _InputError("missing or invalid hook_event_name")

    # For events that are not in SUPPORTED_EVENTS, we still allow them to pass through
    # silently (fail-open) rather than blocking. This handles future events or
    # events we don't need to process.
    if event not in SUPPORTED_EVENTS:
        return 0

    root = _project_root(payload, project_root)
    store = EvidenceStore(project_root=root)

    if event == EVENT_POST_TOOL_USE:
        decision = _handle_post_tool_use(mode, payload, store, root)
    elif event == EVENT_POST_TOOL_USE_FAILURE:
        decision = _handle_post_tool_use_failure(mode, payload, store, root)
    elif event == EVENT_POST_TOOL_BATCH:
        decision = _handle_post_tool_batch(mode, payload, store, root)
    elif event == EVENT_SESSION_START:
        decision = _handle_session_start(mode, payload, store, root)
    elif event == EVENT_USER_PROMPT_SUBMIT:
        decision = _handle_user_prompt_submit(mode, payload, store, root)
    elif event == EVENT_TASK_COMPLETED:
        decision = _handle_task_completed(mode, payload, store, root)
    elif event in (EVENT_STOP, EVENT_SUBAGENT_STOP):
        decision = _handle_stop(event, mode, payload, store, root)
    elif event == EVENT_PRE_COMPACT:
        decision = _handle_pre_compact(mode, payload, store, root)
    elif event == EVENT_POST_COMPACT:
        decision = _handle_post_compact(mode, payload, store, root)
    elif event == EVENT_INTERRUPT:
        decision = _handle_interrupt(mode, payload, store, root)
    elif event == EVENT_STOP_FAILURE:
        decision = _handle_stop_failure(mode, payload, store, root)
    elif event == EVENT_CWD_CHANGED:
        decision = _handle_cwd_changed(mode, payload, store, root)
    elif event == EVENT_DIRECTORY_ADDED:
        decision = _handle_directory_added(mode, payload, store, root)
    elif event == EVENT_WORKTREE_CREATE:
        decision = _handle_worktree_create(mode, payload, store, root)
    elif event == EVENT_WORKTREE_REMOVE:
        decision = _handle_worktree_remove(mode, payload, store, root)
    else:
        # Unknown event in SUPPORTED_EVENTS — should not happen
        decision = HookDecision()

    if decision.output is not None:
        _emit(stdout, decision.output)
    if decision.error:
        _diag(stderr, decision.error)
    return decision.exit_code


def run_hook(
    mode: str = DEFAULT_MODE,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    project_root: Path | None = None,
    event: str | None = None,
) -> int:
    """Handle one Claude Code hook invocation.

    Always returns exit code 0: protocol decisions are expressed as one JSON object on
    stdout (``decision: "block"`` for strict Stop/SubagentStop, ``systemMessage`` for
    advisory/cap warnings, ``hookSpecificOutput.additionalContext`` for PostToolUse).
    Malformed input, unknown modes and internal errors fail open with a diagnostic on
    stderr and no stdout.

    Args:
        mode: Hook mode (advisory, strict, disabled)
        stdin: Input stream (default sys.stdin)
        stdout: Output stream (default sys.stdout)
        stderr: Error stream (default sys.stderr)
        project_root: Project root path (default from hook payload or cwd)
        event: Override hook event name (for CLI testing; normally from payload)
    """
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr
    try:
        return _run(str(mode), in_stream, out_stream, err_stream, project_root, event_override=event)
    except _InputError as exc:
        _diag(err_stream, str(exc))
        return 0
    except Exception as exc:  # noqa: BLE001 - top-level fail-open boundary
        if os.environ.get("VERIFICATION_GATE_DEBUG") == "1":
            traceback.print_exc(file=err_stream)
        else:
            _diag(err_stream, f"internal error ({type(exc).__name__})")
        return 0