"""Integration tests for the Claude Code lifecycle hook events.

Covers the events added to :mod:`verification_gate.integrations.claude_code.adapter`
beyond the original ``PostToolUse`` / ``PostToolUseFailure`` / ``Stop`` /
``SubagentStop`` collectors: ``PostToolBatch``, ``SessionStart``,
``UserPromptSubmit``, ``TaskCompleted``, ``PreCompact``, ``PostCompact``,
``Interrupt``, ``StopFailure``, ``CwdChanged``, ``DirectoryAdded``,
``WorktreeCreate`` and ``WorktreeRemove``.

No live Claude Code CLI is installed here; payloads follow the official hook
input/output contract (https://code.claude.com/docs/en/hooks, fetched 2026-12-18).
Every test runs against a temporary project root and an isolated
``VERIFICATION_GATE_STATE_DIR`` via ``tmp_path`` / ``monkeypatch``, and evidence is
read back through :class:`~verification_gate.evidence.EvidenceStore` itself (the
HMAC-signed hash-chained JSONL log), never by trusting the hook's own output.

Honest note on unknown events: the adapter documents a fail-open policy, and an
unknown *string* event name (or a ``--event`` override that is not supported) is
ignored silently with exit 0, while a missing or non-string ``hook_event_name``
is reported on stderr. Both behaviours are asserted below as implemented.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from verification_gate.evidence import EvidenceStore
from verification_gate.integrations.claude_code import (
    DEFAULT_STOP_BLOCK_CAP,
    MODE_ADVISORY,
    MODE_DISABLED,
    MODE_STRICT,
    run_hook,
)
from verification_gate.integrations.claude_code.adapter import (
    MAX_STDIN_BYTES,
    SUPPORTED_EVENTS,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENV_PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
PYTHON = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable

PYTEST_OK = (
    "============================= test session starts ==============================\n"
    "collected 12 items\n\n"
    "============================= 12 passed in 0.12s ===============================\n"
)

# Minimal but realistic payload fields for every supported event, keyed by the
# official event name. Used by the baseline contract tests and asserted against
# ``SUPPORTED_EVENTS`` so a newly added event cannot be silently untested here.
EVENT_FIELDS: dict[str, dict[str, Any]] = {
    "PostToolUse": {
        "tool_name": "Bash",
        "tool_input": {"command": "ls -la"},
        "tool_response": {"stdout": "total 0\n"},
    },
    "PostToolUseFailure": {
        "tool_name": "Bash",
        "tool_input": {"command": "ls -la"},
        "error": "Exit code 2\nls: cannot access 'nope'",
    },
    "PostToolBatch": {"tool_calls": [{"tool_name": "Bash"}, {"tool_name": "Read"}]},
    "SessionStart": {"source": "startup"},
    "UserPromptSubmit": {},
    "TaskCompleted": {"task_id": "task-baseline"},
    "Stop": {"last_assistant_message": "I updated the parser and formatted the file."},
    "SubagentStop": {
        "last_assistant_message": "I updated the parser.",
        "agent_id": "agent-baseline",
    },
    "PreCompact": {"trigger": "manual"},
    "PostCompact": {"compact_summary": "we refactored the parser"},
    "Interrupt": {},
    "StopFailure": {},
    "CwdChanged": {"old_cwd": "/old/project"},
    "DirectoryAdded": {"directory": "/added/dir"},
    "WorktreeCreate": {"path": "/worktrees/wt", "branch": "feature/x"},
    "WorktreeRemove": {"path": "/worktrees/wt"},
}

# Whether the adapter documents stdout JSON for the baseline payload above.
EXPECTED_STDOUT: dict[str, bool] = {
    "PostToolUse": True,
    "PostToolUseFailure": True,
    "PostToolBatch": True,
    "SessionStart": True,
    "UserPromptSubmit": False,
    "TaskCompleted": False,
    "Stop": False,
    "SubagentStop": False,
    "PreCompact": True,
    "PostCompact": True,
    "Interrupt": False,
    "StopFailure": False,
    "CwdChanged": False,
    "DirectoryAdded": False,
    "WorktreeCreate": False,
    "WorktreeRemove": False,
}

OUTPUT_KEYS = {"systemMessage", "additionalContext", "hookSpecificOutput", "decision", "reason"}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(state))
    return SimpleNamespace(root=root, state=state, tmp=tmp_path)


def lifecycle_payload(
    project: SimpleNamespace,
    event: str,
    *,
    session: str | None = "sess-life",
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": session,
        "cwd": str(project.root),
        "hook_event_name": event,
    }
    payload.update(extra)
    return payload


def invoke(
    project: SimpleNamespace,
    payload: dict[str, Any] | None = None,
    *,
    mode: str = MODE_ADVISORY,
    raw: str | None = None,
    stdin: Any | None = None,
    event: str | None = None,
) -> tuple[int, dict[str, Any] | None, str, str]:
    if stdin is None:
        stdin = StringIO(raw if raw is not None else json.dumps(payload))
    stdout, stderr = StringIO(), StringIO()
    code = run_hook(
        mode,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        project_root=project.root,
        event=event,
    )
    out_text = stdout.getvalue()
    parsed: dict[str, Any] | None = json.loads(out_text) if out_text.strip() else None
    return code, parsed, out_text, stderr.getvalue()


def post_tool_use_payload(
    project: SimpleNamespace,
    command: str,
    *,
    session: str = "sess-life",
    stdout: str = "",
) -> dict[str, Any]:
    return {
        "session_id": session,
        "cwd": str(project.root),
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_use_id": "toolu_lifecycle",
        "tool_response": {"stdout": stdout, "stderr": ""},
        "duration_ms": 7,
    }


def seed_test_run(
    project: SimpleNamespace, *, session: str = "sess-life"
) -> dict[str, Any]:
    payload = post_tool_use_payload(project, "pytest -q", session=session, stdout=PYTEST_OK)
    code, parsed, _, err = invoke(project, payload)
    assert code == 0 and err == "" and parsed is not None
    return load_records(project)[-1]


def load_records(project: SimpleNamespace) -> list[dict[str, Any]]:
    result = EvidenceStore(project_root=project.root).load()
    assert result.errors == []
    return list(result.records)


def run_cli_hook(
    project: SimpleNamespace,
    *args: str,
    stdin: str = "",
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["VERIFICATION_GATE_STATE_DIR"] = str(project.state)
    env.pop("VERIFICATION_GATE_DEBUG", None)
    return subprocess.run(
        [PYTHON, "-m", "verification_gate", "hook", "claude-code", *args],
        cwd=str(project.root),
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


# ------------------------------------------------------- baseline stream contract


def test_event_matrix_covers_every_supported_event() -> None:
    assert len(SUPPORTED_EVENTS) == 16
    assert set(EVENT_FIELDS) == set(SUPPORTED_EVENTS)
    assert set(EXPECTED_STDOUT) == set(SUPPORTED_EVENTS)


@pytest.mark.parametrize(
    ("event", "extra"),
    [pytest.param(event, extra, id=event) for event, extra in EVENT_FIELDS.items()],
)
def test_every_supported_event_exits_zero_with_documented_streams(
    project: SimpleNamespace, event: str, extra: dict[str, Any]
) -> None:
    code, parsed, out_text, err = invoke(project, lifecycle_payload(project, event, **extra))

    assert code == 0
    assert err == ""
    if EXPECTED_STDOUT[event]:
        assert parsed is not None, f"{event} should emit documented JSON on stdout"
        assert out_text.endswith("\n")
        assert out_text.count("\n") == 1
        assert set(parsed) <= OUTPUT_KEYS
    else:
        assert parsed is None
        assert out_text == ""

    # Whatever was recorded must load cleanly from the signed log.
    for record in load_records(project):
        assert record["evidence_id"].startswith("ev_")
        assert record["observed_at"].endswith("Z")
        json.dumps(record)  # must stay JSON-serializable


# ------------------------------------------------------------------- SessionStart


def test_session_start_advisory_emits_message_and_context(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(project, "SessionStart", source="resume")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    assert set(parsed) == {"systemMessage", "additionalContext"}
    message = parsed["systemMessage"]
    assert "evidence contract is active" in message
    assert "claim_evidence" in message

    records = load_records(project)
    assert len(records) == 1
    record = records[0]
    assert parsed["additionalContext"] == record["evidence_id"]
    assert record["type"] == "context_summary"
    assert record["provenance"] == "conversation_summary"
    assert record["origin"] == "hook:claude-code.session-start"
    assert record["notes"] == "captured by Claude Code SessionStart hook"
    assert record["session_id"] == "sess-life"
    assert record["tool_use_id"] is None
    assert record["details"]["session_source"] == "resume"
    assert record["details"]["project_root"] == os.path.realpath(str(project.root))


def test_session_start_disabled_is_silent(project: SimpleNamespace) -> None:
    payload = lifecycle_payload(project, "SessionStart", source="startup")
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_DISABLED)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# --------------------------------------------------------------- UserPromptSubmit


def test_user_prompt_submit_summarizes_recent_evidence(
    project: SimpleNamespace,
) -> None:
    seed_test_run(project)
    payload = lifecycle_payload(project, "UserPromptSubmit")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    assert set(parsed) == {"systemMessage"}
    message = parsed["systemMessage"]
    assert "[verification-gate] session evidence summary:" in message
    assert "test_run: pytest -q" in message
    assert "observed_tool_result" in message
    assert "claim_evidence" in message
    assert out_text.count("\n") == 1


def test_user_prompt_submit_is_silent_without_evidence(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(project, "UserPromptSubmit")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


def test_user_prompt_submit_ignores_another_sessions_evidence(
    project: SimpleNamespace,
) -> None:
    seed_test_run(project, session="sess-other")
    payload = lifecycle_payload(project, "UserPromptSubmit", session="sess-life")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == "" and out_text == "" and parsed is None


# ------------------------------------------------------------------ PostToolBatch


def test_post_tool_batch_records_context_summary_and_returns_context(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(
        project,
        "PostToolBatch",
        tool_calls=[{"tool_name": "Bash"}, "not-a-dict", {"tool_name": "Read"}],
        agent_id="agent-batch",
    )
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    assert out_text.count("\n") == 1
    hook_output = parsed["hookSpecificOutput"]
    assert hook_output["hookEventName"] == "PostToolBatch"

    records = load_records(project)
    assert len(records) == 1
    record = records[0]
    context = hook_output["additionalContext"]
    assert f"evidence recorded: {record['evidence_id']}" in context
    assert "(context_summary, completed, exit 0)" in context
    assert "claim_evidence" in context

    assert record["type"] == "context_summary"
    assert record["provenance"] == "conversation_summary"
    assert record["origin"] == "hook:claude-code.post-tool-batch"
    assert record["notes"] == "captured by Claude Code PostToolBatch hook"
    assert record["session_id"] == "sess-life"
    assert record["agent_id"] == "agent-batch"
    assert record["details"] == {"batch_size": 3, "tool_names": ["Bash", "Read"]}


def test_post_tool_batch_without_tool_calls_is_silent_and_records_nothing(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(project, "PostToolBatch")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# ------------------------------------------------------------------ TaskCompleted


def test_task_completed_records_and_advises(project: SimpleNamespace) -> None:
    # Without evidence the task is recorded but no advice is emitted.
    first = lifecycle_payload(project, "TaskCompleted", task_id="task-1")
    code, parsed, out_text, err = invoke(project, first)
    assert code == 0 and err == "" and out_text == "" and parsed is None
    recorded = load_records(project)
    assert len(recorded) == 1
    assert recorded[0]["details"]["task_id"] == "task-1"
    assert recorded[0]["details"]["evidence_count"] == 0

    seed_test_run(project)
    second = lifecycle_payload(project, "TaskCompleted", task_id="task-1")
    code, parsed, out_text, err = invoke(project, second)

    assert code == 0 and err == ""
    assert parsed is not None
    assert set(parsed) == {"systemMessage", "additionalContext"}
    message = parsed["systemMessage"]
    assert "task task-1 completion" in message
    assert "recent evidence records in session" in message
    assert "claim_evidence" in message

    records = load_records(project)
    assert len(records) == 3
    task_record = records[-1]
    assert parsed["additionalContext"] == task_record["evidence_id"]
    assert task_record["type"] == "context_summary"
    assert task_record["provenance"] == "conversation_summary"
    assert task_record["origin"] == "hook:claude-code.task-completed"
    assert task_record["notes"] == "captured by Claude Code TaskCompleted hook"
    assert task_record["details"]["task_id"] == "task-1"
    assert task_record["details"]["evidence_count"] == 2


def test_task_completed_without_task_id_is_ignored(project: SimpleNamespace) -> None:
    payload = lifecycle_payload(project, "TaskCompleted")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# --------------------------------------------------------------- PreCompact / Post


def test_pre_compact_emits_evidence_ledger_and_records_it(
    project: SimpleNamespace,
) -> None:
    seed_test_run(project)
    seed_test_run(project)
    payload = lifecycle_payload(project, "PreCompact", trigger="auto")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    assert set(parsed) == {"additionalContext"}
    ledger = parsed["additionalContext"]
    assert ledger.startswith("[verification-gate] evidence ledger (session: sess-life)")
    assert "trigger: auto" in ledger
    assert "evidence records: 2" in ledger
    assert ledger.count("test_run: pytest -q (observed_tool_result)") == 2
    assert len(ledger) <= 10000
    assert out_text.count("\n") == 1

    records = load_records(project)
    assert len(records) == 3
    record = records[-1]
    assert record["type"] == "context_summary"
    assert record["origin"] == "hook:claude-code.pre-compact"
    assert record["notes"] == "captured by Claude Code PreCompact hook"
    assert record["details"]["trigger"] == "auto"
    assert record["details"]["session_id"] == "sess-life"
    assert record["details"]["evidence_count"] == 2
    assert record["details"]["assessment_count"] == 0
    stored_ledger = record["details"]["ledger"]
    assert stored_ledger == ledger[:5000]
    assert stored_ledger.startswith("[verification-gate] evidence ledger")
    assert len(stored_ledger) <= 5000


def test_pre_compact_without_evidence_still_emits_ledger(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(project, "PreCompact", trigger="manual")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    ledger = parsed["additionalContext"]
    assert "trigger: manual" in ledger
    assert "evidence records: 0" in ledger
    assert "session: sess-life" in ledger
    assert len(ledger) <= 10000
    records = load_records(project)
    assert len(records) == 1
    assert records[0]["details"]["evidence_count"] == 0


def test_post_compact_records_summary_and_advises(project: SimpleNamespace) -> None:
    summary = "we refactored the parser and all 12 tests passed"
    payload = lifecycle_payload(project, "PostCompact", compact_summary=summary)
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    assert set(parsed) == {"systemMessage", "additionalContext"}
    assert "context compacted" in parsed["systemMessage"]
    assert "Verify any completion claims" in parsed["systemMessage"]

    records = load_records(project)
    assert len(records) == 1
    record = records[0]
    assert parsed["additionalContext"] == record["evidence_id"]
    assert record["type"] == "context_summary"
    assert record["provenance"] == "conversation_summary"
    assert record["origin"] == "hook:claude-code.post-compact"
    assert record["notes"] == "captured by Claude Code PostCompact hook"
    assert record["details"]["compact_summary"] == summary
    assert record["details"]["session_id"] == "sess-life"
    assert out_text.count("\n") == 1


def test_post_compact_truncates_oversized_summary(project: SimpleNamespace) -> None:
    summary = "x" * 6000
    payload = lifecycle_payload(project, "PostCompact", compact_summary=summary)
    code, parsed, _, err = invoke(project, payload)

    assert code == 0 and err == "" and parsed is not None
    record = load_records(project)[0]
    stored = record["details"]["compact_summary"]
    assert len(stored) == 5000
    assert stored == summary[:5000]
    assert summary not in json.dumps(record)


def test_post_compact_without_summary_is_silent(project: SimpleNamespace) -> None:
    payload = lifecycle_payload(project, "PostCompact")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# ------------------------------------------- Interrupt / StopFailure / cwd / worktree


SILENT_LIFECYCLE_EVENTS: dict[str, tuple[dict[str, Any], str, str, dict[str, Any]]] = {
    "Interrupt": (
        {},
        "hook:claude-code.interrupt",
        "captured by Claude Code Interrupt hook",
        {"interruption": True, "session_id": "sess-life"},
    ),
    "StopFailure": (
        {},
        "hook:claude-code.stop-failure",
        "captured by Claude Code StopFailure hook",
        {"stop_failure": True, "session_id": "sess-life"},
    ),
    "CwdChanged": (
        {"old_cwd": "/old/project"},
        "hook:claude-code.cwd-changed",
        "captured by Claude Code CwdChanged hook",
        {"cwd_changed": True, "old_cwd": "/old/project"},
    ),
    "DirectoryAdded": (
        {"directory": "/added/dir"},
        "hook:claude-code.directory-added",
        "captured by Claude Code DirectoryAdded hook",
        {"directory_added": True, "directory": "/added/dir"},
    ),
    "WorktreeCreate": (
        {"path": "/worktrees/wt", "branch": "feature/x"},
        "hook:claude-code.worktree-create",
        "captured by Claude Code WorktreeCreate hook",
        {"worktree_create": True, "path": "/worktrees/wt", "branch": "feature/x"},
    ),
    "WorktreeRemove": (
        {"path": "/worktrees/wt"},
        "hook:claude-code.worktree-remove",
        "captured by Claude Code WorktreeRemove hook",
        {"worktree_remove": True, "path": "/worktrees/wt"},
    ),
}


@pytest.mark.parametrize(
    ("event", "extra", "origin", "notes", "expected_details"),
    [
        pytest.param(event, values[0], values[1], values[2], values[3], id=event)
        for event, values in SILENT_LIFECYCLE_EVENTS.items()
    ],
)
def test_lifecycle_events_record_context_summary_and_stay_silent(
    project: SimpleNamespace,
    event: str,
    extra: dict[str, Any],
    origin: str,
    notes: str,
    expected_details: dict[str, Any],
) -> None:
    payload = lifecycle_payload(project, event, **extra)
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""

    records = load_records(project)
    assert len(records) == 1
    record = records[0]
    assert record["type"] == "context_summary"
    assert record["provenance"] == "conversation_summary"
    assert record["origin"] == origin
    assert record["notes"] == notes
    assert record["session_id"] == "sess-life"
    for key, value in expected_details.items():
        assert record["details"][key] == value


def test_cwd_changed_records_the_new_working_directory(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(project, "CwdChanged", old_cwd="/old/project")
    code, _, _, err = invoke(project, payload)

    assert code == 0 and err == ""
    details = load_records(project)[0]["details"]
    assert details["new_cwd"] == str(project.root)


# ------------------------------------------------------------------------ disabled


@pytest.mark.parametrize("event", [pytest.param(event, id=event) for event in EVENT_FIELDS])
def test_disabled_mode_reads_writes_and_prints_nothing(
    project: SimpleNamespace, event: str
) -> None:
    class ExplodingInput:
        def read(self, *_args: Any) -> str:
            raise AssertionError("disabled mode must not read stdin")

    code, parsed, out_text, err = invoke(
        project, mode=MODE_DISABLED, stdin=ExplodingInput(), event=event
    )
    assert code == 0
    assert parsed is None and out_text == "" and err == ""

    # A real payload for the same event must also be ignored without touching state.
    payload = lifecycle_payload(project, event, **EVENT_FIELDS[event])
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_DISABLED)
    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# ------------------------------------------------------------------ fail-open input


@pytest.mark.parametrize(
    ("raw", "expected_fragment"),
    [
        ("{not json", "invalid JSON"),
        ("", "empty hook payload"),
        ("   \n", "empty hook payload"),
        ("[1, 2, 3]", "must be a JSON object"),
        ('{"session_id": "sess-life"}', "hook_event_name"),
        ('{"hook_event_name": 12}', "hook_event_name"),
        ('{"hook_event_name": "SessionStart", "source": NaN}', "invalid JSON"),
    ],
)
def test_malformed_lifecycle_payloads_fail_open_with_stderr_only(
    project: SimpleNamespace, raw: str, expected_fragment: str
) -> None:
    for mode in (MODE_ADVISORY, MODE_STRICT):
        code, parsed, out_text, err = invoke(project, raw=raw, mode=mode)
        assert code == 0
        assert parsed is None
        assert out_text == ""
        assert err.startswith("verification-gate hook:")
        assert expected_fragment in err
        assert "failing open" in err
        assert "Traceback" not in err
        assert err.count("\n") == 1
    assert not project.state.exists()


def test_oversized_lifecycle_payload_fails_open(project: SimpleNamespace) -> None:
    raw = (
        '{"hook_event_name":"SessionStart","source":"startup","pad":"'
        + ("x" * (MAX_STDIN_BYTES + 16))
        + '"}'
    )
    code, parsed, out_text, err = invoke(project, raw=raw)

    assert code == 0
    assert parsed is None and out_text == ""
    assert "exceeds" in err and "failing open" in err
    assert not project.state.exists()


def test_unknown_event_name_is_ignored_silently(project: SimpleNamespace) -> None:
    # Documented adapter policy: an unknown string event is a no-op, not a diagnostic.
    payload = lifecycle_payload(project, "MessageDisplay")
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# ---------------------------------------------------------------------- event override


def test_run_hook_event_override_dispatches_a_new_event(
    project: SimpleNamespace,
) -> None:
    # The payload's own event name is unsupported; the override drives dispatch.
    payload = lifecycle_payload(
        project,
        "MessageDisplay",
        tool_calls=[{"tool_name": "Bash"}, {"tool_name": "Read"}],
    )
    code, parsed, out_text, err = invoke(project, payload, event="PostToolBatch")

    assert code == 0 and err == ""
    assert parsed is not None
    assert parsed["hookSpecificOutput"]["hookEventName"] == "PostToolBatch"
    record = load_records(project)[0]
    assert record["origin"] == "hook:claude-code.post-tool-batch"
    assert record["details"]["batch_size"] == 2


def test_run_hook_event_override_works_without_a_payload_event_name(
    project: SimpleNamespace,
) -> None:
    payload = {
        "session_id": "sess-life",
        "cwd": str(project.root),
        "old_cwd": "/old/project",
    }
    code, parsed, out_text, err = invoke(project, payload, event="CwdChanged")

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    record = load_records(project)[0]
    assert record["origin"] == "hook:claude-code.cwd-changed"


def test_run_hook_event_override_with_unknown_event_is_silent(
    project: SimpleNamespace,
) -> None:
    payload = lifecycle_payload(project, "SessionStart", source="startup")
    code, parsed, out_text, err = invoke(project, payload, event="NotARealEvent")

    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# ----------------------------------------------------------------------- CLI --event


def test_cli_event_option_dispatches_session_start(project: SimpleNamespace) -> None:
    stdin = json.dumps({"session_id": "sess-life", "cwd": str(project.root), "source": "startup"})
    proc = run_cli_hook(project, "--event", "session-start", "--mode", "advisory", stdin=stdin)

    assert proc.returncode == 0
    assert proc.stderr == ""
    assert proc.stdout.count("\n") == 1
    parsed = json.loads(proc.stdout)
    assert set(parsed) == {"systemMessage", "additionalContext"}
    assert "evidence contract is active" in parsed["systemMessage"]
    record = load_records(project)[0]
    assert record["origin"] == "hook:claude-code.session-start"
    assert record["details"]["session_source"] == "startup"
    assert parsed["additionalContext"] == record["evidence_id"]


def test_cli_event_option_dispatches_post_tool_batch(project: SimpleNamespace) -> None:
    stdin = json.dumps(
        {
            "session_id": "sess-life",
            "cwd": str(project.root),
            "tool_calls": [{"tool_name": "Bash"}],
        }
    )
    proc = run_cli_hook(project, "--event", "post-tool-batch", stdin=stdin)

    assert proc.returncode == 0
    assert proc.stderr == ""
    parsed = json.loads(proc.stdout)
    assert parsed["hookSpecificOutput"]["hookEventName"] == "PostToolBatch"
    record = load_records(project)[0]
    assert record["origin"] == "hook:claude-code.post-tool-batch"
    assert record["details"] == {"batch_size": 1, "tool_names": ["Bash"]}


def test_cli_disabled_mode_is_silent_for_lifecycle_events(
    project: SimpleNamespace,
) -> None:
    proc = run_cli_hook(project, "--event", "interrupt", "--mode", "disabled", stdin="")

    assert proc.returncode == 0
    assert proc.stdout == ""
    assert proc.stderr == ""
    assert not project.state.exists()


# ------------------------------------------------- Stop / SubagentStop strict regression


@pytest.mark.parametrize("event", ["Stop", "SubagentStop"])
def test_stop_events_strict_blocking_still_works(
    project: SimpleNamespace, event: str
) -> None:
    extra: dict[str, Any] = {"agent_id": "agent-regress"} if event == "SubagentStop" else {}
    payload = lifecycle_payload(
        project, event, last_assistant_message="All tests passed.", **extra
    )
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_STRICT)

    assert code == 0 and err == ""
    assert out_text.count("\n") == 1
    assert parsed is not None
    assert parsed["decision"] == "block"
    assert "systemMessage" not in parsed
    reason = parsed["reason"]
    assert "cannot stop" in reason
    assert "tests_passed" in reason
    assert f"block 1 of {DEFAULT_STOP_BLOCK_CAP}" in reason
    if event == "SubagentStop":
        assert "subagent" in reason

    # Trusted evidence in the same session verifies the claim and unblocks the stop.
    seed_test_run(project)
    clean = lifecycle_payload(
        project, event, last_assistant_message="All 12 tests passed.", **extra
    )
    code, parsed, out_text, err = invoke(project, clean, mode=MODE_STRICT)
    assert code == 0 and err == ""
    assert parsed is None and out_text == ""
