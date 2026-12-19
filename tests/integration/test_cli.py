"""Integration tests for the verification-gate CLI (real subprocess invocations)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from verification_gate.evidence import EvidenceStore
from verification_gate.models import Provenance
from verification_gate.schema import SCHEMAS, dumps_schema

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENV_PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
PYTHON = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
ADAPTER_PATH = PROJECT_ROOT / "src" / "verification_gate" / "integrations" / "claude_code" / "adapter.py"
RUNNER_PATH = PROJECT_ROOT / "benchmarks" / "runner.py"

_CLAIM_ID_RE_TEXT = r"claim_[0-9a-f]{16,32}"


# --------------------------------------------------------------------- helpers


def _clean_env(state_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["VERIFICATION_GATE_STATE_DIR"] = str(state_dir)
    for key in (
        "VERIFICATION_GATE_DEBUG",
        "VERIFICATION_GATE_ROOT",
        "VERIFICATION_GATE_BENCHMARKS",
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


def run_cli(
    *args: str,
    cwd: Path,
    state_dir: Path,
    stdin: bytes | str = b"",
    env_extra: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[bytes]:
    data = stdin.encode("utf-8") if isinstance(stdin, str) else stdin
    return subprocess.run(
        [PYTHON, "-m", "verification_gate", *args],
        cwd=str(cwd),
        env=_clean_env(state_dir, env_extra),
        input=data,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def out_json(proc: subprocess.CompletedProcess[bytes]) -> Any:
    assert proc.stdout, f"expected JSON on stdout; stderr={proc.stderr!r}"
    return json.loads(proc.stdout.decode("utf-8"))


def claim_payload(claim_type: str, parameters: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "claim_type": claim_type,
        "subject": f"test subject for {claim_type}",
        "requested_assertion": f"test assertion for {claim_type}",
        "parameters": parameters,
        "evidence": [],
    }
    payload.update(overrides)
    return payload


def submit_claim(
    workspace: SimpleNamespace,
    payload: Any,
    *extra_args: str,
    cwd: Path | None = None,
    stdin: bytes | str | None = None,
) -> subprocess.CompletedProcess[bytes]:
    raw: bytes | str = json.dumps(payload) if stdin is None else stdin
    return run_cli(
        "claim",
        "--state-dir",
        str(workspace.state),
        "--root",
        str(workspace.project),
        *extra_args,
        cwd=cwd or workspace.tmp,
        state_dir=workspace.state,
        stdin=raw,
    )


@pytest.fixture()
def workspace(tmp_path: Path) -> SimpleNamespace:
    project = tmp_path / "project"
    project.mkdir()
    state = tmp_path / "state"
    return SimpleNamespace(tmp=tmp_path, project=project, state=state)


# --------------------------------------------------------------- local HTTP server


class _ProbeHandler(BaseHTTPRequestHandler):
    hits: list[str] = []
    lock = threading.Lock()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        return

    def _send(self, code: int, body: bytes, content_type: str | None = "text/plain") -> None:
        self.send_response(code)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        with type(self).lock:
            type(self).hits.append(self.path)
        if self.path == "/ok":
            self._send(200, b"hello world", "text/plain; charset=utf-8")
        elif self.path == "/notfound":
            self._send(404, b"nope", "text/plain")
        elif self.path == "/error":
            self._send(500, b"boom", "text/plain")
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/redirect-target")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/redirect-target":
            self._send(200, b"should not be visited")
        elif self.path == "/slow":
            time.sleep(1.5)
            with contextlib.suppress(OSError):
                self._send(200, b"late")
        elif self.path == "/huge":
            size = 4 * 1024 * 1024 + 16
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            chunk = b"x" * 65536
            remaining = size
            try:
                while remaining > 0:
                    piece = chunk if remaining >= len(chunk) else chunk[:remaining]
                    self.wfile.write(piece)
                    remaining -= len(piece)
            except OSError:
                pass
        else:
            self._send(404, b"unknown", "text/plain")


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        return


@pytest.fixture(scope="module")
def probe_server() -> Iterator[SimpleNamespace]:
    server = _QuietServer(("127.0.0.1", 0), _ProbeHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(
            base_url=f"http://127.0.0.1:{server.server_address[1]}",
            hits=_ProbeHandler.hits,
            server=server,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ------------------------------------------------------------------ version/schema


def test_version_and_usage(workspace: SimpleNamespace) -> None:
    proc = run_cli("version", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    assert proc.stdout.decode("utf-8") == "verification-gate 0.3.0 (engine 0.3.0, schema 1.0)\n"
    assert proc.stderr == b""

    proc = run_cli("--version", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    assert "verification-gate 0.3.0" in proc.stdout.decode("utf-8")

    proc = run_cli(cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"usage" in proc.stderr.lower()

    proc = run_cli("no-such-command", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert proc.stderr


def test_schema_list_print_and_output(workspace: SimpleNamespace) -> None:
    proc = run_cli("schema", "--list", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    assert proc.stdout.decode("utf-8").splitlines() == list(SCHEMAS)
    assert set(SCHEMAS) == {"claim-submission", "evidence-record", "claim-assessment"}

    for name, expected in SCHEMAS.items():
        proc = run_cli("schema", name, cwd=workspace.tmp, state_dir=workspace.state)
        assert proc.returncode == 0, name
        assert proc.stderr == b""
        assert proc.stdout.decode("utf-8") == dumps_schema(name)
        assert json.loads(proc.stdout) == expected

    out_dir = workspace.tmp / "exported"
    proc = run_cli("schema", "--output", str(out_dir), cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0, proc.stderr
    data = out_json(proc)
    assert len(data["written"]) == 3
    assert [Path(p).name for p in data["written"]] == [f"{name}.schema.json" for name in SCHEMAS]
    for name in SCHEMAS:
        written = out_dir / f"{name}.schema.json"
        assert written.is_file()
        assert written.read_text(encoding="utf-8") == dumps_schema(name)
        assert json.loads(written.read_text(encoding="utf-8")) == SCHEMAS[name]
        repo_schema = PROJECT_ROOT / "schemas" / f"{name}.schema.json"
        if repo_schema.exists():
            assert written.read_text(encoding="utf-8") == repo_schema.read_text(encoding="utf-8")


def test_schema_usage_errors(workspace: SimpleNamespace) -> None:
    out_dir = str(workspace.tmp / "never-written")
    cases = [
        ("schema",),
        ("schema", "unknown-schema"),
        ("schema", "--output", out_dir, "--list"),
        ("schema", "--output", out_dir, "claim-submission"),
        ("schema", "--list", "claim-submission"),
    ]
    for args in cases:
        proc = run_cli(*args, cwd=workspace.tmp, state_dir=workspace.state)
        assert proc.returncode == 2, args
        assert proc.stdout == b"", args
        assert proc.stderr, args
    assert not Path(out_dir).exists()


# ------------------------------------------------------------------------- validate


def test_validate_valid_stdin_file_and_dash(workspace: SimpleNamespace) -> None:
    payload = claim_payload("file_exists", {"path": "a.txt"})
    proc = run_cli("validate", cwd=workspace.tmp, state_dir=workspace.state, stdin=json.dumps(payload))
    assert proc.returncode == 0, proc.stderr
    assert out_json(proc) == {"valid": True, "schema": "claim-submission"}
    assert proc.stderr == b""

    claim_file = workspace.tmp / "claim.json"
    claim_file.write_text(json.dumps(payload), encoding="utf-8")
    proc = run_cli("validate", str(claim_file), cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    assert out_json(proc) == {"valid": True, "schema": "claim-submission"}

    proc = run_cli("validate", "-", cwd=workspace.tmp, state_dir=workspace.state, stdin=json.dumps(payload))
    assert proc.returncode == 0
    assert out_json(proc) == {"valid": True, "schema": "claim-submission"}

    proc = run_cli(
        "validate", "--quiet", cwd=workspace.tmp, state_dir=workspace.state, stdin=json.dumps(payload)
    )
    assert proc.returncode == 0
    assert proc.stdout == b""
    assert proc.stderr == b""


def test_validate_invalid_wrong_schema_and_quiet(workspace: SimpleNamespace) -> None:
    payload = claim_payload("file_exists", {"path": "a.txt"})

    proc = run_cli("validate", cwd=workspace.tmp, state_dir=workspace.state, stdin="{}")
    assert proc.returncode == 2
    result = out_json(proc)
    assert result["valid"] is False
    assert result["schema"] == "claim-submission"
    assert result["errors"] and all(isinstance(err, str) for err in result["errors"])
    assert proc.stderr == b""

    proc = run_cli(
        "validate",
        "--schema",
        "claim-assessment",
        cwd=workspace.tmp,
        state_dir=workspace.state,
        stdin=json.dumps(payload),
    )
    assert proc.returncode == 2
    result = out_json(proc)
    assert result["valid"] is False
    assert result["schema"] == "claim-assessment"
    assert result["errors"]

    proc = run_cli("validate", "--schema", "nope", cwd=workspace.tmp, state_dir=workspace.state, stdin="{}")
    assert proc.returncode == 2
    assert proc.stdout == b""

    proc = run_cli("validate", "--quiet", cwd=workspace.tmp, state_dir=workspace.state, stdin="{}")
    assert proc.returncode == 2
    assert proc.stdout == b""


def test_validate_malformed_invalid_utf8_and_oversized(workspace: SimpleNamespace) -> None:
    proc = run_cli("validate", cwd=workspace.tmp, state_dir=workspace.state, stdin="{not json")
    assert proc.returncode == 2
    result = out_json(proc)
    assert result["valid"] is False
    assert result["schema"] == "claim-submission"
    assert result["errors"] and result["errors"][0].startswith("invalid JSON")

    proc = run_cli("validate", cwd=workspace.tmp, state_dir=workspace.state, stdin=b"\xff\xfe\x00")
    assert proc.returncode == 2
    result = out_json(proc)
    assert result["valid"] is False
    assert result["errors"] and result["errors"][0].startswith("invalid JSON")

    oversized = b"{" + b" " * (256 * 1024 + 10) + b"}"
    proc = run_cli("validate", cwd=workspace.tmp, state_dir=workspace.state, stdin=oversized)
    assert proc.returncode == 2
    result = out_json(proc)
    assert result["valid"] is False
    assert result["schema"] == "claim-submission"
    assert "exceeds" in result["errors"][0] and "262144" in result["errors"][0]

    big_file = workspace.tmp / "big.json"
    big_file.write_bytes(oversized)
    proc = run_cli("validate", str(big_file), cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    result = out_json(proc)
    assert result["valid"] is False
    assert "exceeds" in result["errors"][0]

    proc = run_cli(
        "validate", str(workspace.tmp / "missing.json"), cwd=workspace.tmp, state_dir=workspace.state
    )
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"cannot read" in proc.stderr


# ---------------------------------------------------------------------------- claim


def test_claim_file_exists_verified_and_inspect_roundtrip(workspace: SimpleNamespace) -> None:
    (workspace.project / "hello.txt").write_text("hi\n", encoding="utf-8")
    payload = claim_payload(
        "file_exists",
        {"path": "hello.txt"},
        subject="hello.txt exists",
        requested_assertion="hello.txt exists as a regular file",
    )

    proc = submit_claim(workspace, payload)
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == b""
    assessment = out_json(proc)
    assert assessment["status"] == "VERIFIED"
    assert assessment["supported"] is True
    assert assessment["allowed_to_claim"] is True
    assert assessment["schema_version"] == "1.0"
    assert assessment["claim_type"] == "file_exists"
    assert assessment["subject"] == "hello.txt exists"
    assert assessment["requested_assertion"] == "hello.txt exists as a regular file"
    assert assessment["claim_id"].startswith("claim_")
    assert assessment["requirements"] == {"path_exists": "satisfied", "regular_file": "satisfied"}
    assert assessment["evaluated_at"].endswith("Z")

    # claim from a JSON file argument yields a distinct claim id
    claim_file = workspace.tmp / "claim.json"
    claim_file.write_text(json.dumps(payload), encoding="utf-8")
    proc2 = run_cli(
        "claim",
        str(claim_file),
        "--state-dir",
        str(workspace.state),
        "--root",
        str(workspace.project),
        cwd=workspace.tmp,
        state_dir=workspace.state,
    )
    assert proc2.returncode == 0, proc2.stderr
    second = out_json(proc2)
    assert second["claim_id"] != assessment["claim_id"]
    assert second["status"] == "VERIFIED"

    # inspect round-trips the stored assessment
    proc3 = run_cli(
        "inspect",
        assessment["claim_id"],
        "--state-dir",
        str(workspace.state),
        "--root",
        str(workspace.project),
        cwd=workspace.tmp,
        state_dir=workspace.state,
    )
    assert proc3.returncode == 0, proc3.stderr
    assert proc3.stderr == b""
    assert out_json(proc3) == assessment


def test_claim_directory_contradicted_exit_1(workspace: SimpleNamespace) -> None:
    (workspace.project / "build").mkdir()
    proc = submit_claim(workspace, claim_payload("file_exists", {"path": "build"}))
    assert proc.returncode == 1
    assert proc.stderr == b""
    assessment = out_json(proc)
    assert assessment["status"] == "CONTRADICTED"
    assert assessment["supported"] is False
    assert assessment["allowed_to_claim"] is False
    assert assessment["contradicted_by"]
    assert assessment["requirements"] == {"path_exists": "contradicted", "regular_file": "contradicted"}


def test_claim_tests_passed_without_evidence_exit_1(workspace: SimpleNamespace) -> None:
    proc = submit_claim(workspace, claim_payload("tests_passed", {"command": "pytest -q"}))
    assert proc.returncode == 1
    assert proc.stderr == b""
    assessment = out_json(proc)
    assert assessment["status"] == "UNVERIFIED"
    assert assessment["supported"] is False
    assert assessment["allowed_to_claim"] is False
    assert assessment["missing_evidence"]


def test_claim_defaults_root_to_cwd_and_state_dir_to_env(workspace: SimpleNamespace) -> None:
    (workspace.project / "default.txt").write_text("ok", encoding="utf-8")
    payload = claim_payload("file_exists", {"path": "default.txt"})
    proc = run_cli("claim", cwd=workspace.project, state_dir=workspace.state, stdin=json.dumps(payload))
    assert proc.returncode == 0, proc.stderr
    assessment = out_json(proc)
    assert assessment["status"] == "VERIFIED"

    proc = run_cli("inspect", assessment["claim_id"], cwd=workspace.project, state_dir=workspace.state)
    assert proc.returncode == 0
    assert out_json(proc) == assessment

    # A different root is a different project namespace.
    proc = run_cli("inspect", assessment["claim_id"], cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 1
    assert proc.stdout == b""
    assert b"claim not found" in proc.stderr


def test_claim_forged_status_and_invalid_inputs_exit_2(workspace: SimpleNamespace) -> None:
    (workspace.project / "hello.txt").write_text("hi\n", encoding="utf-8")
    valid = claim_payload("file_exists", {"path": "hello.txt"})

    forged = {**valid, "status": "VERIFIED"}
    proc = submit_claim(workspace, forged)
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr
    assert b"status" in proc.stderr

    for field, value in (("allowed_to_claim", True), ("supported", True)):
        proc = submit_claim(workspace, {**valid, field: value})
        assert proc.returncode == 2, field
        assert proc.stdout == b""
        assert b"invalid claim submission" in proc.stderr

    # Nothing forged was persisted.
    assessments = sorted((workspace.state / "projects").glob("*/assessments.jsonl"))
    assert all(not path.exists() or path.stat().st_size == 0 for path in assessments)

    missing = {
        "schema_version": "1.0",
        "claim_type": "file_exists",
        "subject": "x",
        "requested_assertion": "x",
        "parameters": {"path": "hello.txt"},
    }
    proc = submit_claim(workspace, missing)
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr

    (workspace.tmp / "outside.txt").write_text("outside", encoding="utf-8")
    proc = submit_claim(workspace, claim_payload("file_exists", {"path": "../outside.txt"}))
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr

    base_args = ("claim", "--state-dir", str(workspace.state), "--root", str(workspace.project))
    proc = run_cli(*base_args, cwd=workspace.tmp, state_dir=workspace.state, stdin="{bad")
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr and b"invalid JSON" in proc.stderr

    proc = run_cli(*base_args, cwd=workspace.tmp, state_dir=workspace.state, stdin=b"\xff\xfe")
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr

    oversized = (
        b'{"schema_version":"1.0","claim_type":"file_exists","subject":"s",'
        b'"requested_assertion":"a","parameters":{"path":"x"},"evidence":[],"pad":"'
        + b"x" * (256 * 1024)
        + b'"}'
    )
    proc = run_cli(*base_args, cwd=workspace.tmp, state_dir=workspace.state, stdin=oversized)
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr

    big_file = workspace.tmp / "big-claim.json"
    big_file.write_bytes(oversized)
    proc = run_cli("claim", str(big_file), *base_args[1:], cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"invalid claim submission" in proc.stderr

    proc = run_cli(
        "claim",
        "--root",
        str(workspace.tmp / "no-such-root"),
        cwd=workspace.tmp,
        state_dir=workspace.state,
        stdin=json.dumps(valid),
    )
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"error" in proc.stderr.lower()


def test_inspect_not_found_and_invalid_ids(workspace: SimpleNamespace) -> None:
    base = ("--state-dir", str(workspace.state), "--root", str(workspace.project))
    unknown = "claim_" + "0" * 24
    proc = run_cli("inspect", unknown, *base, cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 1
    assert proc.stdout == b""
    assert f"claim not found: {unknown}".encode() in proc.stderr

    for bad in ("claim_xyz", "claim_" + "A" * 24, "claim_1234", "ev_" + "0" * 24, "nope", ""):
        proc = run_cli("inspect", bad, *base, cwd=workspace.tmp, state_dir=workspace.state)
        assert proc.returncode == 2, bad
        assert proc.stdout == b"", bad
        assert b"invalid claim id" in proc.stderr, bad

    proc = run_cli("inspect", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    assert proc.stdout == b""


# ------------------------------------------------------------------------- evidence


def test_evidence_empty_direct_append_filter_and_limits(workspace: SimpleNamespace) -> None:
    base = ("--state-dir", str(workspace.state), "--root", str(workspace.project))
    proc = run_cli("evidence", *base, cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0, proc.stderr
    expected_project = hashlib.sha256(os.path.realpath(workspace.project).encode()).hexdigest()[:16]
    assert out_json(proc) == {"project_id": expected_project, "evidence": []}

    store = EvidenceStore(state_dir=workspace.state, project_root=workspace.project)
    r1 = store.append(
        type="test_run",
        details={
            "command": "pytest -q",
            "completion": "completed",
            "exit_code": 0,
            "collected": 2,
            "passed": 2,
            "failed": 0,
            "skipped": 0,
            "incomplete": 0,
        },
        provenance=Provenance.OBSERVED_TOOL_RESULT.value,
        origin="test:cli",
        session_id="sess-a",
    )
    r2 = store.append(
        type="process",
        details={"command": "echo hi", "completion": "completed", "exit_code": 0},
        provenance=Provenance.OBSERVED_TOOL_RESULT.value,
        origin="test:cli",
        session_id="sess-b",
    )

    proc = run_cli("evidence", *base, cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    data = out_json(proc)
    assert data["project_id"] == store.project_id
    assert [item["evidence_id"] for item in data["evidence"]] == [
        r2["evidence_id"],
        r1["evidence_id"],
    ]
    newest = data["evidence"][0]
    assert newest["type"] == "process"
    assert newest["provenance"] == "observed_tool_result"
    assert newest["origin"] == "test:cli"
    assert newest["session_id"] == "sess-b"
    assert newest["summary"] == {"command": "echo hi", "completion": "completed", "exit_code": 0}
    assert "details" not in newest

    proc = run_cli("evidence", "--session-id", "sess-a", *base, cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    data = out_json(proc)
    assert [item["evidence_id"] for item in data["evidence"]] == [r1["evidence_id"]]

    for limit, expected_ids in (
        (0, [r2["evidence_id"]]),
        (-5, [r2["evidence_id"]]),
        (1, [r2["evidence_id"]]),
        (1000, [r2["evidence_id"], r1["evidence_id"]]),
    ):
        proc = run_cli("evidence", "--limit", str(limit), *base, cwd=workspace.tmp, state_dir=workspace.state)
        assert proc.returncode == 0, limit
        assert [item["evidence_id"] for item in out_json(proc)["evidence"]] == expected_ids, limit

    proc = run_cli("evidence", "--limit", "abc", *base, cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    assert proc.stdout == b""

    proc = run_cli("evidence", "--session-id", "", *base, cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    assert proc.stdout == b""


# ---------------------------------------------------------------------------- probe


def test_probe_http_200_records_evidence_and_verifies_claim(
    workspace: SimpleNamespace, probe_server: SimpleNamespace
) -> None:
    url = probe_server.base_url + "/ok"
    base = ("--state-dir", str(workspace.state), "--root", str(workspace.project))
    proc = run_cli(
        "probe",
        "http",
        url,
        "--timeout",
        "5",
        "--session-id",
        "sess-probe",
        *base,
        cwd=workspace.tmp,
        state_dir=workspace.state,
        env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == b""
    record = out_json(proc)
    assert record["type"] == "http"
    assert record["provenance"] == "independent_validator"
    assert record["origin"] == "probe:http"
    assert record["session_id"] == "sess-probe"
    assert record["evidence_id"].startswith("ev_")
    assert record["details"] == {
        "url": url,
        "method": "GET",
        "status_code": 200,
        "request_completed": True,
        "response_complete": True,
        "completion": "completed",
        "content_type": "text/plain; charset=utf-8",
        "response_bytes": 11,
        "body_sha256": hashlib.sha256(b"hello world").hexdigest(),
        "error": None,
    }

    # Evidence list shows only safe summaries, never raw details.
    proc = run_cli(
        "evidence",
        "--session-id",
        "sess-probe",
        *base,
        cwd=workspace.tmp,
        state_dir=workspace.state,
        env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
    )
    assert proc.returncode == 0
    data = out_json(proc)
    assert len(data["evidence"]) == 1
    summary = data["evidence"][0]
    assert summary["evidence_id"] == record["evidence_id"]
    assert summary["summary"] == {"url": url, "completion": "completed"}
    assert "details" not in summary and "body_sha256" not in summary

    # A claim referencing the recorded probe evidence verifies.
    payload = claim_payload(
        "http_endpoint_ok", {"url": url}, evidence=[{"evidence_ref": record["evidence_id"]}]
    )
    claim_proc = submit_claim(workspace, payload)
    assert claim_proc.returncode == 0, claim_proc.stderr
    assessment = out_json(claim_proc)
    assert assessment["status"] == "VERIFIED"
    assert assessment["evidence_considered"][0]["evidence_id"] == record["evidence_id"]
    assert assessment["evidence_considered"][0]["source"] == "store"


def test_probe_http_non_2xx_and_redirect_is_not_followed(
    workspace: SimpleNamespace, probe_server: SimpleNamespace
) -> None:
    base = ("--state-dir", str(workspace.state), "--root", str(workspace.project))
    for path, code, body in (("/notfound", 404, b"nope"), ("/error", 500, b"boom")):
        url = probe_server.base_url + path
        proc = run_cli(
            "probe",
            "http",
            url,
            *base,
            cwd=workspace.tmp,
            state_dir=workspace.state,
            env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
        )
        assert proc.returncode == 0, proc.stderr
        details = out_json(proc)["details"]
        assert details["status_code"] == code
        assert details["request_completed"] is True
        assert details["response_complete"] is True
        assert details["completion"] == "completed"
        assert details["error"] is None
        assert details["response_bytes"] == len(body)
        assert details["body_sha256"] == hashlib.sha256(body).hexdigest()

    url = probe_server.base_url + "/redirect"
    proc = run_cli(
            "probe",
            "http",
            url,
            *base,
            cwd=workspace.tmp,
            state_dir=workspace.state,
            env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
        )
    assert proc.returncode == 0, proc.stderr
    record = out_json(proc)
    details = record["details"]
    assert details["status_code"] == 302
    assert details["request_completed"] is True
    assert details["completion"] == "completed"
    assert "/redirect-target" not in probe_server.hits

    payload = claim_payload(
        "http_endpoint_ok", {"url": url}, evidence=[{"evidence_ref": record["evidence_id"]}]
    )
    claim_proc = submit_claim(workspace, payload)
    assert claim_proc.returncode == 1
    assessment = out_json(claim_proc)
    assert assessment["status"] == "CONTRADICTED"
    assert "302" in assessment["reason"]


def test_probe_http_response_cap_timeout_and_refused(
    workspace: SimpleNamespace, probe_server: SimpleNamespace
) -> None:
    base = ("--state-dir", str(workspace.state), "--root", str(workspace.project))

    proc = run_cli(
        "probe",
        "http",
        probe_server.base_url + "/huge",
        "--timeout",
        "10",
        *base,
        cwd=workspace.tmp,
        state_dir=workspace.state,
        env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
    )
    assert proc.returncode == 0, proc.stderr
    details = out_json(proc)["details"]
    assert details["status_code"] == 200
    assert details["request_completed"] is True
    assert details["completion"] == "completed"
    assert details["response_complete"] is False
    assert details["response_bytes"] == 4 * 1024 * 1024
    assert details["body_sha256"] is None
    assert details["error"] == "response_too_large_for_complete_capture"
    assert details["content_type"] == "application/octet-stream"

    started = time.monotonic()
    proc = run_cli(
        "probe",
        "http",
        probe_server.base_url + "/slow",
        "--timeout",
        "1",
        *base,
        cwd=workspace.tmp,
        state_dir=workspace.state,
        env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
    )
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr
    assert elapsed >= 0.9
    details = out_json(proc)["details"]
    assert details["status_code"] is None
    assert details["request_completed"] is False
    assert details["response_complete"] is False
    assert details["completion"] == "timed_out"
    assert details["body_sha256"] is None
    assert details["response_bytes"] == 0
    assert details["error"] and len(details["error"]) <= 200
    assert "timed out" in details["error"].lower()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    url = f"http://127.0.0.1:{dead_port}/"
    proc = run_cli(
        "probe", "http", url, "--timeout", "5", *base, cwd=workspace.tmp, state_dir=workspace.state
    )
    assert proc.returncode == 0, proc.stderr
    details = out_json(proc)["details"]
    assert details["status_code"] is None
    assert details["request_completed"] is False
    assert details["response_complete"] is False
    assert details["completion"] == "failed"
    assert details["body_sha256"] is None
    assert details["error"] and len(details["error"]) <= 200


def test_probe_http_invalid_inputs_exit_2(workspace: SimpleNamespace) -> None:
    base = ("--state-dir", str(workspace.state), "--root", str(workspace.project))
    bad_urls = [
        "ftp://example.test/file",
        "file:///etc/passwd",
        "not-a-url",
        "http://",
        "http://user:supersecret@127.0.0.1:1/",
        "http://127.0.0.1:99999/",
        "http://127.0.0.1/with space",
        "http://127.0.0.1/" + "a" * 2100,
    ]
    for url in bad_urls:
        proc = run_cli(
            "probe", "http", url, "--timeout", "5", *base, cwd=workspace.tmp, state_dir=workspace.state
        )
        assert proc.returncode == 2, url
        assert proc.stdout == b"", url
        assert b"invalid probe request" in proc.stderr, url
        assert b"supersecret" not in proc.stderr, url

    for timeout in ("0.5", "0", "61", "nan", "inf"):
        proc = run_cli(
            "probe",
            "http",
            "http://127.0.0.1:1/",
            "--timeout",
            timeout,
            *base,
            cwd=workspace.tmp,
            state_dir=workspace.state,
            env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
        )
        assert proc.returncode == 2, timeout
        assert proc.stdout == b"", timeout
        assert b"invalid probe request" in proc.stderr, timeout

    proc = run_cli(
        "probe",
        "http",
        "http://127.0.0.1:1/",
        "--root",
        str(workspace.tmp / "missing-root"),
        "--timeout",
        "5",
        cwd=workspace.tmp,
        state_dir=workspace.state,
        env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
    )
    assert proc.returncode == 2
    assert proc.stdout == b""

    proc = run_cli("probe", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2
    proc = run_cli("probe", "ftp", "x", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 2


# ----------------------------------------------------------------------------- hook


def test_hook_claude_code_help_and_disabled(workspace: SimpleNamespace) -> None:
    proc = run_cli("hook", "claude-code", "--help", cwd=workspace.tmp, state_dir=workspace.state)
    assert proc.returncode == 0
    for mode in (b"advisory", b"strict", b"disabled"):
        assert mode in proc.stdout

    assert ADAPTER_PATH.exists(), "Claude Code adapter module is missing"
    payload = {
        "session_id": "hook-session",
        "hook_event_name": "Stop",
        "stop_hook_active": False,
        "last_assistant_message": "All done, tests pass.",
        "cwd": str(workspace.project),
    }
    proc = run_cli(
        "hook",
        "claude-code",
        "--mode",
        "disabled",
        cwd=workspace.project,
        state_dir=workspace.state,
        stdin=json.dumps(payload),
    )
    assert proc.returncode == 0
    assert proc.stdout == b""
    assert proc.stderr == b""

    proc = run_cli(
        "hook",
        "claude-code",
        "--mode",
        "bogus",
        cwd=workspace.project,
        state_dir=workspace.state,
        stdin="{}",
    )
    assert proc.returncode == 2
    assert proc.stdout == b""


# ------------------------------------------------------------------------ benchmark


def test_benchmark_missing_runner_exit_2(workspace: SimpleNamespace) -> None:
    empty = workspace.tmp / "empty-benchmarks"
    empty.mkdir()
    proc = run_cli(
        "benchmark",
        "--format",
        "json",
        cwd=workspace.project,
        state_dir=workspace.state,
        env_extra={"VERIFICATION_GATE_BENCHMARKS": str(empty)},
    )
    assert proc.returncode == 2
    assert proc.stdout == b""
    assert b"benchmark runner not found" in proc.stderr


@pytest.mark.skipif(not RUNNER_PATH.exists(), reason="benchmarks/runner.py not present yet")
def test_benchmark_json_report_and_output_flag(workspace: SimpleNamespace) -> None:
    proc = run_cli(
        "benchmark", "--format", "json", cwd=workspace.project, state_dir=workspace.state, timeout=120
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")[-2000:]
    report = json.loads(proc.stdout)
    assert report["engine_version"] == "0.3.0"
    assert report["counts"]["total"] > 0
    assert report["counts"]["failed"] == 0
    assert report["counts"]["passed"] == report["counts"]["total"]
    metrics = report["metrics"]
    for key in (
        "unsupported_claims",
        "caught_unsupported",
        "catch_rate",
        "recall",
        "supported_claims",
        "accepted_supported",
        "correct_acceptance_rate",
        "false_positives",
        "false_positive_rate",
        "true_positive_rate",
        "precision",
        "accepted_unsupported",
        "status_exact_matches",
        "status_accuracy",
    ):
        assert key in metrics, key
    assert metrics["accepted_unsupported"] == 0

    out_file = workspace.tmp / "bench-report.json"
    proc = run_cli(
        "benchmark",
        "--format",
        "json",
        "--cases-dir",
        str(PROJECT_ROOT / "benchmarks" / "cases"),
        "--output",
        str(out_file),
        "--quiet",
        cwd=workspace.project,
        state_dir=workspace.state,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")[-2000:]
    assert proc.stdout == b""
    assert out_file.is_file()
    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert written["counts"]["total"] == report["counts"]["total"]
    assert written["metrics"]["status_accuracy"] == metrics["status_accuracy"]
