"""Integration tests for the expanded MCP verification workflow (real stdio server).

Every test launches the real ``verification_gate mcp`` server as a subprocess,
initialises an MCP client session and calls tools over the wire. State always
lives in a temporary directory and git repositories are temporary with isolated
configuration.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Awaitable, Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from verification_gate.evidence import EvidenceStore
from verification_gate.models import ENGINE_VERSION, Provenance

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

DANGEROUS_TOOL_NAMES = {
    "run_command",
    "execute_command",
    "execute_shell",
    "shell",
    "bash",
    "eval",
    "run_python",
    "read_file",
    "write_file",
    "delete_file",
    "fetch_url",
    "http_request",
    "open_url",
}

CheckFn = Callable[[ClientSession, Any], Awaitable[Any]]


# --------------------------------------------------------------------- helpers


def _env(state_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["VERIFICATION_GATE_STATE_DIR"] = str(state_dir)
    for key in (
        "VERIFICATION_GATE_DEBUG",
        "VERIFICATION_GATE_ROOT",
        "VERIFICATION_GATE_BENCHMARKS",
        "VERIFICATION_GATE_ALLOW_PRIVATE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        env.pop(key, None)
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["no_proxy"] = "127.0.0.1,localhost,::1"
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


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "true",
    }
    proc = subprocess.run(
        [
            "git",
            "-c",
            "user.name=MCP Test",
            "-c",
            "user.email=mcp-test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _init_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    (path / "file.txt").write_text("baseline\n", encoding="utf-8")
    _git(path, "add", "file.txt")
    _git(path, "commit", "-q", "-m", "initial commit")
    return _git(path, "rev-parse", "HEAD")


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


class _HealthHandler(BaseHTTPRequestHandler):
    body = b"ok\n"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        return

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)


@pytest.fixture()
def http_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def project(tmp_path: Path) -> SimpleNamespace:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    return SimpleNamespace(tmp=tmp_path, root=root, state=state)


# ----------------------------------------------------------------------- tests


def test_mcp_tools_listing_contract_and_no_dangerous_tools(project: SimpleNamespace) -> None:
    async def check(session: ClientSession, init: Any) -> None:
        assert init.server_info.name == "verification-gate"
        assert init.server_info.version == ENGINE_VERSION
        tools = (await session.list_tools()).tools
        by_name = {tool.name: tool for tool in tools}
        assert set(by_name) == EXPECTED_TOOLS
        assert not (set(by_name) & DANGEROUS_TOOL_NAMES)

        instructions = init.instructions or ""
        for needle in ("VERIFIED", "claim_evidence", "stdout", "stderr", "UNSUPPORTED"):
            assert needle in instructions, needle
        assert "VERIFICATION_GATE_ALLOW_PRIVATE" in instructions

        for tool in tools:
            assert "ctx" not in (tool.input_schema.get("properties") or {}), tool.name

        fs_tool = by_name["verify_filesystem"]
        assert fs_tool.input_schema["required"] == ["path"]
        assert set(fs_tool.input_schema["properties"]) == {"path", "sha256"}
        assert fs_tool.annotations is not None
        assert fs_tool.annotations.read_only_hint is True
        assert fs_tool.annotations.open_world_hint is False

        git_tool = by_name["verify_git"]
        assert set(git_tool.input_schema["properties"]) == {"repo", "commit"}
        assert git_tool.input_schema.get("required", []) == []

        remote_tool = by_name["verify_git_remote"]
        assert set(remote_tool.input_schema["properties"]) == {"repo", "remote", "branch"}
        assert "UNSUPPORTED" in (remote_tool.description or "")

        probe_tool = by_name["probe_http"]
        assert probe_tool.input_schema["required"] == ["url"]
        assert set(probe_tool.input_schema["properties"]) == {"url", "timeout", "session_id"}
        assert probe_tool.annotations is not None
        assert probe_tool.annotations.read_only_hint is False
        assert probe_tool.annotations.destructive_hint is False
        assert probe_tool.annotations.open_world_hint is True
        probe_desc = probe_tool.description or ""
        for needle in ("VERIFICATION_GATE_ALLOW_PRIVATE", "private", "timeout", "credentials"):
            assert needle in probe_desc, needle

        begin_tool = by_name["begin_task"]
        assert begin_tool.input_schema["required"] == ["task_id"]
        assert set(begin_tool.input_schema["properties"]) == {"task_id", "requirements"}
        assert begin_tool.annotations is not None
        assert begin_tool.annotations.read_only_hint is False
        assert begin_tool.annotations.destructive_hint is False

        register_tool = by_name["register_requirements"]
        assert register_tool.input_schema["required"] == ["task_id", "requirements"]

        status_tool = by_name["get_session_status"]
        assert status_tool.input_schema.get("required", []) == []
        assert status_tool.annotations is not None
        assert status_tool.annotations.read_only_hint is True

        report_tool = by_name["get_verification_report"]
        assert report_tool.annotations is not None
        assert report_tool.annotations.read_only_hint is True

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_verify_filesystem_valid_and_invalid(project: SimpleNamespace) -> None:
    content = b"hello world\n"
    (project.root / "hello.txt").write_bytes(content)
    (project.root / "build").mkdir()
    digest = hashlib.sha256(content).hexdigest()
    outside = project.tmp / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")

    async def check(session: ClientSession, init: Any) -> None:
        observed = _ok_json(await session.call_tool("verify_filesystem", {"path": "hello.txt"}))
        assert observed["tool"] == "verify_filesystem"
        assert observed["exists"] is True
        assert observed["entry_type"] == "file"
        assert observed["size_bytes"] == len(content)
        assert observed["sha256"] is None
        assert observed["sha256_matches"] is None
        assert observed["recorded"] is False
        assert re.fullmatch(r"val_[0-9a-f]{24}", observed["evidence_id"])

        matching = _ok_json(
            await session.call_tool("verify_filesystem", {"path": "hello.txt", "sha256": digest})
        )
        assert matching["sha256"] == digest
        assert matching["sha256_matches"] is True

        mismatching = _ok_json(
            await session.call_tool(
                "verify_filesystem", {"path": "hello.txt", "sha256": "0" * 64}
            )
        )
        assert mismatching["sha256_matches"] is False

        directory = _ok_json(await session.call_tool("verify_filesystem", {"path": "build"}))
        assert directory["exists"] is True
        assert directory["entry_type"] == "directory"
        assert directory["sha256"] is None

        missing = _ok_json(await session.call_tool("verify_filesystem", {"path": "nope.txt"}))
        assert missing["exists"] is False
        assert missing["entry_type"] == "missing"

        invalid_calls = [
            {"path": "../escape.txt"},
            {"path": str(outside)},
            {"path": ""},
            {"path": "a" * 2000},
            {"path": "a\x00b"},
            {"path": "hello.txt", "sha256": "abc"},
            {"path": "hello.txt", "hash": digest},
            {},
        ]
        for arguments in invalid_calls:
            text = _error_text(await session.call_tool("verify_filesystem", arguments))
            assert "path" in text or "sha256" in text or "unknown field" in text, (arguments, text)

        # Nothing was recorded: these tools never append evidence.
        listed = _ok_json(await session.call_tool("list_evidence", {}))
        assert listed["evidence"] == []

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_verify_git_repository_and_commit_state(project: SimpleNamespace) -> None:
    repo = project.root / "repo"
    sha = _init_repo(repo)

    async def check(session: ClientSession, init: Any) -> None:
        state = _ok_json(await session.call_tool("verify_git", {"repo": "repo"}))
        assert state["tool"] == "verify_git"
        assert state["is_repo"] is True
        assert state["head_sha"] == sha
        assert state["branch"] == "main"
        assert state["worktree_clean"] is True
        assert state["staged_count"] == 0
        assert state["unstaged_count"] == 0
        assert state["untracked_count"] == 0
        assert state["commit_exists"] is None
        assert state["recorded"] is False

        committed = _ok_json(
            await session.call_tool("verify_git", {"repo": "repo", "commit": sha[:12]})
        )
        assert committed["requested_commit"] == sha[:12]
        assert committed["commit_sha"] == sha
        assert committed["commit_exists"] is True
        assert committed["commit_on_branch"] is True

        outside = _ok_json(
            await session.call_tool(
                "verify_git", {"repo": "repo", "commit": "f" * 40}
            )
        )
        assert outside["commit_exists"] is False
        assert outside["commit_on_branch"] is None

        not_repo = _ok_json(await session.call_tool("verify_git", {}))
        assert not_repo["is_repo"] is False
        assert not_repo["error"] == "not_a_git_repository"

        invalid_calls = [
            {"repo": "../escape"},
            {"repo": ""},
            {"repo": "repo", "commit": "xyz"},
            {"repo": "repo", "commit": "g" * 40},
            {"repo": "repo", "commit": sha, "recursive": True},
        ]
        for arguments in invalid_calls:
            text = _error_text(await session.call_tool("verify_git", arguments))
            assert "repo" in text or "commit" in text or "unknown field" in text, (arguments, text)

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_verify_git_remote_checks_live_remote_state(project: SimpleNamespace) -> None:
    repo = project.root / "repo"
    sha = _init_repo(repo)
    bare = project.root / "remote.git"
    (project.root / "plain").mkdir()
    _git(project.root, "init", "--bare", "-q", str(bare))
    _git(repo, "remote", "add", "origin", bare.as_uri())
    _git(repo, "push", "-q", "origin", "main")

    async def check(session: ClientSession, init: Any) -> None:
        result = _ok_json(
            await session.call_tool("verify_git_remote", {"repo": "repo", "branch": "main"})
        )
        assert result["tool"] == "verify_git_remote"
        assert result["supported"] is True
        assert result["checked"] is True
        assert result["recorded"] is False
        assert result["operation"] == "remote_state"
        assert result["method"] == "ls-remote"
        assert result["remote"] == "origin"
        assert result["branch"] == "main"
        assert result["local_sha"] == sha
        assert result["remote_sha"] == sha
        assert result["remote_exists"] is True
        assert result["in_sync"] is True
        assert result["error"] is None
        assert result["remote_url"] == bare.as_uri()

        missing_remote = _ok_json(
            await session.call_tool("verify_git_remote", {"repo": "repo", "remote": "upstream"})
        )
        assert missing_remote["supported"] is True
        assert missing_remote["error"] == "remote_not_configured"
        assert missing_remote["remote_exists"] is None
        assert missing_remote["in_sync"] is None

        not_repo = _ok_json(await session.call_tool("verify_git_remote", {"repo": "plain"}))
        assert not_repo["supported"] is True
        assert not_repo["error"] == "not_a_git_repository"
        assert not_repo["remote_sha"] is None

        # A local file:// URL is accepted directly by the validator allowlist.
        direct = _ok_json(
            await session.call_tool(
                "verify_git_remote", {"repo": "repo", "remote": bare.as_uri(), "branch": "main"}
            )
        )
        assert direct["supported"] is True
        assert direct["in_sync"] is True

        invalid_calls = [
            {"repo": "../escape"},
            {"remote": "bad remote"},
            {"remote": "ext::sh"},
            {"remote": "https://user:secret@example.invalid/repo.git"},
            {"branch": "main..next"},
            {"repo": "repo", "remote": "origin", "fetch": True},
        ]
        for arguments in invalid_calls:
            text = _error_text(await session.call_tool("verify_git_remote", arguments))
            assert "invalid" in text, (arguments, text)
            assert "secret" not in text

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_probe_http_denies_private_targets_by_default(
    project: SimpleNamespace, http_server: str
) -> None:
    port = http_server.rsplit(":", 1)[1]
    private_urls = [
        http_server + "/",
        f"http://localhost:{port}/",
        f"http://[::1]:{port}/",
        "http://10.1.2.3/",
        "http://127.0.0.1:1/",
    ]

    async def check(session: ClientSession, init: Any) -> None:
        for url in private_urls:
            text = _error_text(await session.call_tool("probe_http", {"url": url}))
            assert "network policy" in text, (url, text)
            assert "VERIFICATION_GATE_ALLOW_PRIVATE" in text, (url, text)

        invalid_calls = [
            {"url": "ftp://example.invalid/file"},
            {"url": "file:///etc/passwd"},
            {"url": "not-a-url"},
            {"url": "http://"},
            {"url": "http://user:secret@127.0.0.1:1/"},
            {"url": "http://127.0.0.1:99999/"},
            {"url": "http://127.0.0.1/with space"},
            {"url": "http://127.0.0.1/" + "a" * 2100},
            {"url": http_server + "/", "timeout": 0},
            {"url": http_server + "/", "timeout": 61},
            {"url": http_server + "/", "method": "POST"},
            {},
        ]
        for arguments in invalid_calls:
            text = _error_text(await session.call_tool("probe_http", arguments))
            assert "supersecret" not in text
            assert "invalid" in text or "network policy" in text or "url" in text, (arguments, text)

        listed = _ok_json(await session.call_tool("list_evidence", {}))
        assert listed["evidence"] == []

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_probe_http_opted_in_records_evidence_and_verifies_claim(
    project: SimpleNamespace, http_server: str
) -> None:
    url = http_server + "/health"

    async def check(session: ClientSession, init: Any) -> None:
        result = _ok_json(
            await session.call_tool(
                "probe_http", {"url": url, "timeout": 5, "session_id": "sess-probe"}
            )
        )
        assert result["tool"] == "probe_http"
        assert result["recorded"] is True
        assert result["private_targets_allowed"] is True
        assert result["status_code"] == 200
        assert result["request_completed"] is True
        assert result["response_complete"] is True
        assert result["completion"] == "completed"
        assert result["response_bytes"] == len(_HealthHandler.body)
        assert result["body_sha256"] == hashlib.sha256(_HealthHandler.body).hexdigest()
        assert result["error"] is None
        assert result["session_id"] == "sess-probe"
        evidence_id = result["evidence_id"]
        assert re.fullmatch(r"ev_[0-9a-f]{24}", evidence_id)

        listed = _ok_json(await session.call_tool("list_evidence", {"session_id": "sess-probe"}))
        assert [item["evidence_id"] for item in listed["evidence"]] == [evidence_id]
        assert listed["evidence"][0]["summary"] == {"url": url, "completion": "completed"}
        assert "body_sha256" not in json.dumps(listed)

        assessment = _ok_json(
            await session.call_tool(
                "claim_evidence",
                {
                    "submission": _claim(
                        "http_endpoint_ok",
                        {"url": url},
                        evidence=[{"evidence_ref": evidence_id}],
                    )
                },
            )
        )
        assert assessment["status"] == "VERIFIED"
        assert assessment["allowed_to_claim"] is True

    _with_session(
        check,
        cwd=project.root,
        state_dir=project.state,
        env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
    )


def test_task_workflow_requirements_are_not_evidence(project: SimpleNamespace) -> None:
    (project.root / "hello.txt").write_text("hi\n", encoding="utf-8")

    async def first(session: ClientSession, init: Any) -> None:
        created = _ok_json(
            await session.call_tool(
                "begin_task",
                {
                    "task_id": "task-1",
                    "requirements": [
                        {"claim_type": "file_exists", "parameters": {"path": "hello.txt"}}
                    ],
                },
            )
        )
        assert created["tool"] == "begin_task"
        assert created["requirement_count"] == 1
        assert created["policy_source"] == "default"
        assert re.fullmatch(r"[0-9a-f]{64}", created["policy_fingerprint"])
        task = created["task"]
        assert task["task_id"] == "task-1"
        assert task["status"] == "open"
        assert task["policy_fingerprint"] == created["policy_fingerprint"]
        assert task["evidence_refs"] == []
        requirement = task["requirements"][0]
        assert requirement["claim_type"] == "file_exists"
        assert requirement["params"] == {"path": "hello.txt"}
        assert re.fullmatch(r"req_[0-9a-f]{16}", requirement["requirement_id"])

        duplicate = await session.call_tool(
            "begin_task", {"task_id": "task-1", "requirements": []}
        )
        assert "task already exists" in _error_text(duplicate)

        added = _ok_json(
            await session.call_tool(
                "register_requirements",
                {
                    "task_id": "task-1",
                    "requirements": [
                        {"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}}
                    ],
                },
            )
        )
        assert len(added["added"]) == 1
        assert re.fullmatch(r"req_[0-9a-f]{16}", added["added"][0])
        assert added["requirement_count"] == 2

        # Registering the identical requirement again is idempotent.
        repeated = _ok_json(
            await session.call_tool(
                "register_requirements",
                {
                    "task_id": "task-1",
                    "requirements": [
                        {"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}}
                    ],
                },
            )
        )
        assert repeated["added"] == []
        assert repeated["requirement_count"] == 2

        fetched = _ok_json(await session.call_tool("get_task", {"task_id": "task-1"}))
        assert fetched["task"]["task_id"] == "task-1"
        assert fetched["requirement_count"] == 2
        assert fetched["evaluated"] is False
        assert "not evidence" in fetched["note"]

        forbidden = await session.call_tool(
            "register_requirements",
            {
                "task_id": "task-1",
                "requirements": [
                    {
                        "claim_type": "file_exists",
                        "parameters": {"path": "hello.txt"},
                        "status": "VERIFIED",
                    }
                ],
            },
        )
        forbidden_text = _error_text(forbidden)
        assert "status" in forbidden_text
        assert "requirement" in forbidden_text

        evidence_field = await session.call_tool(
            "register_requirements",
            {
                "task_id": "task-1",
                "requirements": [
                    {"claim_type": "file_exists", "parameters": {"path": "hello.txt"},
                     "evidence": [{"evidence_ref": "ev_" + "0" * 24}]}
                ],
            },
        )
        assert "evidence" in _error_text(evidence_field)

        credential = await session.call_tool(
            "register_requirements",
            {
                "task_id": "task-1",
                "requirements": [
                    {"claim_type": "command_succeeded",
                     "parameters": {"command": "export API_TOKEN=supersecretvalue"}}
                ],
            },
        )
        credential_text = _error_text(credential)
        assert "credentials" in credential_text
        assert "supersecretvalue" not in credential_text

        invalid_calls = [
            ("begin_task", {"task_id": "../escape"}),
            ("begin_task", {"task_id": "a" * 121}),
            ("begin_task", {"task_id": "task-2", "requirements": "not-a-list"}),
            ("begin_task", {"task_id": "task-2", "requirements": [{"claim_type": "unknown"}]}),
            ("begin_task", {"task_id": "task-2", "requirements": [{"parameters": {"path": "x"}}]}),
            (
                "begin_task",
                {
                    "task_id": "task-2",
                    "requirements": [
                        {"claim_type": "file_exists", "parameters": {"path": "a" * 1100}}
                    ],
                },
            ),
            (
                "begin_task",
                {"task_id": "task-2", "requirements": [{"claim_type": "file_exists", "path": "x"}]},
            ),
            (
                "begin_task",
                {
                    "task_id": "task-2",
                    "requirements": [
                        {"claim_type": "file_exists", "parameters": {"path": "x"},
                         "description": "d"}
                    ],
                },
            ),
            (
                "begin_task",
                {
                    "task_id": "task-2",
                    "requirements": [
                        {"claim_type": "file_exists", "parameters": {"path": "x"},
                         "requirement_id": "req-x"}
                    ],
                },
            ),
            (
                "register_requirements",
                {"task_id": "task-1", "requirements": []},
            ),
            (
                "register_requirements",
                {"task_id": "missing-task", "requirements": [
                    {"claim_type": "file_exists", "parameters": {"path": "x"}}]},
            ),
            ("get_task", {"task_id": "missing-task"}),
            ("get_task", {"task_id": "../escape"}),
            ("get_task", {"task_id": "task-1", "include_evidence": True}),
            ("begin_task", {"taskId": "task-2"}),
        ]
        for tool_name, arguments in invalid_calls:
            text = _error_text(await session.call_tool(tool_name, arguments))
            assert text, (tool_name, arguments)

        # A project policy file scopes new tasks and is reported as the source.
        (project.root / "verification-gate.toml").write_text(
            'schema_version = "1.0"\n\n[project]\nname = "mcp-test"\n', encoding="utf-8"
        )
        scoped = _ok_json(await session.call_tool("begin_task", {"task_id": "task-2"}))
        assert scoped["policy_source"] == "file"
        assert scoped["policy_fingerprint"] != created["policy_fingerprint"]
        assert scoped["requirement_count"] == 0

        report = _ok_json(await session.call_tool("get_verification_report", {}))
        assert report["tasks"]["available"] is True
        assert report["tasks"]["total_tasks"] == 2
        assert report["tasks"]["completed_tasks"] == 0
        assert report["tasks"]["total_requirements"] == 2

    _with_session(first, cwd=project.root, state_dir=project.state)

    async def second(session: ClientSession, init: Any) -> None:
        fetched = _ok_json(await session.call_tool("get_task", {"task_id": "task-1"}))
        assert fetched["requirement_count"] == 2
        assert fetched["task"]["requirements"][0]["params"] == {"path": "hello.txt"}

    _with_session(second, cwd=project.root, state_dir=project.state)


def test_session_status_and_verification_report(project: SimpleNamespace) -> None:
    (project.root / "hello.txt").write_text("hi\n", encoding="utf-8")
    (project.root / "build").mkdir()

    async def check(session: ClientSession, init: Any) -> None:
        empty_status = _ok_json(await session.call_tool("get_session_status", {}))
        assert empty_status["assessments_total"] == 0
        assert empty_status["session_filter"] == "none"
        assert empty_status["counts"] == {
            "VERIFIED": 0,
            "PARTIAL": 0,
            "UNVERIFIED": 0,
            "CONTRADICTED": 0,
            "STALE": 0,
        }

        verified = _ok_json(
            await session.call_tool(
                "claim_evidence", {"submission": _claim("file_exists", {"path": "hello.txt"})}
            )
        )
        contradicted = _ok_json(
            await session.call_tool(
                "claim_evidence", {"submission": _claim("file_exists", {"path": "build"})}
            )
        )
        unverified = _ok_json(
            await session.call_tool(
                "claim_evidence", {"submission": _claim("tests_passed", {"command": "pytest -q"})}
            )
        )
        assert verified["status"] == "VERIFIED"
        assert contradicted["status"] == "CONTRADICTED"
        assert unverified["status"] == "UNVERIFIED"

        status = _ok_json(await session.call_tool("get_session_status", {}))
        assert status["assessments_total"] == 3
        assert status["counts"] == {
            "VERIFIED": 1,
            "PARTIAL": 0,
            "UNVERIFIED": 1,
            "CONTRADICTED": 1,
            "STALE": 0,
        }
        assert status["allowed_to_claim"] == 1
        assert {item["claim_id"] for item in status["latest_assessments"]} == {
            verified["claim_id"],
            contradicted["claim_id"],
            unverified["claim_id"],
        }

        report = _ok_json(await session.call_tool("get_verification_report", {}))
        store = EvidenceStore(state_dir=project.state, project_root=project.root)
        assert report["tool"] == "get_verification_report"
        assert report["project_id"] == store.project_id
        assert report["root"] == os.path.realpath(str(project.root))
        assert report["assessments"]["total"] == 3
        assert report["assessments"]["allowed_to_claim"] == 1
        assert report["assessments"]["counts"]["VERIFIED"] == 1
        assert report["assessments"]["by_claim_type"] == {
            "file_exists": {"total": 2, "allowed_to_claim": 1},
            "tests_passed": {"total": 1, "allowed_to_claim": 0},
        }
        assert report["tasks"] == {
            "available": True,
            "total_tasks": 0,
            "completed_tasks": 0,
            "total_requirements": 0,
            "latest_updated_at": None,
        }
        assert report["store_integrity"]["ok"] is True
        assert report["store_integrity"]["errors"] == []

        for arguments, needle in (({"session_id": ""}, "session_id"), ({"limit": 5}, "unknown field")):
            text = _error_text(await session.call_tool("get_session_status", arguments))
            assert needle in text, (arguments, text)
        text = _error_text(await session.call_tool("get_verification_report", {"detail": "full"}))
        assert "unknown field" in text

    _with_session(check, cwd=project.root, state_dir=project.state)


def test_session_status_filters_by_evidence_session(project: SimpleNamespace) -> None:
    (project.root / "hello.txt").write_text("hi\n", encoding="utf-8")
    store = EvidenceStore(state_dir=project.state, project_root=project.root)
    record = store.append(
        type="filesystem",
        details={
            "path": "hello.txt",
            "exists": True,
            "entry_type": "file",
            "size_bytes": 3,
            "sha256": None,
            "error": None,
        },
        provenance=Provenance.INDEPENDENT_VALIDATOR.value,
        origin="test:validator",
        session_id="sess-A",
    )

    async def check(session: ClientSession, init: Any) -> None:
        assessment = _ok_json(
            await session.call_tool(
                "claim_evidence",
                {
                    "submission": _claim(
                        "file_exists",
                        {"path": "hello.txt"},
                        evidence=[{"evidence_ref": record["evidence_id"]}],
                    )
                },
            )
        )
        assert assessment["status"] == "VERIFIED"
        assert any(
            item["evidence_id"] == record["evidence_id"]
            for item in assessment["evidence_considered"]
        )

        scoped = _ok_json(await session.call_tool("get_session_status", {"session_id": "sess-A"}))
        assert scoped["session_filter"] == "evidence_linkage"
        assert scoped["assessments_total"] == 1
        assert scoped["counts"]["VERIFIED"] == 1
        assert scoped["latest_assessments"][0]["claim_id"] == assessment["claim_id"]

        other = _ok_json(
            await session.call_tool("get_session_status", {"session_id": "sess-unknown"})
        )
        assert other["assessments_total"] == 0
        assert other["counts"]["VERIFIED"] == 0

        everything = _ok_json(await session.call_tool("get_session_status", {}))
        assert everything["assessments_total"] == 1

    _with_session(check, cwd=project.root, state_dir=project.state)
