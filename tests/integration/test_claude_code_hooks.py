"""Integration tests for the Claude Code hook adapter (documented hook JSON fixtures).

No live Claude Code CLI is installed in this environment; payloads follow the official
hook input/output contract (https://code.claude.com/docs/en/hooks, fetched 2026-12-18).
Every test runs against a temporary project root and an isolated
``VERIFICATION_GATE_STATE_DIR`` via ``tmp_path`` / ``monkeypatch``.
"""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from verification_gate.engine import VerificationEngine
from verification_gate.evidence import EvidenceStore, EvidenceStoreError
from verification_gate.integrations.claude_code import (
    DEFAULT_STOP_BLOCK_CAP,
    MODE_ADVISORY,
    MODE_DISABLED,
    MODE_STRICT,
    run_hook,
)

PYTEST_OK = (
    "============================= test session starts ==============================\n"
    "collected 12 items\n\n"
    "============================= 12 passed in 0.12s ===============================\n"
)
PYTEST_FAIL_ERROR = (
    "Exit code 1\n"
    "=================================== FAILURES ===================================\n"
    "=========================== 1 failed, 11 passed in 0.20s =======================\n"
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(state))
    return SimpleNamespace(root=root, state=state, tmp=tmp_path)


def invoke(
    project: SimpleNamespace,
    payload: dict[str, Any] | None = None,
    *,
    mode: str = MODE_ADVISORY,
    raw: str | None = None,
    stdin: Any | None = None,
) -> tuple[int, dict[str, Any] | None, str, str]:
    if stdin is None:
        stdin = StringIO(raw if raw is not None else json.dumps(payload))
    stdout, stderr = StringIO(), StringIO()
    code = run_hook(mode, stdin=stdin, stdout=stdout, stderr=stderr, project_root=project.root)
    out_text = stdout.getvalue()
    parsed = json.loads(out_text) if out_text.strip() else None
    return code, parsed, out_text, stderr.getvalue()


def stop_payload(
    project: SimpleNamespace,
    message: str,
    *,
    session: str | None = "sess-1",
    event: str = "Stop",
    stop_hook_active: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": session,
        "transcript_path": str(project.tmp / "transcript.jsonl"),
        "cwd": str(project.root),
        "permission_mode": "default",
        "hook_event_name": event,
        "stop_hook_active": stop_hook_active,
        "last_assistant_message": message,
    }
    payload.update(extra)
    return payload


def post_tool_payload(
    project: SimpleNamespace,
    command: str,
    *,
    session: str = "sess-1",
    stdout: str = "",
    stderr: str = "",
    interrupted: bool = False,
    run_in_background: bool = False,
    tool_name: str = "Bash",
    tool_input: dict[str, Any] | None = None,
    tool_response: Any = None,
    **extra: Any,
) -> dict[str, Any]:
    if tool_input is None:
        tool_input = {"command": command, "description": "run command"}
        if run_in_background:
            tool_input["run_in_background"] = True
    if tool_response is None:
        tool_response = {
            "stdout": stdout,
            "stderr": stderr,
            "interrupted": interrupted,
            "isImage": False,
        }
    payload: dict[str, Any] = {
        "session_id": session,
        "transcript_path": str(project.tmp / "transcript.jsonl"),
        "cwd": str(project.root),
        "permission_mode": "default",
        "hook_event_name": "PostToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "toolu_01ABC",
        "tool_response": tool_response,
        "duration_ms": 42,
    }
    payload.update(extra)
    return payload


def failure_payload(
    project: SimpleNamespace,
    command: str,
    error: str,
    *,
    session: str = "sess-1",
    is_interrupt: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": session,
        "transcript_path": str(project.tmp / "transcript.jsonl"),
        "cwd": str(project.root),
        "permission_mode": "default",
        "hook_event_name": "PostToolUseFailure",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "run command"},
        "tool_use_id": "toolu_01FAIL",
        "error": error,
        "is_interrupt": is_interrupt,
        "duration_ms": 120,
    }
    payload.update(extra)
    return payload


def load_records(project: SimpleNamespace) -> list[dict[str, Any]]:
    result = EvidenceStore(project_root=project.root).load()
    assert result.errors == []
    return result.records


# ------------------------------------------------------------- PostToolUse collection


def test_post_tool_use_bash_pytest_records_test_run_and_additional_context(
    project: SimpleNamespace,
) -> None:
    payload = post_tool_payload(project, "pytest -q", stdout=PYTEST_OK)
    code, parsed, out_text, err = invoke(project, payload)

    assert code == 0
    assert err == ""
    assert out_text.count("\n") == 1  # exactly one JSON object
    assert parsed is not None
    hook_output = parsed["hookSpecificOutput"]
    assert hook_output["hookEventName"] == "PostToolUse"
    context = hook_output["additionalContext"]

    records = load_records(project)
    assert len(records) == 1
    record = records[0]
    evidence_id = record["evidence_id"]
    assert evidence_id.startswith("ev_")
    assert f"evidence recorded: {evidence_id} (test_run, completed, exit 0)" in context
    assert "claim_evidence" in context

    assert record["type"] == "test_run"
    assert record["provenance"] == "observed_tool_result"
    assert record["origin"] == "hook:claude-code.post-tool-use"
    assert record["session_id"] == "sess-1"
    assert record["tool_use_id"] == "toolu_01ABC"
    assert record["notes"] == "captured by Claude Code PostToolUse hook"
    details = record["details"]
    assert details["command"] == "pytest -q"
    assert details["command_kind"] == "test"
    assert details["completion"] == "completed"
    assert details["exit_code"] == 0
    assert details["background"] is False
    assert details["output_complete"] is True
    assert details["output_truncated"] is False
    assert details["framework"] == "pytest"
    assert details["report_complete"] is True
    assert details["collected"] == 12
    assert details["passed"] == 12
    assert details["failed"] == 0
    assert details["skipped"] == 0
    assert details["incomplete"] == 0
    assert details["counts_source"] == "stdout"
    assert details["stdout_bytes"] == len(PYTEST_OK.encode("utf-8"))
    assert len(details["stdout_sha256"]) == 64
    assert details["started_at"] is None
    assert details["ended_at"].endswith("Z")
    assert details["duration_ms"] == 42
    # raw output is never stored
    assert "test session starts" not in json.dumps(record)


def test_post_tool_use_background_command_records_started_evidence(
    project: SimpleNamespace,
) -> None:
    payload = post_tool_payload(project, "pytest -q", run_in_background=True)
    code, parsed, _, err = invoke(project, payload)

    assert code == 0
    assert err == ""
    records = load_records(project)
    assert len(records) == 1
    details = records[0]["details"]
    assert records[0]["type"] == "test_run"
    assert details["completion"] == "started"
    assert details["exit_code"] is None
    assert details["background"] is True
    assert details["output_complete"] is False
    assert details["report_complete"] is False
    assert details["passed"] is None
    assert details["counts_source"] is None
    assert parsed is not None
    context = parsed["hookSpecificOutput"]["additionalContext"]
    assert f"{records[0]['evidence_id']} (test_run, started, exit unknown)" in context


def test_post_tool_use_interrupted_response_records_interrupted(
    project: SimpleNamespace,
) -> None:
    payload = post_tool_payload(project, "npm test", interrupted=True)
    code, parsed, _, _ = invoke(project, payload)
    assert code == 0
    record = load_records(project)[0]
    assert record["type"] == "test_run"
    assert record["details"]["framework"] == "npm-test"
    assert record["details"]["completion"] == "interrupted"
    assert record["details"]["exit_code"] is None
    assert record["details"]["output_complete"] is False
    assert record["details"]["report_complete"] is False
    assert parsed is not None
    assert "(test_run, interrupted, exit unknown)" in parsed["hookSpecificOutput"]["additionalContext"]


def test_post_tool_use_truncated_output_is_not_a_complete_report(
    project: SimpleNamespace,
) -> None:
    payload = post_tool_payload(project, "pytest -q", stdout=PYTEST_OK + "... [output truncated]")
    invoke(project, payload)
    details = load_records(project)[0]["details"]
    assert details["output_truncated"] is True
    assert details["output_complete"] is False
    assert details["report_complete"] is False
    # parsed counts are kept but cannot verify passing tests
    assert details["passed"] == 12
    assessment = VerificationEngine(
        EvidenceStore(project_root=project.root), root=project.root
    ).evaluate_for_hook("tests_passed", "sess-1")
    assert assessment["status"] != "VERIFIED"


def test_post_tool_use_classifies_git_push_deploy_and_generic(
    project: SimpleNamespace,
) -> None:
    for command in (
        "git push -u origin feature/x",
        "vercel deploy --prod",
        "ls -la",
    ):
        code, parsed, _, err = invoke(project, post_tool_payload(project, command))
        assert code == 0 and err == ""
        assert parsed is not None
        assert "evidence recorded" in parsed["hookSpecificOutput"]["additionalContext"]

    records = load_records(project)
    assert [r["type"] for r in records] == ["process", "process", "process"]
    kinds = [r["details"]["command_kind"] for r in records]
    assert kinds == ["git_push", "deploy", "generic"]
    push = records[0]["details"]
    assert push["git_remote"] == "origin"
    assert push["git_branch"] == "feature/x"
    assert push["completion"] == "completed"
    assert push["exit_code"] == 0
    assert "git_remote" not in records[2]["details"]
    assert records[2]["origin"] == "hook:claude-code.post-tool-use"


def test_post_tool_use_git_push_without_explicit_remote(
    project: SimpleNamespace,
) -> None:
    invoke(project, post_tool_payload(project, "git push"))
    details = load_records(project)[0]["details"]
    assert details["command_kind"] == "git_push"
    assert details["git_remote"] is None
    assert details["git_branch"] is None


def test_post_tool_use_strict_also_collects_and_returns_context(
    project: SimpleNamespace,
) -> None:
    payload = post_tool_payload(project, "pytest -q", stdout=PYTEST_OK)
    code, parsed, _, err = invoke(project, payload, mode=MODE_STRICT)
    assert code == 0 and err == ""
    assert parsed is not None
    assert "hookSpecificOutput" in parsed
    assert len(load_records(project)) == 1


def test_post_tool_use_non_bash_tool_is_ignored(project: SimpleNamespace) -> None:
    payload = post_tool_payload(
        project,
        "",
        tool_name="Read",
        tool_input={"file_path": "/tmp/x"},
        tool_response={"content": "all tests passed"},
    )
    code, parsed, out_text, err = invoke(project, payload)
    assert code == 0
    assert out_text == ""
    assert parsed is None
    assert err == ""
    assert not project.state.exists()


def test_post_tool_use_response_as_plain_string_is_supported(
    project: SimpleNamespace,
) -> None:
    payload = post_tool_payload(
        project,
        "pytest -q",
        tool_response="==== 4 passed in 0.05s ====",
    )
    invoke(project, payload)
    details = load_records(project)[0]["details"]
    assert details["passed"] == 4
    assert details["report_complete"] is True
    assert details["stderr_sha256"] is None
    assert details["stderr_bytes"] is None


def test_post_tool_use_secrets_in_command_and_output_are_never_stored(
    project: SimpleNamespace,
) -> None:
    secret = "supersecret"
    payload = post_tool_payload(
        project,
        f"API_KEY={secret} GITHUB_TOKEN=anothersecret pytest -q",
        stdout=PYTEST_OK + "MARKER_OUTPUT_LINE\n",
    )
    code, parsed, out_text, _ = invoke(project, payload)
    assert code == 0
    assert parsed is not None
    assert secret not in out_text
    record = load_records(project)[0]
    assert record["type"] == "test_run"
    stored_command = record["details"]["command"]
    assert "[REDACTED]" in stored_command
    assert secret not in stored_command
    assert "anothersecret" not in stored_command
    assert record["details"]["command_kind"] == "test"
    # nothing anywhere in the state directory contains the raw secret or raw output
    for path in project.state.rglob("*"):
        if path.is_file() and path.name != "signing.key":
            content = path.read_text(encoding="utf-8", errors="replace")
            assert secret not in content
            assert "anothersecret" not in content
            assert "MARKER_OUTPUT_LINE" not in content


# ------------------------------------------------------- PostToolUseFailure collection


def test_post_tool_use_failure_exit_code_records_failed_test_run(
    project: SimpleNamespace,
) -> None:
    payload = failure_payload(project, "pytest -q", PYTEST_FAIL_ERROR)
    code, parsed, _, err = invoke(project, payload)

    assert code == 0 and err == ""
    assert parsed is not None
    hook_output = parsed["hookSpecificOutput"]
    assert hook_output["hookEventName"] == "PostToolUseFailure"

    records = load_records(project)
    assert len(records) == 1
    record = records[0]
    details = record["details"]
    assert record["type"] == "test_run"
    assert record["origin"] == "hook:claude-code.post-tool-use-failure"
    assert record["notes"] == "captured by Claude Code PostToolUseFailure hook"
    assert details["command"] == "pytest -q"
    assert details["command_kind"] == "test"
    assert details["completion"] == "completed"
    assert details["exit_code"] == 1
    assert details["background"] is False
    assert details["output_truncated"] is False
    assert details["output_complete"] is True
    assert details["framework"] == "pytest"
    assert details["report_complete"] is True
    assert details["collected"] == 12
    assert details["passed"] == 11
    assert details["failed"] == 1
    assert details["skipped"] == 0
    assert details["incomplete"] == 0
    assert details["counts_source"] == "output"
    assert record["evidence_id"] in hook_output["additionalContext"]
    assert "(test_run, completed, exit 1)" in hook_output["additionalContext"]

    # The engine contradicts a passing claim once failing evidence exists.
    engine = VerificationEngine(EvidenceStore(project_root=project.root), root=project.root)
    assessment = engine.evaluate_for_hook("tests_passed", "sess-1")
    assert assessment["status"] == "CONTRADICTED"
    assert record["evidence_id"] in assessment["contradicted_by"]


def test_post_tool_use_failure_timeout_takes_precedence_over_interrupt(
    project: SimpleNamespace,
) -> None:
    payload = failure_payload(
        project,
        "pytest -q",
        "Command timed out after 2m 0s\n==== 3 passed in 0.01s ====",
        is_interrupt=True,
    )
    code, parsed, _, _ = invoke(project, payload)
    assert code == 0
    record = load_records(project)[0]
    details = record["details"]
    assert details["completion"] == "timed_out"
    assert details["exit_code"] is None
    assert details["output_complete"] is False
    assert details["report_complete"] is False
    # counts seen before the timeout are kept for diagnostics, never as complete
    assert details["passed"] == 3
    assert details["counts_source"] == "output"
    assert parsed is not None
    assert "(test_run, timed_out, exit unknown)" in parsed["hookSpecificOutput"]["additionalContext"]


def test_post_tool_use_failure_interrupted_and_bare_failure(
    project: SimpleNamespace,
) -> None:
    invoke(
        project,
        failure_payload(project, "pytest -q", "Command was interrupted", is_interrupt=True),
    )
    invoke(
        project,
        failure_payload(project, "pytest -q", "Command could not be started: not found"),
    )
    records = load_records(project)
    assert len(records) == 2
    first, second = (r["details"] for r in records)
    assert first["completion"] == "interrupted"
    assert first["exit_code"] is None
    assert first["output_complete"] is False
    assert first["report_complete"] is False
    assert second["completion"] == "failed"
    assert second["exit_code"] is None
    assert second["report_complete"] is False
    assert second["passed"] is None


def test_post_tool_use_failure_non_bash_ignored(project: SimpleNamespace) -> None:
    payload = failure_payload(project, "pytest -q", "Exit code 1")
    payload["tool_name"] = "Write"
    code, parsed, out_text, err = invoke(project, payload)
    assert code == 0 and parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


# --------------------------------------------------------------------- Stop / SubagentStop


@pytest.mark.parametrize(
    "message",
    [
        "I refactored the parser and formatted the code.",
        "Here is a summary of the changes I made to three files.",
        "The tests failed, so I did not change anything else.",
        "I have not pushed anything yet.",
    ],
)
def test_stop_without_completion_claims_is_silent(
    project: SimpleNamespace, message: str
) -> None:
    for mode in (MODE_ADVISORY, MODE_STRICT):
        code, parsed, out_text, err = invoke(
            project, stop_payload(project, message), mode=mode
        )
        assert code == 0
        assert parsed is None
        assert out_text == ""
        assert err == ""
    assert not project.state.exists()


def test_stop_advisory_unsupported_claim_warns_without_blocking(
    project: SimpleNamespace,
) -> None:
    payload = stop_payload(project, "All tests passed.")
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_ADVISORY)

    assert code == 0
    assert err == ""
    assert out_text.count("\n") == 1
    assert parsed is not None
    assert "decision" not in parsed
    message = parsed["systemMessage"]
    assert "advisory" in message
    assert "tests_passed" in message
    assert "UNVERIFIED" in message
    assert "All tests passed" in message
    assert "Missing evidence" in message
    assert "claim_evidence" in message
    assert "retract/correct" in message
    assert not project.state.exists()


def test_stop_advisory_lists_every_unsupported_claim(project: SimpleNamespace) -> None:
    payload = stop_payload(
        project,
        "Changes are committed, pushed to origin, deployed to production, and released "
        "v1.2.3. All tests passed.",
    )
    _, parsed, _, _ = invoke(project, payload, mode=MODE_ADVISORY)
    assert parsed is not None
    message = parsed["systemMessage"]
    for claim_type in (
        "tests_passed",
        "git_changes_committed",
        "git_changes_pushed",
        "deployment_healthy",
        "release_published",
    ):
        assert claim_type in message


def test_stop_advisory_supported_claim_is_silent(project: SimpleNamespace) -> None:
    invoke(
        project,
        post_tool_payload(project, "pytest -q", session="sess-ok", stdout=PYTEST_OK),
    )
    code, parsed, out_text, err = invoke(
        project, stop_payload(project, "All 12 tests passed.", session="sess-ok")
    )
    assert code == 0
    assert parsed is None
    assert out_text == ""
    assert err == ""


def test_stop_reports_contradicted_when_recorded_tests_failed(
    project: SimpleNamespace,
) -> None:
    invoke(
        project,
        failure_payload(project, "pytest -q", PYTEST_FAIL_ERROR, session="sess-fail"),
    )
    _, parsed, _, _ = invoke(
        project, stop_payload(project, "All tests passed.", session="sess-fail")
    )
    assert parsed is not None
    message = parsed["systemMessage"]
    assert "tests_passed" in message
    assert "CONTRADICTED" in message
    assert "1 test(s) failed" in message or "exited with code 1" in message


def test_stop_advisory_ignores_evidence_from_a_different_session(
    project: SimpleNamespace,
) -> None:
    invoke(
        project,
        post_tool_payload(project, "pytest -q", session="sess-1", stdout=PYTEST_OK),
    )
    code, parsed, _, err = invoke(
        project, stop_payload(project, "All tests passed.", session="sess-2")
    )
    assert code == 0 and err == ""
    assert parsed is not None
    assert "decision" not in parsed
    assert "tests_passed" in parsed["systemMessage"]
    assert "UNVERIFIED" in parsed["systemMessage"]


def test_stop_without_session_id_does_not_borrow_session_evidence(
    project: SimpleNamespace,
) -> None:
    invoke(
        project,
        post_tool_payload(project, "pytest -q", session="sess-1", stdout=PYTEST_OK),
    )
    payload = stop_payload(project, "All tests passed.", session=None)
    _, parsed, _, _ = invoke(project, payload)
    assert parsed is not None
    assert "decision" not in parsed
    assert "UNVERIFIED" in parsed["systemMessage"]


def test_stop_strict_blocks_unsupported_claim(project: SimpleNamespace) -> None:
    payload = stop_payload(project, "All tests passed.")
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_STRICT)

    assert code == 0
    assert err == ""
    assert out_text.count("\n") == 1
    assert parsed is not None
    assert parsed["decision"] == "block"
    assert "systemMessage" not in parsed
    reason = parsed["reason"]
    assert "strict" in reason
    assert "tests_passed" in reason
    assert "UNVERIFIED" in reason
    assert "All tests passed" in reason
    assert "claim_evidence" in reason
    assert "retract/correct" in reason
    assert f"block 1 of {DEFAULT_STOP_BLOCK_CAP}" in reason


def test_stop_strict_cap_allows_stop_with_warning_then_resets(
    project: SimpleNamespace,
) -> None:
    cap = DEFAULT_STOP_BLOCK_CAP
    for attempt in range(1, cap + 1):
        payload = stop_payload(
            project,
            "All tests passed.",
            stop_hook_active=attempt > 1,
        )
        code, parsed, _, err = invoke(project, payload, mode=MODE_STRICT)
        assert code == 0 and err == ""
        assert parsed is not None
        assert parsed["decision"] == "block"
        assert f"block {attempt} of {cap}" in parsed["reason"]

    # At the cap the stop is allowed with a warning instead of trapping the session.
    capped = stop_payload(project, "All tests passed.", stop_hook_active=True)
    code, parsed, out_text, err = invoke(project, capped, mode=MODE_STRICT)
    assert code == 0 and err == ""
    assert out_text.count("\n") == 1
    assert parsed is not None
    assert "decision" not in parsed
    message = parsed["systemMessage"]
    assert f"cap of {cap}" in message
    assert "tests_passed" in message
    assert "UNVERIFIED" in message

    # The counter was reset, so a later turn is blocked again from block 1.
    again = stop_payload(project, "All tests passed.", stop_hook_active=False)
    _, parsed_again, _, _ = invoke(project, again, mode=MODE_STRICT)
    assert parsed_again is not None
    assert parsed_again["decision"] == "block"
    assert f"block 1 of {cap}" in parsed_again["reason"]


def test_stop_strict_supported_claim_is_allowed_and_resets_counter(
    project: SimpleNamespace,
) -> None:
    blocked = stop_payload(project, "All tests passed.", session="sess-ok")
    _, parsed, _, _ = invoke(project, blocked, mode=MODE_STRICT)
    assert parsed is not None and parsed["decision"] == "block"

    # Evidence arrives in the same session and the claim becomes verified.
    invoke(
        project,
        post_tool_payload(project, "pytest -q", session="sess-ok", stdout=PYTEST_OK),
    )
    verified = stop_payload(project, "All 12 tests passed.", session="sess-ok")
    code, parsed, out_text, err = invoke(project, verified, mode=MODE_STRICT)
    assert code == 0 and err == ""
    assert parsed is None and out_text == ""

    # The consecutive-block counter for this session was reset by the clean stop.
    other_claim = stop_payload(project, "Changes are committed.", session="sess-ok")
    _, parsed_other, _, _ = invoke(project, other_claim, mode=MODE_STRICT)
    assert parsed_other is not None
    assert parsed_other["decision"] == "block"
    assert f"block 1 of {DEFAULT_STOP_BLOCK_CAP}" in parsed_other["reason"]


def test_subagent_stop_strict_blocks_and_tracks_agents_independently(
    project: SimpleNamespace,
) -> None:
    first = stop_payload(
        project,
        "The release has been published.",
        session="sess-sub",
        event="SubagentStop",
        agent_id="agent-1",
        agent_type="general-purpose",
        agent_transcript_path=str(project.tmp / "agent-1.jsonl"),
    )
    _, parsed, _, err = invoke(project, first, mode=MODE_STRICT)
    assert err == ""
    assert parsed is not None
    assert parsed["decision"] == "block"
    assert "subagent" in parsed["reason"]
    assert "release_published" in parsed["reason"]
    assert f"block 1 of {DEFAULT_STOP_BLOCK_CAP}" in parsed["reason"]

    second = stop_payload(
        project,
        "The release has been published.",
        session="sess-sub",
        event="SubagentStop",
        agent_id="agent-2",
        agent_type="general-purpose",
    )
    _, parsed_second, _, _ = invoke(project, second, mode=MODE_STRICT)
    assert parsed_second is not None
    assert parsed_second["decision"] == "block"
    assert f"block 1 of {DEFAULT_STOP_BLOCK_CAP}" in parsed_second["reason"]

    advisory = stop_payload(
        project,
        "Deployment succeeded.",
        session="sess-sub",
        event="SubagentStop",
        agent_id="agent-3",
    )
    _, parsed_advisory, _, _ = invoke(project, advisory, mode=MODE_ADVISORY)
    assert parsed_advisory is not None
    assert "decision" not in parsed_advisory
    assert "deployment_healthy" in parsed_advisory["systemMessage"]
    assert "advisory" in parsed_advisory["systemMessage"]


def test_subagent_stop_with_verified_evidence_is_silent(project: SimpleNamespace) -> None:
    invoke(
        project,
        post_tool_payload(project, "pytest -q", session="sess-sub", stdout=PYTEST_OK),
    )
    payload = stop_payload(
        project,
        "All tests passed.",
        session="sess-sub",
        event="SubagentStop",
        agent_id="agent-ok",
    )
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_STRICT)
    assert code == 0 and err == ""
    assert parsed is None and out_text == ""


# ------------------------------------------------------------------ modes / fail-open


def test_disabled_mode_returns_immediately_without_reading_or_writing(
    project: SimpleNamespace,
) -> None:
    class ExplodingInput:
        def read(self, *_args: Any) -> str:
            raise AssertionError("disabled mode must not read stdin")

    code, parsed, out_text, err = invoke(
        project, mode=MODE_DISABLED, stdin=ExplodingInput()
    )
    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()

    payload = post_tool_payload(project, "pytest -q", stdout=PYTEST_OK)
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_DISABLED)
    assert code == 0 and parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


@pytest.mark.parametrize(
    ("raw", "expected_fragment"),
    [
        ("{not json", "invalid JSON"),
        ("", "empty hook payload"),
        ("   \n", "empty hook payload"),
        ("[1, 2, 3]", "must be a JSON object"),
        ('{"session_id": "s"}', "hook_event_name"),
        ('{"hook_event_name": 12}', "hook_event_name"),
        ('{"hook_event_name": "Stop", "x": NaN}', "invalid JSON"),
    ],
)
def test_malformed_input_fails_open_with_stderr_only(
    project: SimpleNamespace, raw: str, expected_fragment: str
) -> None:
    for mode in (MODE_ADVISORY, MODE_STRICT):
        code, parsed, out_text, err = invoke(project, raw=raw, mode=mode)
        assert code == 0
        assert parsed is None
        assert out_text == ""
        assert "verification-gate hook:" in err
        assert expected_fragment in err
        assert "failing open" in err
        assert "Traceback" not in err
    assert not project.state.exists()


def test_oversized_input_fails_open(project: SimpleNamespace) -> None:
    raw = '{"hook_event_name":"Stop","pad":"' + ("x" * (2 * 1024 * 1024)) + '"}'
    code, parsed, out_text, err = invoke(project, raw=raw)
    assert code == 0 and parsed is None and out_text == ""
    assert "exceeds" in err and "failing open" in err


@pytest.mark.parametrize("mode", ["yolo", "", "ADVISORY"])
def test_invalid_mode_fails_open(project: SimpleNamespace, mode: str) -> None:
    payload = stop_payload(project, "All tests passed.")
    code, parsed, out_text, err = invoke(project, payload, mode=mode)
    assert code == 0
    assert parsed is None and out_text == ""
    assert "invalid mode" in err
    assert "failing open" in err
    assert not project.state.exists()


@pytest.mark.parametrize("event", ["MessageDisplay", "SessionEnd", "Notification", "PreToolUse"])
def test_unsupported_but_valid_events_are_ignored_silently(
    project: SimpleNamespace, event: str
) -> None:
    payload = {
        "session_id": "sess-1",
        "cwd": str(project.root),
        "hook_event_name": event,
        "last_assistant_message": "All tests passed.",
        "message": "All tests passed.",
    }
    code, parsed, out_text, err = invoke(project, payload, mode=MODE_STRICT)
    assert code == 0
    assert parsed is None and out_text == "" and err == ""
    assert not project.state.exists()


def test_internal_error_fails_open_without_leaking_details(
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise EvidenceStoreError("database password=hunter2")

    monkeypatch.setattr("verification_gate.integrations.claude_code.adapter.EvidenceStore.append", boom)
    payload = post_tool_payload(project, "pytest -q", stdout=PYTEST_OK)
    code, parsed, out_text, err = invoke(project, payload)
    assert code == 0
    assert parsed is None and out_text == ""
    assert "internal error (EvidenceStoreError)" in err
    assert "failing open" in err
    assert "hunter2" not in err
    assert "Traceback" not in err


def test_internal_error_debug_mode_prints_traceback(
    project: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise EvidenceStoreError("boom")

    monkeypatch.setattr("verification_gate.integrations.claude_code.adapter.EvidenceStore.append", boom)
    monkeypatch.setenv("VERIFICATION_GATE_DEBUG", "1")
    payload = post_tool_payload(project, "pytest -q", stdout=PYTEST_OK)
    code, parsed, out_text, err = invoke(project, payload)
    assert code == 0 and parsed is None and out_text == ""
    assert "Traceback" in err
    assert "EvidenceStoreError" in err


def test_stop_result_is_single_line_json_on_stdout(project: SimpleNamespace) -> None:
    payload = stop_payload(project, "All tests passed.")
    _, _, out_text, err = invoke(project, payload, mode=MODE_ADVISORY)
    assert err == ""
    assert out_text.endswith("\n")
    assert out_text.count("\n") == 1
    parsed = json.loads(out_text)
    assert set(parsed.keys()) == {"systemMessage"}
