"""Complete standalone MCP workflow using the real stdio server and Python SDK client.

No Claude Code, no Anthropic login, no model call: the MCP server is launched as a
subprocess and driven with the official MCP Python client (protocol-level harness).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from verification_gate.evidence import EvidenceStore
from verification_gate.models import utcnow

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENV_PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
PYTHON = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable

EXPECTED_TOOLS = {
    "claim_evidence",
    "get_claim",
    "list_evidence",
    "verify_filesystem",
    "verify_git",
    "verify_git_remote",
    "probe_http",
    "begin_task",
    "get_task",
    "register_requirements",
    "add_task_evidence",
    "evaluate_task",
    "get_session_status",
    "get_verification_report",
}


def _with_session(check, *, root: Path, state: Path):
    env = os.environ.copy()
    env["VERIFICATION_GATE_STATE_DIR"] = str(state)
    for key in ("VERIFICATION_GATE_DEBUG", "VERIFICATION_GATE_ROOT", "VERIFICATION_GATE_BENCHMARKS"):
        env.pop(key, None)
    params = StdioServerParameters(
        command=PYTHON,
        args=["-m", "verification_gate", "mcp"],
        cwd=str(root),
        env=env,
    )

    async def runner() -> Any:
        with anyio.fail_after(45):
            async with (
                stdio_client(params) as (read, write),
                ClientSession(read, write) as session,
            ):
                init = await session.initialize()
                return await check(session, init)

    return anyio.run(runner)


def _ok(result: Any) -> Any:
    assert result.is_error is False, _text(result)
    return json.loads(result.content[0].text)


def _text(result: Any) -> str:
    return "\n".join(str(getattr(block, "text", "")) for block in result.content)


def _error(result: Any) -> str:
    assert result.is_error is True, _text(result)
    return _text(result)


def test_mcp_complete_standalone_workflow(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    (root / "hello.txt").write_text("hello\n", encoding="utf-8")

    store = EvidenceStore(state_dir=state, project_root=root)
    test_ref = str(
        store.append(
            type="test_run",
            details={
                "command": "pytest -q",
                "command_kind": "test",
                "completion": "completed",
                "exit_code": 0,
                "background": False,
                "report_complete": True,
                "collected": 2,
                "passed": 2,
                "failed": 0,
                "skipped": 0,
                "incomplete": 0,
            },
            origin="standalone-mcp-test",
            observed_at=utcnow(),
        )["evidence_id"]
    )

    async def check(session: ClientSession, init: Any) -> dict[str, Any]:
        assert init.server_info.version == "0.3.0"
        tools = await session.list_tools()
        names = {tool.name for tool in tools.tools}
        assert names == EXPECTED_TOOLS
        assert "shell" not in names and "write_file" not in names
        for tool in tools.tools:
            assert tool.input_schema.get("type") == "object"

        # 1) File task: built-in filesystem validator satisfies without recorded evidence.
        begun = _ok(
            await session.call_tool(
                "begin_task",
                {
                    "task_id": "mcp-file",
                    "requirements": [{"claim_type": "file_exists", "parameters": {"path": "hello.txt"}}],
                },
            )
        )
        assert begun["requirement_count"] == 1
        got = _ok(await session.call_tool("get_task", {"task_id": "mcp-file"}))
        assert got["evaluated"] is False
        eval_file = _ok(
            await session.call_tool("evaluate_task", {"task_id": "mcp-file", "complete": True})
        )
        assert eval_file["status"] == "complete"
        assert eval_file["completed"] is True
        assert eval_file["evaluation"]["requirements"][0]["assessment_status"] == "VERIFIED"

        # 2) Tests task: initially unverified; attach recorded evidence; then complete.
        _ok(
            await session.call_tool(
                "begin_task",
                {
                    "task_id": "mcp-tests",
                    "requirements": [
                        {"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}}
                    ],
                },
            )
        )
        first = _ok(await session.call_tool("evaluate_task", {"task_id": "mcp-tests"}))
        assert first["status"] == "incomplete"
        assert first["evaluation"]["requirements"][0]["assessment_status"] == "UNVERIFIED"

        # Unknown evidence / bad task ids are rejected with structured tool errors.
        assert "evidence" in _error(
            await session.call_tool(
                "add_task_evidence",
                {"task_id": "mcp-tests", "evidence_ref": "ev_" + "0" * 24},
            )
        ).lower()
        assert _error(
            await session.call_tool("evaluate_task", {"task_id": "bad id!"})
        )
        linked = _ok(
            await session.call_tool(
                "add_task_evidence", {"task_id": "mcp-tests", "evidence_ref": test_ref}
            )
        )
        assert linked["evidence_ref"] == test_ref
        assert linked["task"]["evidence_refs"][0]["evidence_ref"] == test_ref

        done = _ok(
            await session.call_tool("evaluate_task", {"task_id": "mcp-tests", "complete": True})
        )
        assert done["status"] == "complete"
        assert done["completed"] is True
        assert done["evaluation"]["requirements"][0]["assessment_status"] == "VERIFIED"

        report = _ok(await session.call_tool("get_verification_report", {}))
        assert report["tasks"]["total_tasks"] >= 2
        assert report["tasks"]["completed_tasks"] >= 2
        assert report["store_integrity"]["ok"] is True
        return report

    report = _with_session(check, root=root, state=state)
    assert report["root"] == os.path.realpath(root)


def test_mcp_task_requirement_and_task_id_isolation(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"

    async def check(session: ClientSession, _init: Any) -> None:
        _ok(
            await session.call_tool(
                "begin_task",
                {
                    "task_id": "isolated-a",
                    "requirements": [{"claim_type": "tests_passed", "parameters": {"command": "pytest tests/a"}}],
                },
            )
        )
        _ok(
            await session.call_tool(
                "begin_task",
                {
                    "task_id": "isolated-b",
                    "requirements": [{"claim_type": "tests_passed", "parameters": {"command": "pytest tests/b"}}],
                },
            )
        )
        # Duplicate task id rejected.
        dup = await session.call_tool(
            "begin_task",
            {"task_id": "isolated-a", "requirements": []},
        )
        assert "already exists" in _error(dup)
        # Requirements cannot smuggle evidence/status fields.
        bad = await session.call_tool(
            "begin_task",
            {
                "task_id": "bad-req",
                "requirements": [{"claim_type": "tests_passed", "parameters": {}, "status": "VERIFIED"}],
            },
        )
        assert _error(bad)

    _with_session(check, root=root, state=state)
