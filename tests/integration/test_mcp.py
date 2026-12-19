"""Integration tests for the MCP server using a real stdio client and subprocess."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from verification_gate.evidence import EvidenceStore
from verification_gate.models import Provenance

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENV_PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
PYTHON = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable

CheckFn = Callable[[ClientSession, Any], Awaitable[Any]]


# --------------------------------------------------------------------- helpers


def _env(state_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["VERIFICATION_GATE_STATE_DIR"] = str(state_dir)
    for key in ("VERIFICATION_GATE_DEBUG", "VERIFICATION_GATE_ROOT", "VERIFICATION_GATE_BENCHMARKS"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _with_session(
    check: CheckFn,
    *,
    cwd: Path,
    state_dir: Path,
    env_extra: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> Any:
    params = StdioServerParameters(
        command=PYTHON,
        args=["-m", "verification_gate", "mcp"],
        cwd=str(cwd),
        env=_env(state_dir, env_extra),
    )

    async def runner() -> Any:
        with anyio.fail_after(timeout):
            async with (
                stdio_client(params) as (read, write),
                ClientSession(read, write) as session,
            ):
                init = await session.initialize()
                return await check(session, init)

    return anyio.run(runner)


def _text(result: Any) -> str:
    return "\n".join(str(getattr(block, "text", "")) for block in result.content)


def _ok_json(result: Any) -> Any:
    assert result.is_error is False, _text(result)
    assert result.content
    return json.loads(result.content[0].text)


def _error_text(result: Any) -> str:
    assert result.is_error is True, _text(result)
    assert result.content
    return _text(result)


def _claim(claim_type: str, parameters: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    submission: dict[str, Any] = {
        "schema_version": "1.0",
        "claim_type": claim_type,
        "subject": f"subject for {claim_type}",
        "requested_assertion": f"assertion for {claim_type}",
        "parameters": parameters,
        "evidence": [],
    }
    submission.update(overrides)
    return submission


@pytest.fixture()
def project(tmp_path: Path) -> SimpleNamespace:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    return SimpleNamespace(tmp=tmp_path, root=root, state=state)


# ----------------------------------------------------------------------- tests


def test_mcp_lists_tools_identity_and_contract_descriptions(project: SimpleNamespace) -> None:
    async def check(session: ClientSession, init: Any) -> None:
        assert init.server_info.name == "verification-gate"
        assert init.server_info.version == "0.3.0"
        instructions = init.instructions or ""
        assert "VERIFIED" in instructions and "claim_evidence" in instructions
        assert "stdout" in instructions and "stderr" in instructions

        tools = (await session.list_tools()).tools
        by_name = {tool.name: tool for tool in tools}
        assert set(by_name) >= {"claim_evidence", "get_claim", "list_evidence"}
        assert not ({"bash", "shell", "exec", "run_command", "write_file"} & set(by_name))

        claim = by_name["claim_evidence"]
        desc = claim.description or ""
        for needle in (
            "schema_version",
            '"1.0"',
            "claim_type",
            "subject",
            "requested_assertion",
            "parameters",
            "evidence_ref",
            "inline",
            "ignored",
            "engine computes",
            "VERIFIED",
            "allowed_to_claim",
            "rejected",
        ):
            assert needle in desc, needle
        assert claim.input_schema["required"] == ["submission"]
        assert claim.input_schema["properties"]["submission"]["type"] == "object"
        assert claim.annotations is not None
        assert claim.annotations.read_only_hint is False
        assert claim.annotations.destructive_hint is False
        assert claim.annotations.open_world_hint is False

        get_tool = by_name["get_claim"]
        assert get_tool.input_schema["required"] == ["claim_id"]
        assert get_tool.input_schema["properties"]["claim_id"]["type"] == "string"
        assert get_tool.annotations is not None
        assert get_tool.annotations.read_only_hint is True
        assert get_tool.annotations.destructive_hint is False
        assert "claim_id" in (get_tool.description or "")
        assert "Read-only" in (get_tool.description or "")

        list_tool = by_name["list_evidence"]
        assert set(list_tool.input_schema["properties"]) == {"limit", "session_id"}
        assert list_tool.input_schema.get("required", []) == []
        assert list_tool.annotations is not None
        assert list_tool.annotations.read_only_hint is True
        assert list_tool.annotations.destructive_hint is False
        list_desc = list_tool.description or ""
        assert "newest first" in list_desc
        assert "never" in list_desc
        assert "limit" in list_desc and "session_id" in list_desc

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_mcp_file_exists_verified_get_claim_and_persistence(project: SimpleNamespace) -> None:
    (project.root / "hello.txt").write_text("hi\n", encoding="utf-8")

    async def check(session: ClientSession, init: Any) -> str:
        submission = _claim(
            "file_exists",
            {"path": "hello.txt"},
            subject="hello.txt exists",
            requested_assertion="hello.txt is a regular file",
        )
        result = await session.call_tool("claim_evidence", {"submission": submission})
        assessment = _ok_json(result)
        assert assessment["status"] == "VERIFIED"
        assert assessment["supported"] is True
        assert assessment["allowed_to_claim"] is True
        assert assessment["schema_version"] == "1.0"
        assert assessment["claim_type"] == "file_exists"
        assert assessment["subject"] == "hello.txt exists"
        assert re.fullmatch(r"claim_[0-9a-f]{16,32}", assessment["claim_id"])
        assert assessment["requirements"] == {"path_exists": "satisfied", "regular_file": "satisfied"}
        considered = assessment["evidence_considered"]
        assert len(considered) == 1
        assert considered[0]["source"] == "validator"
        assert considered[0]["type"] == "filesystem"
        assert result.structured_content == assessment

        got = _ok_json(await session.call_tool("get_claim", {"claim_id": assessment["claim_id"]}))
        assert got == assessment

        second = _ok_json(await session.call_tool("claim_evidence", {"submission": submission}))
        assert second["claim_id"] != assessment["claim_id"]
        assert second["status"] == "VERIFIED"

        unknown = "claim_" + "0" * 24
        text = _error_text(await session.call_tool("get_claim", {"claim_id": unknown}))
        assert "claim not found" in text

        text = _error_text(await session.call_tool("get_claim", {"claim_id": "not-a-claim"}))
        assert "invalid claim_id" in text
        return str(assessment["claim_id"])

    claim_id = _with_session(check, cwd=project.root, state_dir=project.state)

    async def check_persisted(session: ClientSession, init: Any) -> None:
        got = _ok_json(await session.call_tool("get_claim", {"claim_id": claim_id}))
        assert got["claim_id"] == claim_id
        assert got["status"] == "VERIFIED"

    _with_session(check_persisted, cwd=project.root, state_dir=project.state)


def test_mcp_contradicted_and_unverified_statuses(project: SimpleNamespace) -> None:
    (project.root / "build").mkdir()

    async def check(session: ClientSession, init: Any) -> None:
        contradicted = _ok_json(
            await session.call_tool(
                "claim_evidence", {"submission": _claim("file_exists", {"path": "build"})}
            )
        )
        assert contradicted["status"] == "CONTRADICTED"
        assert contradicted["supported"] is False
        assert contradicted["allowed_to_claim"] is False
        assert contradicted["contradicted_by"]
        assert contradicted["requirements"] == {
            "path_exists": "contradicted",
            "regular_file": "contradicted",
        }

        unverified = _ok_json(
            await session.call_tool(
                "claim_evidence",
                {"submission": _claim("tests_passed", {"command": "pytest -q"})},
            )
        )
        assert unverified["status"] == "UNVERIFIED"
        assert unverified["supported"] is False
        assert unverified["allowed_to_claim"] is False
        assert unverified["missing_evidence"]
        assert unverified["claim_id"] != contradicted["claim_id"]

        got = _ok_json(await session.call_tool("get_claim", {"claim_id": unverified["claim_id"]}))
        assert got == unverified

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_mcp_invalid_and_forged_submissions_are_tool_errors(project: SimpleNamespace) -> None:
    async def check(session: ClientSession, init: Any) -> None:
        valid = _claim("file_exists", {"path": "hello.txt"})

        forged_result = await session.call_tool(
            "claim_evidence", {"submission": {**valid, "status": "VERIFIED"}}
        )
        text = _error_text(forged_result)
        assert "invalid claim submission" in text
        assert "status" in text
        assert "VERIFIED" not in text
        assert forged_result.structured_content is None

        text = _error_text(
            await session.call_tool("claim_evidence", {"submission": {**valid, "allowed_to_claim": True}})
        )
        assert "invalid claim submission" in text
        assert "allowed_to_claim" in text

        text = _error_text(
            await session.call_tool(
                "claim_evidence",
                {"submission": {"schema_version": "1.0", "claim_type": "file_exists"}},
            )
        )
        assert "invalid claim submission" in text

        text = _error_text(
            await session.call_tool("claim_evidence", {"submission": {**valid, "schema_version": "2.0"}})
        )
        assert "invalid claim submission" in text

        oversized = {**valid, "description": "x" * (256 * 1024 + 100)}
        text = _error_text(await session.call_tool("claim_evidence", {"submission": oversized}))
        assert "invalid claim submission" in text
        assert "exceeds" in text and "262144" in text

        text = _error_text(
            await session.call_tool(
                "claim_evidence",
                {"submission": _claim("file_exists", {"path": "../escape.txt"})},
            )
        )
        assert "invalid claim submission" in text

        # Argument-shape errors raised by the SDK's input validation are tool errors too.
        text = _error_text(await session.call_tool("claim_evidence", {}))
        assert "submission" in text
        text = _error_text(await session.call_tool("claim_evidence", {"submission": "not-an-object"}))
        assert "submission" in text

        listed = _ok_json(await session.call_tool("list_evidence", {}))
        assert listed["evidence"] == []

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_mcp_list_evidence_recorded_evidence_and_inline_ignored(project: SimpleNamespace) -> None:
    store = EvidenceStore(state_dir=project.state, project_root=project.root)
    http_url = "https://example.invalid/health"
    ev_http = store.append(
        type="http",
        details={
            "url": http_url,
            "method": "GET",
            "status_code": 200,
            "request_completed": True,
            "response_complete": True,
            "completion": "completed",
            "content_type": "text/plain",
            "response_bytes": 2,
            "body_sha256": "0" * 64,
            "error": None,
        },
        provenance=Provenance.INDEPENDENT_VALIDATOR.value,
        origin="test:probe",
        session_id="session-A",
    )
    ev_process = store.append(
        type="process",
        details={
            "command": "pytest -q",
            "command_kind": "test",
            "completion": "completed",
            "exit_code": 0,
        },
        provenance=Provenance.OBSERVED_TOOL_RESULT.value,
        origin="test:hook",
        session_id="session-B",
    )

    async def check(session: ClientSession, init: Any) -> None:
        listing = _ok_json(await session.call_tool("list_evidence", {}))
        assert listing["project_id"] == store.project_id
        assert [item["evidence_id"] for item in listing["evidence"]] == [
            ev_process["evidence_id"],
            ev_http["evidence_id"],
        ]
        first = listing["evidence"][0]
        assert set(first) == {
            "evidence_id",
            "type",
            "provenance",
            "origin",
            "observed_at",
            "session_id",
            "summary",
        }
        assert first["type"] == "process"
        assert first["summary"]["command"] == "pytest -q"
        second = listing["evidence"][1]
        assert second["type"] == "http"
        assert second["provenance"] == "independent_validator"
        assert second["session_id"] == "session-A"
        assert second["summary"] == {"url": http_url, "completion": "completed"}
        assert "body_sha256" not in json.dumps(listing)

        filtered = _ok_json(await session.call_tool("list_evidence", {"session_id": "session-A"}))
        assert [item["evidence_id"] for item in filtered["evidence"]] == [ev_http["evidence_id"]]

        for limit, expected_count in ((0, 1), (-3, 1), (1, 1), (1000, 2)):
            limited = _ok_json(await session.call_tool("list_evidence", {"limit": limit}))
            assert len(limited["evidence"]) == expected_count, limit

        text = _error_text(await session.call_tool("list_evidence", {"limit": "not-an-int"}))
        assert "limit" in text
        text = _error_text(await session.call_tool("list_evidence", {"session_id": ""}))
        assert "session_id" in text

        claim = _claim(
            "http_endpoint_ok",
            {"url": http_url},
            evidence=[{"evidence_ref": ev_http["evidence_id"]}],
        )
        assessment = _ok_json(await session.call_tool("claim_evidence", {"submission": claim}))
        assert assessment["status"] == "VERIFIED"
        assert assessment["evidence_considered"][0]["evidence_id"] == ev_http["evidence_id"]
        assert assessment["evidence_considered"][0]["source"] == "store"

        inline = _claim(
            "tests_passed",
            {"command": "pytest -q"},
            evidence=[
                {
                    "type": "test_run",
                    "details": {
                        "command": "pytest -q",
                        "completion": "completed",
                        "exit_code": 0,
                        "report_complete": True,
                        "collected": 1,
                        "passed": 1,
                        "failed": 0,
                        "skipped": 0,
                        "incomplete": 0,
                    },
                }
            ],
        )
        inline_assessment = _ok_json(await session.call_tool("claim_evidence", {"submission": inline}))
        assert inline_assessment["status"] == "UNVERIFIED"
        assert inline_assessment["supported"] is False
        assert any(item["kind"] == "inline_test_run" for item in inline_assessment["ignored_evidence"])

        bogus_ref = "ev_" + "f" * 24
        unresolved_claim = _claim(
            "http_endpoint_ok",
            {"url": http_url},
            evidence=[{"evidence_ref": bogus_ref}],
        )
        unresolved = _ok_json(await session.call_tool("claim_evidence", {"submission": unresolved_claim}))
        assert unresolved["status"] == "UNVERIFIED"
        assert unresolved["unresolved_evidence"] == [bogus_ref]

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_mcp_root_env_overrides_cwd(project: SimpleNamespace) -> None:
    (project.root / "rooted.txt").write_text("hi\n", encoding="utf-8")
    elsewhere = project.tmp / "elsewhere"
    elsewhere.mkdir()

    async def check(session: ClientSession, init: Any) -> None:
        assessment = _ok_json(
            await session.call_tool(
                "claim_evidence",
                {"submission": _claim("file_exists", {"path": "rooted.txt"})},
            )
        )
        assert assessment["status"] == "VERIFIED"
        listing = _ok_json(await session.call_tool("list_evidence", {}))
        expected = EvidenceStore(state_dir=project.state, project_root=project.root)
        assert listing["project_id"] == expected.project_id

    _with_session(
        check,
        cwd=elsewhere,
        state_dir=project.state,
        env_extra={"VERIFICATION_GATE_ROOT": str(project.root)},
    )


def test_mcp_invalid_root_env_exits_2_without_polluting_stdout(project: SimpleNamespace) -> None:
    env = _env(project.state, {"VERIFICATION_GATE_ROOT": str(project.tmp / "does-not-exist")})
    proc = subprocess.run(
        [PYTHON, "-m", "verification_gate", "mcp"],
        cwd=str(project.root),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"VERIFICATION_GATE_ROOT" in proc.stderr
