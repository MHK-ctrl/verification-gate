"""Standalone end-to-end workflows without Claude Code or any model.

Scenarios 1-10 from the standalone milestone, exercised through the real CLI,
engine, task store, validators, and evidence store in isolated temp dirs.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from verification_gate.evidence import EvidenceStore
from verification_gate.models import utcnow

ROOT = Path(__file__).resolve().parents[2]


class Workspace:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "project"
        self.root.mkdir()
        self.state = tmp_path / "state"

    def cli(self, *args: str, env_extra: dict[str, str] | None = None, timeout: float = 60) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PYTHONPATH": str(ROOT / "src"),
            "VERIFICATION_GATE_STATE_DIR": str(self.state),
            "VERIFICATION_GATE_ROOT": str(self.root),
        }
        env.pop("VERIFICATION_GATE_MODE", None)
        env.pop("VERIFICATION_GATE_ALLOW_PRIVATE", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-m", "verification_gate", *args],
            cwd=str(self.root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def begin(self, task_id: str, requirements: list[dict[str, object]], **extra: str) -> dict:
        proc = self.cli(
            "task",
            "begin",
            task_id,
            "--requirements-json",
            json.dumps(requirements),
            "--root",
            str(self.root),
            "--state-dir",
            str(self.state),
            *extra,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    def add_evidence(self, task_id: str, evidence_ref: str, requirement_id: str | None = None) -> subprocess.CompletedProcess[str]:
        args = ["task", "add-evidence", task_id, evidence_ref, "--root", str(self.root), "--state-dir", str(self.state)]
        if requirement_id:
            args += ["--requirement-id", requirement_id]
        return self.cli(*args)

    def evaluate(self, task_id: str) -> tuple[int, dict]:
        proc = self.cli(
            "task", "evaluate", task_id, "--root", str(self.root), "--state-dir", str(self.state)
        )
        return proc.returncode, json.loads(proc.stdout)

    def record(self, type: str, details: dict[str, object], **kwargs: object) -> str:
        store = EvidenceStore(state_dir=self.state, project_root=self.root)
        return str(store.append(type=type, details=details, origin="standalone-test", **kwargs)["evidence_id"])


def _test_run(**over: object) -> dict[str, object]:
    d: dict[str, object] = {
        "command": "pytest -q",
        "command_kind": "test",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "report_complete": True,
        "collected": 3,
        "passed": 3,
        "failed": 0,
        "skipped": 0,
        "incomplete": 0,
    }
    d.update(over)
    return d


def _run_test(ws: Workspace, detail: dict[str, object], **kwargs: object) -> str:
    return ws.record("test_run", detail, **kwargs)


def test_scenario_01_verified_file_modification(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    target = ws.root / "hello.txt"
    target.write_text("hello\n", encoding="utf-8")
    digest = hashlib.sha256(b"hello\n").hexdigest()
    ws.begin("file-task", [{"claim_type": "file_hash_matches", "parameters": {"path": "hello.txt", "sha256": digest}}])
    rc, evaluation = ws.evaluate("file-task")
    assert rc == 0
    assert evaluation["status"] == "complete"
    assert evaluation["requirements"][0]["assessment_status"] == "VERIFIED"
    completed = ws.cli("task", "complete", "file-task", "--root", str(ws.root), "--state-dir", str(ws.state))
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["completed_at"]

    # Wrong hash: same file, different expected digest must NOT verify.
    ws.begin("file-wrong-task", [{"claim_type": "file_hash_matches", "parameters": {"path": "hello.txt", "sha256": "0" * 64}}])
    rc_wrong, eval_wrong = ws.evaluate("file-wrong-task")
    assert rc_wrong == 1
    assert eval_wrong["requirements"][0]["assessment_status"] == "CONTRADICTED"


def test_scenario_02_missing_evidence(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.begin("missing-task", [{"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}}])
    rc, evaluation = ws.evaluate("missing-task")
    assert rc == 1
    assert evaluation["status"] == "incomplete"
    assert evaluation["requirements"][0]["assessment_status"] == "UNVERIFIED"
    assert evaluation["missing"]


def test_scenario_03_partial_evidence(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.begin(
        "partial-task",
        [
            {
                "claim_type": "tests_passed",
                "parameters": {"command": "pytest -q"},
                "max_evidence_age_seconds": 3600,
            }
        ],
    )
    ref = _run_test(ws, _test_run(report_complete=False, passed=None, collected=None))
    assert ws.add_evidence("partial-task", ref).returncode == 0
    rc, evaluation = ws.evaluate("partial-task")
    assert rc == 1
    assert evaluation["requirements"][0]["assessment_status"] == "PARTIAL"
    assert evaluation["status"] == "incomplete"


def test_scenario_04_contradictory_evidence(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.begin(
        "contradiction-task",
        [
            {
                "claim_type": "command_succeeded",
                "parameters": {"command": "echo ok"},
                "max_evidence_age_seconds": 3600,
            }
        ],
    )
    same = utcnow()
    ok = ws.record(
        "process",
        {"command": "echo ok", "command_kind": "generic", "completion": "completed", "exit_code": 0, "background": False},
        observed_at=same,
    )
    bad = ws.record(
        "process",
        {"command": "echo ok", "command_kind": "generic", "completion": "completed", "exit_code": 1, "background": False},
        observed_at=same,
    )
    assert ws.add_evidence("contradiction-task", ok).returncode == 0
    assert ws.add_evidence("contradiction-task", bad).returncode == 0
    rc, evaluation = ws.evaluate("contradiction-task")
    assert rc == 1
    assert evaluation["requirements"][0]["assessment_status"] == "CONTRADICTED"


def test_scenario_05_stale_evidence(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.begin(
        "stale-task",
        [
            {
                "claim_type": "tests_passed",
                "parameters": {"command": "pytest -q"},
                "max_evidence_age_seconds": 60,
            }
        ],
    )
    ref = _run_test(ws, _test_run(), observed_at=utcnow() - timedelta(hours=2))
    assert ws.add_evidence("stale-task", ref).returncode == 0
    rc, evaluation = ws.evaluate("stale-task")
    assert rc == 1
    assert evaluation["requirements"][0]["assessment_status"] == "STALE"


def test_scenario_06_tampered_evidence_detected(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ref = _run_test(ws, _test_run())
    ws.begin("tamper-task", [{"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}}])
    assert ws.add_evidence("tamper-task", ref).returncode == 0
    verify = ws.cli("evidence", "--verify", "--root", str(ws.root), "--state-dir", str(ws.state))
    assert verify.returncode == 0
    assert json.loads(verify.stdout)["ok"] is True

    store = EvidenceStore(state_dir=ws.state, project_root=ws.root)
    lines = store.evidence_path.read_text(encoding="utf-8").splitlines(keepends=True)
    tampered = lines[0].replace('"exit_code":0', '"exit_code":9')
    assert tampered != lines[0]
    store.evidence_path.write_text(tampered, encoding="utf-8")

    broken = ws.cli("evidence", "--verify", "--root", str(ws.root), "--state-dir", str(ws.state))
    assert broken.returncode == 1
    report = json.loads(broken.stdout)
    assert report["ok"] is False and report["errors"]
    rc, evaluation = ws.evaluate("tamper-task")
    assert rc == 1
    assert evaluation["requirements"][0]["assessment_status"] != "VERIFIED"


def test_scenario_07_cross_task_isolation(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.begin(
        "task-a",
        [{"claim_type": "tests_passed", "parameters": {"command": "pytest tests/a"}, "max_evidence_age_seconds": 3600}],
    )
    ws.begin(
        "task-b",
        [{"claim_type": "tests_passed", "parameters": {"command": "pytest tests/b"}, "max_evidence_age_seconds": 3600}],
    )
    ref = _run_test(ws, _test_run(command="pytest tests/a"))
    assert ws.add_evidence("task-a", ref).returncode == 0
    rc_a, eval_a = ws.evaluate("task-a")
    assert rc_a == 0 and eval_a["requirements"][0]["assessment_status"] == "VERIFIED"
    # Task B has no evidence of its own.
    rc_b, eval_b = ws.evaluate("task-b")
    assert rc_b == 1 and eval_b["requirements"][0]["assessment_status"] == "UNVERIFIED"
    # Even attaching task A's evidence to task B cannot satisfy a different command.
    assert ws.add_evidence("task-b", ref).returncode == 0
    rc_b2, eval_b2 = ws.evaluate("task-b")
    assert rc_b2 == 1 and eval_b2["requirements"][0]["assessment_status"] == "UNVERIFIED"


def test_scenario_08_failed_test_not_overwritten_by_assertion(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.begin(
        "failed-test-task",
        [{"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}, "max_evidence_age_seconds": 3600}],
    )
    failed = _run_test(ws, _test_run(exit_code=1, passed=2, failed=1))
    assert ws.add_evidence("failed-test-task", failed).returncode == 0
    rc, evaluation = ws.evaluate("failed-test-task")
    assert rc == 1
    assert evaluation["requirements"][0]["assessment_status"] == "CONTRADICTED"

    # An agent-reported assertion is not independent evidence and cannot flip the result.
    store = EvidenceStore(state_dir=ws.state, project_root=ws.root)
    assertion = str(
        store.append(
            type="agent_assertion",
            details={"command": "pytest -q", "completion": "completed", "exit_code": 0, "background": False},
            provenance="agent_reported",
            origin="standalone-test",
        )["evidence_id"]
    )
    assert ws.add_evidence("failed-test-task", assertion).returncode == 0
    rc2, eval2 = ws.evaluate("failed-test-task")
    assert rc2 == 1
    assert eval2["requirements"][0]["assessment_status"] == "CONTRADICTED"


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    out = subprocess.run(
        ["git", *args], cwd=str(repo), env=env, check=True, capture_output=True, text=True, timeout=30
    )
    return out.stdout.strip()


def test_scenario_09_real_git_verification(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    _git(ws.root, "init", "-q", "-b", "main")
    _git(ws.root, "config", "user.name", "Standalone Test")
    _git(ws.root, "config", "user.email", "test@example.invalid")
    (ws.root / "app.py").write_text("print('ok')\n", encoding="utf-8")
    _git(ws.root, "add", "app.py")
    _git(ws.root, "commit", "-q", "-m", "initial")
    commit = _git(ws.root, "rev-parse", "HEAD")

    ws.begin(
        "git-task",
        [
            {"claim_type": "git_commit_exists", "parameters": {"commit": commit, "repo": "."}},
            {"claim_type": "git_changes_committed", "parameters": {"repo": "."}},
        ],
    )
    rc, evaluation = ws.evaluate("git-task")
    assert rc == 0
    assert all(item["assessment_status"] == "VERIFIED" for item in evaluation["requirements"])

    ws.begin(
        "git-bad-task",
        [{"claim_type": "git_commit_exists", "parameters": {"commit": "deadbeef" * 5, "repo": "."}}],
    )
    rc_bad, eval_bad = ws.evaluate("git-bad-task")
    assert rc_bad == 1
    assert eval_bad["requirements"][0]["assessment_status"] in ("UNVERIFIED", "CONTRADICTED")


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/ok":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(500)
            self.end_headers()

    def log_message(self, *args: object) -> None:
        return


def test_scenario_10_http_verification_and_ssrf_policy(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        ws = Workspace(tmp_path)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        # Default policy refuses private/loopback targets.
        blocked = ws.cli(
            "probe", "http", base + "/ok", "--root", str(ws.root), "--state-dir", str(ws.state)
        )
        assert blocked.returncode == 0
        blocked_record = json.loads(blocked.stdout)
        assert blocked_record["details"]["completion"] != "completed"

        ok = ws.cli(
            "probe", "http", base + "/ok", "--root", str(ws.root), "--state-dir", str(ws.state),
            env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
        )
        assert ok.returncode == 0, ok.stderr
        ok_record = json.loads(ok.stdout)
        assert ok_record["details"]["status_code"] == 200
        ws.begin("http-ok-task", [{"claim_type": "http_endpoint_ok", "parameters": {"url": base + "/ok"}}])
        assert ws.add_evidence("http-ok-task", ok_record["evidence_id"]).returncode == 0
        rc, evaluation = ws.evaluate("http-ok-task")
        assert rc == 0 and evaluation["requirements"][0]["assessment_status"] == "VERIFIED"

        fail = ws.cli(
            "probe", "http", base + "/fail", "--root", str(ws.root), "--state-dir", str(ws.state),
            env_extra={"VERIFICATION_GATE_ALLOW_PRIVATE": "1"},
        )
        fail_record = json.loads(fail.stdout)
        ws.begin("http-fail-task", [{"claim_type": "http_endpoint_ok", "parameters": {"url": base + "/fail"}}])
        assert ws.add_evidence("http-fail-task", fail_record["evidence_id"]).returncode == 0
        rc_bad, eval_bad = ws.evaluate("http-fail-task")
        assert rc_bad == 1 and eval_bad["requirements"][0]["assessment_status"] == "CONTRADICTED"

        malformed = ws.cli(
            "probe", "http", "ftp://example.com/x", "--root", str(ws.root), "--state-dir", str(ws.state)
        )
        assert malformed.returncode == 2
        # Credentials in URLs are rejected before any request.
        creds = ws.cli(
            "probe", "http", "http://user:pass@127.0.0.1:1/", "--root", str(ws.root), "--state-dir", str(ws.state)
        )
        assert creds.returncode == 2
    finally:
        server.shutdown()
        server.server_close()


def test_cli_workflow_policy_health_and_reports(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    policy = ws.root / "verification-gate.toml"
    init = ws.cli("policy", "init", "--path", str(policy))
    assert init.returncode == 0, init.stderr
    check = ws.cli("policy", "check", "--path", str(policy))
    assert check.returncode == 0 and json.loads(check.stdout)["ok"] is True
    health = ws.cli("health", "--root", str(ws.root), "--state-dir", str(ws.state))
    assert health.returncode == 0
    report = json.loads(health.stdout)
    assert report["engine_version"] == "0.3.0"
    assert report["store"]["integrity_errors"] == []

    begin = ws.begin("policy-task", [])
    assert begin["requirement_count"] == 0
    # Report as human text and as JSON
    text = ws.cli("task", "report", "policy-task", "--root", str(ws.root), "--state-dir", str(ws.state))
    assert text.returncode == 1  # empty requirements never complete
    assert "task: policy-task" in text.stdout
    as_json = ws.cli(
        "task", "report", "policy-task", "--format", "json", "--root", str(ws.root), "--state-dir", str(ws.state)
    )
    assert json.loads(as_json.stdout)["evaluation"]["status"] == "incomplete"
    # No claude CLI or model call is involved anywhere in this workflow.
    assert "claude" not in json.dumps(report).lower()


def test_policy_change_detected_without_explicit_policy_flag(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    policy = ws.root / "verification-gate.toml"
    assert ws.cli("policy", "init", "--path", str(policy)).returncode == 0
    ws.begin(
        "policy-change-task",
        [{"claim_type": "file_exists", "parameters": {"path": "hello.txt"}}],
    )
    (ws.root / "hello.txt").write_text("hello\n", encoding="utf-8")
    rc, evaluation = ws.evaluate("policy-change-task")
    assert rc == 0 and evaluation["status"] == "complete"
    # Change the project policy; evaluation without --policy must now detect mismatch.
    text = policy.read_text(encoding="utf-8").replace('mode = "advisory"', 'mode = "strict"')
    policy.write_text(text, encoding="utf-8")
    rc2, evaluation2 = ws.evaluate("policy-change-task")
    assert rc2 == 1
    assert evaluation2["status"] == "policy_mismatch"
    # Deleting the project policy after task creation must also be detected (CLI
    # falls back to the shared default policy, which differs from the recorded one).
    policy.unlink()
    rc3, evaluation3 = ws.evaluate("policy-change-task")
    assert rc3 == 1
    assert evaluation3["status"] == "policy_mismatch"
