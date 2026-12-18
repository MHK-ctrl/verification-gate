"""Claude Code hook adapter for verification-gate.

Protocol (official docs, https://code.claude.com/docs/en/hooks, fetched 2026-12-18):
command hooks read one JSON object on stdin and may print one JSON object on stdout.

Event roles
-----------
``PostToolUse`` / ``PostToolUseFailure`` (matcher ``Bash``)
    Observation-only collectors. They record tamper-evident ``process`` / ``test_run``
    evidence and answer with ``hookSpecificOutput.additionalContext`` naming the
    ``evidence_id``. They cannot block or undo the completed tool call.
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
``MessageDisplay``, ``SessionEnd`` and all other events cannot block and are ignored.

Honest scope: enforcement happens only at Stop/SubagentStop, i.e. when Claude tries to
finish a turn. The hook cannot intercept tool execution, cannot stop assistant text
from already being shown, and does not block a turn while tools are still running.
Language detection is deterministic and best-effort (high precision, low recall).

Fail-open policy: malformed stdin, an unknown mode or an internal error writes one
short diagnostic to stderr and returns exit code 0 with no stdout. Hooks are an
enforcement aid, not a security boundary; the gate never wedges a session because its
own plumbing failed. Set ``VERIFICATION_GATE_DEBUG=1`` to include a traceback on
stderr for local debugging.
"""

from __future__ import annotations

import fcntl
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
from ...models import Provenance, Status, isoformat_z, utcnow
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

EVENT_POST_TOOL_USE = "PostToolUse"
EVENT_POST_TOOL_USE_FAILURE = "PostToolUseFailure"
EVENT_STOP = "Stop"
EVENT_SUBAGENT_STOP = "SubagentStop"
SUPPORTED_EVENTS = frozenset(
    {EVENT_POST_TOOL_USE, EVENT_POST_TOOL_USE_FAILURE, EVENT_STOP, EVENT_SUBAGENT_STOP}
)

MAX_STDIN_BYTES = 2 * 1024 * 1024
MAX_COMMAND_CHARS = 2000
DEFAULT_STOP_BLOCK_CAP = 3

ORIGIN_POST_TOOL_USE = "hook:claude-code.post-tool-use"
ORIGIN_POST_TOOL_USE_FAILURE = "hook:claude-code.post-tool-use-failure"
NOTES_POST_TOOL_USE = "captured by Claude Code PostToolUse hook"
NOTES_POST_TOOL_USE_FAILURE = "captured by Claude Code PostToolUseFailure hook"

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

    if background_requested:
        # PostToolUse fires once the background process has started, not finished.
        completion, exit_code, background = "started", None, True
        output_complete = False
    elif interrupted:
        completion, exit_code, background = "interrupted", None, False
        output_complete = False
    else:
        # PostToolUse only fires after a successful tool call, so exit code 0 is
        # inferred from the event firing; failures arrive via PostToolUseFailure.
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
        # The failure payload carries one combined `error` string; it is hashed in the
        # stdout fields (never stored raw) and stderr is unknown.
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


# ----------------------------------------------------------------- Stop block state


@contextmanager
def _state_lock(store: EvidenceStore) -> Iterator[None]:
    base = store.project_dir
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(base / _STATE_LOCK, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()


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
    count, cap_reached = _bump_stop_count(store, key, DEFAULT_STOP_BLOCK_CAP)
    if cap_reached:
        return HookDecision(
            output={"systemMessage": _strict_cap_message(event, lines, DEFAULT_STOP_BLOCK_CAP)}
        )
    return HookDecision(
        output={
            "decision": "block",
            "reason": _strict_block_reason(event, lines, count, DEFAULT_STOP_BLOCK_CAP),
        }
    )


# ------------------------------------------------------------------------ entrypoint


def _run(
    mode: str,
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    project_root: Path | None,
) -> int:
    if mode not in MODES:
        _diag(
            stderr,
            f"invalid mode {mode!r} (expected one of {', '.join(MODES)})",
        )
        return 0
    if mode == MODE_DISABLED:
        # Disabled means disabled: nothing is read, recorded or printed.
        return 0

    payload = _read_payload(stdin)
    event = payload.get("hook_event_name")
    if not isinstance(event, str) or not event:
        raise _InputError("missing or invalid hook_event_name")
    if event not in SUPPORTED_EVENTS:
        # Display-only or post-hoc events (MessageDisplay, SessionEnd, ...) cannot
        # block; there is nothing to enforce, so stay silent.
        return 0

    root = _project_root(payload, project_root)
    store = EvidenceStore(project_root=root)
    if event == EVENT_POST_TOOL_USE:
        decision = _handle_post_tool_use(mode, payload, store, root)
    elif event == EVENT_POST_TOOL_USE_FAILURE:
        decision = _handle_post_tool_use_failure(mode, payload, store, root)
    else:
        decision = _handle_stop(event, mode, payload, store, root)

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
) -> int:
    """Handle one Claude Code hook invocation.

    Always returns exit code 0: protocol decisions are expressed as one JSON object on
    stdout (``decision: "block"`` for strict Stop/SubagentStop, ``systemMessage`` for
    advisory/cap warnings, ``hookSpecificOutput.additionalContext`` for PostToolUse).
    Malformed input, unknown modes and internal errors fail open with a diagnostic on
    stderr and no stdout.
    """
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr
    try:
        return _run(str(mode), in_stream, out_stream, err_stream, project_root)
    except _InputError as exc:
        _diag(err_stream, str(exc))
        return 0
    except Exception as exc:  # noqa: BLE001 - top-level fail-open boundary
        if os.environ.get("VERIFICATION_GATE_DEBUG") == "1":
            traceback.print_exc(file=err_stream)
        else:
            _diag(err_stream, f"internal error ({type(exc).__name__})")
        return 0
