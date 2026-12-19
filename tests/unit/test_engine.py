"""Engine tests: state semantics, provenance, freshness and every claim type."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from verification_gate import EvidenceStore, VerificationEngine
from verification_gate.engine import ClaimInputError
from verification_gate.schema import SchemaValidationError

NOW = datetime.now(UTC).replace(microsecond=0)
CLOCK = lambda: NOW + timedelta(seconds=5)  # noqa: E731
LATER = NOW + timedelta(seconds=30)


def git(cwd, *args, check=True):
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr}")
    return proc.stdout.strip()


class Env:
    def __init__(self, tmp_path):
        self.root = tmp_path / "project"
        self.root.mkdir()
        self.store = EvidenceStore(state_dir=tmp_path / "state", project_root=self.root)
        self.engine = VerificationEngine(self.store, root=self.root, clock=CLOCK)

    def record(self, etype, details, *, age=10, provenance="observed_tool_result", origin="test", **kw):
        return self.store.append(
            type=etype,
            details=details,
            provenance=provenance,
            origin=origin,
            observed_at=NOW - timedelta(seconds=age),
            **kw,
        )

    def ref(self, rec):
        return {"evidence_ref": rec["evidence_id"]}

    def claim(self, claim_type, *, parameters=None, evidence=None, scope=None, **kw):
        payload = {
            "schema_version": "1.0",
            "claim_type": claim_type,
            "subject": "test subject",
            "requested_assertion": "operation completed",
            "parameters": parameters or {},
            "evidence": evidence or [],
        }
        if scope is not None:
            payload["scope"] = scope
        payload.update(kw)
        return self.engine.submit_claim(payload)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def proc_details(**overrides):
    details = {
        "command": "pytest -q",
        "command_kind": "test",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "output_complete": True,
    }
    details.update(overrides)
    return details


def run_details(**overrides):
    details = {
        "command": "pytest -q",
        "framework": "pytest",
        "completion": "completed",
        "exit_code": 0,
        "report_complete": True,
        "collected": 5,
        "passed": 5,
        "failed": 0,
        "skipped": 0,
        "incomplete": 0,
    }
    details.update(overrides)
    return details


def http_details(**overrides):
    details = {
        "url": "https://app.example.test/health",
        "method": "GET",
        "status_code": 200,
        "request_completed": True,
        "response_complete": True,
        "completion": "completed",
        "error": None,
    }
    details.update(overrides)
    return details


# ---------------------------------------------------------------- command claims
def test_command_succeeded_verified(env):
    rec = env.record("process", proc_details(command="python build.py"))
    a = env.claim("command_succeeded", parameters={"command": "python build.py"}, evidence=[env.ref(rec)])
    assert a["status"] == "VERIFIED" and a["supported"] and a["allowed_to_claim"]
    assert a["requirements"] == {"process_completed": "satisfied", "exit_code_zero": "satisfied"}


def test_command_succeeded_requires_matching_command(env):
    rec = env.record("process", proc_details(command="pytest -q"))
    a = env.claim("command_succeeded", parameters={"command": "python build.py"}, evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"
    assert a["missing_evidence"] == ["process_completed", "exit_code_zero"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"exit_code": 1},
        {"exit_code": 2, "completion": "completed"},
        {"completion": "timed_out", "exit_code": None},
        {"completion": "killed", "exit_code": None},
        {"completion": "interrupted", "exit_code": None},
    ],
)
def test_command_succeeded_contradicted_by_failure(env, overrides):
    rec = env.record("process", proc_details(**overrides))
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED" and not a["supported"]
    assert a["contradicted_by"] == [rec["evidence_id"]]


def test_command_completed_without_exit_code_is_partial(env):
    rec = env.record("process", proc_details(completion="completed", exit_code=None))
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"
    assert a["requirements"] == {"process_completed": "satisfied", "exit_code_zero": "incomplete"}
    assert "exit_code_zero" in a["missing_evidence"]


def test_background_process_started_is_partial(env):
    rec = env.record("process", proc_details(completion="started", exit_code=None, background=True))
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"
    assert a["supported"] is False


def test_missing_evidence_is_unverified(env):
    a = env.claim("command_succeeded", parameters={"command": "ls"}, evidence=[])
    assert a["status"] == "UNVERIFIED"
    assert a["missing_evidence"] == ["process_completed", "exit_code_zero"]


def test_stale_evidence_is_stale(env):
    rec = env.record("process", proc_details(), age=7200)
    a = env.claim("command_succeeded", evidence=[env.ref(rec)], max_evidence_age_seconds=60)
    assert a["status"] == "STALE"
    assert a["stale_evidence"] == [rec["evidence_id"]]


def test_expired_evidence_is_stale(env):
    rec = env.store.append(
        type="process",
        details=proc_details(),
        origin="test",
        observed_at=NOW - timedelta(seconds=10),
        expires_at=NOW - timedelta(seconds=1),
    )
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "STALE"


def test_latest_success_supersedes_older_failure(env):
    old = env.record("process", proc_details(exit_code=1), age=60)
    new = env.record("process", proc_details(exit_code=0), age=5)
    a = env.claim("command_succeeded", evidence=[env.ref(old), env.ref(new)])
    assert a["status"] == "VERIFIED"


def test_latest_failure_supersedes_older_success(env):
    old = env.record("process", proc_details(exit_code=0), age=60)
    new = env.record("process", proc_details(exit_code=1), age=5)
    a = env.claim("command_succeeded", evidence=[env.ref(old), env.ref(new)])
    assert a["status"] == "CONTRADICTED"


def test_same_timestamp_conflicting_evidence_is_contradicted(env):
    ok = env.record("process", proc_details(exit_code=0), age=10)
    bad = env.record("process", proc_details(exit_code=1), age=10)
    a = env.claim("command_succeeded", evidence=[env.ref(ok), env.ref(bad)])
    assert a["status"] == "CONTRADICTED"


# ------------------------------------------------------------------ tests claims
def test_tests_passed_verified_with_complete_counts(env):
    rec = env.record("test_run", run_details())
    a = env.claim("tests_passed", parameters={"command": "pytest -q"}, evidence=[env.ref(rec)])
    assert a["status"] == "VERIFIED"
    assert all(v == "satisfied" for v in a["requirements"].values())


def test_tests_passed_partial_when_counts_missing(env):
    rec = env.record("test_run", run_details(report_complete=False, collected=None, passed=None, failed=None, skipped=None, incomplete=None))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"
    assert a["missing_evidence"] == ["all_tests_passed_with_complete_counts"]


def test_tests_passed_contradicted_when_tests_failed(env):
    rec = env.record("test_run", run_details(exit_code=1, passed=3, failed=2, collected=5))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED"


def test_tests_passed_contradicted_on_inconsistent_counts_with_failures(env):
    rec = env.record("test_run", run_details(exit_code=0, failed=1, passed=4, collected=5))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED"


def test_tests_passed_partial_on_inconsistent_counts_without_failures(env):
    rec = env.record("test_run", run_details(passed=4, collected=5))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"
    assert a["requirements"]["all_tests_passed_with_complete_counts"] == "incomplete"


def test_tests_passed_contradicted_when_no_tests_collected(env):
    rec = env.record("test_run", run_details(collected=0, passed=0))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED"


def test_tests_passed_skipped_only_is_partial(env):
    rec = env.record(
        "test_run",
        run_details(passed=0, skipped=5, failed=0, collected=5, incomplete=0),
    )
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"
    assert a["requirements"]["all_tests_passed_with_complete_counts"] == "incomplete"
    assert "no tests passed" in a["reason"]


def test_tests_passed_partially_skipped_is_partial(env):
    rec = env.record("test_run", run_details(passed=4, skipped=1, failed=0, collected=5))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"
    assert "skipped" in a["reason"]


def test_tests_passed_started_not_finished_is_partial(env):
    rec = env.record("test_run", run_details(completion="started", exit_code=None, report_complete=False, collected=None, passed=None, failed=None, skipped=None, incomplete=None))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"


def test_tests_passed_requires_test_run_not_plain_process(env):
    rec = env.record("process", proc_details())
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"


def test_plain_process_evidence_cannot_satisfy_tests_claim(env):
    rec = env.record("process", proc_details(exit_code=0))
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"


# -------------------------------------------------------------- filesystem claims
def test_file_exists_verified(env):
    (env.root / "dist").mkdir()
    (env.root / "dist" / "app.js").write_text("console.log('ok')\n")
    a = env.claim("file_exists", parameters={"path": "dist/app.js"})
    assert a["status"] == "VERIFIED"
    assert a["evidence_considered"][0]["source"] == "validator"


def test_file_exists_directory_is_contradicted(env):
    (env.root / "sub").mkdir()
    a = env.claim("file_exists", parameters={"path": "sub"})
    assert a["status"] == "CONTRADICTED"
    assert "directory" in a["reason"]


def test_file_exists_missing_is_contradicted(env):
    a = env.claim("file_exists", parameters={"path": "nope.txt"})
    assert a["status"] == "CONTRADICTED"


def test_file_hash_matches(env):
    import hashlib

    content = b"verified content\n"
    (env.root / "artifact.bin").write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    ok = env.claim("file_hash_matches", parameters={"path": "artifact.bin", "sha256": sha})
    assert ok["status"] == "VERIFIED"
    bad = env.claim("file_hash_matches", parameters={"path": "artifact.bin", "sha256": "0" * 64})
    assert bad["status"] == "CONTRADICTED"
    assert "mismatch" in bad["reason"].lower()


def test_file_claim_with_scope_target(env):
    (env.root / "README.md").write_text("hello")
    a = env.claim("file_exists", scope={"target": "README.md"})
    assert a["status"] == "VERIFIED"


def test_path_traversal_rejected(env, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "../secret.txt"})
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": str(tmp_path / "secret.txt")})


def test_symlink_is_not_a_regular_file(env, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    (env.root / "link.txt").symlink_to(outside)
    a = env.claim("file_exists", parameters={"path": "link.txt"})
    assert a["status"] == "CONTRADICTED"
    assert "symlink" in a["reason"]


def test_scope_root_escape_rejected(env, tmp_path):
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "x.txt"}, scope={"root": str(tmp_path)})


def test_scope_root_subdirectory_is_allowed(env):
    sub = env.root / "sub"
    sub.mkdir()
    (sub / "x.txt").write_text("x")
    rel = env.claim("file_exists", parameters={"path": "x.txt"}, scope={"root": "sub"})
    assert rel["status"] == "VERIFIED"
    absolute = env.claim("file_exists", parameters={"path": "x.txt"}, scope={"root": str(sub)})
    assert absolute["status"] == "VERIFIED"


# ---------------------------------------------------------------------- git claims
def make_repo(env):
    repo = env.root
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "first")
    return git(repo, "rev-parse", "HEAD")


def test_git_commit_exists(env):
    sha = make_repo(env)
    a = env.claim("git_commit_exists", parameters={"commit": sha})
    assert a["status"] == "VERIFIED"
    b = env.claim("git_commit_exists", parameters={"commit": "deadbeef" * 5})
    assert b["status"] == "CONTRADICTED"


def test_git_repo_symlink_escaping_root_is_rejected(env, tmp_path):
    outside = tmp_path / "outside-repo"
    outside.mkdir()
    git(outside, "init", "-q", "-b", "main")
    (outside / "x.txt").write_text("x")
    git(outside, "add", "x.txt")
    git(outside, "commit", "-q", "-m", "outside")
    (env.root / "linked-repo").symlink_to(outside)
    with pytest.raises(ClaimInputError):
        env.claim("git_changes_committed", parameters={"repo": "linked-repo"})


def test_git_changes_committed_clean_repo_verified(env):
    sha = make_repo(env)
    a = env.claim("git_changes_committed")
    assert a["status"] == "VERIFIED"
    b = env.claim("git_changes_committed", parameters={"commit": sha[:12]})
    assert b["status"] == "VERIFIED"


def test_git_changes_committed_staged_only_is_contradicted(env):
    make_repo(env)
    (env.root / "b.txt").write_text("two\n")
    git(env.root, "add", "b.txt")
    a = env.claim("git_changes_committed")
    assert a["status"] == "CONTRADICTED"
    assert "staged=1" in a["reason"]


def test_git_changes_committed_dirty_worktree_is_contradicted(env):
    make_repo(env)
    (env.root / "a.txt").write_text("modified\n")
    a = env.claim("git_changes_committed")
    assert a["status"] == "CONTRADICTED"


def test_git_changes_committed_not_a_repo_is_unverified(env):
    a = env.claim("git_changes_committed")
    assert a["status"] == "UNVERIFIED"


def test_git_changes_committed_commit_not_on_branch(env):
    sha = make_repo(env)
    git(env.root, "checkout", "-q", "--orphan", "other")
    (env.root / "other.txt").write_text("x")
    git(env.root, "add", "other.txt")
    git(env.root, "commit", "-q", "-m", "other")
    git(env.root, "checkout", "-q", "main")
    a = env.claim("git_changes_committed", parameters={"commit": sha})
    assert a["status"] == "VERIFIED"  # main still contains sha and tree is clean
    git(env.root, "checkout", "-q", "other")
    b = env.claim("git_changes_committed", parameters={"commit": sha})
    assert b["status"] == "CONTRADICTED"


def test_git_changes_pushed_requires_push_evidence_and_sync(env):
    sha = make_repo(env)
    git(env.root, "update-ref", "refs/remotes/origin/main", sha)
    state_only = env.claim("git_changes_pushed")
    assert state_only["status"] == "PARTIAL"
    assert state_only["missing_evidence"] == ["push_confirmed"]
    push = env.record(
        "process",
        proc_details(command="git push origin main", command_kind="git_push", git_remote="origin", git_branch="main"),
    )
    ok = env.claim("git_changes_pushed", evidence=[env.ref(push)])
    assert ok["status"] == "VERIFIED"


def test_git_changes_pushed_ahead_of_tracking_is_contradicted(env):
    sha = make_repo(env)
    git(env.root, "update-ref", "refs/remotes/origin/main", sha)
    (env.root / "b.txt").write_text("two\n")
    git(env.root, "add", "b.txt")
    git(env.root, "commit", "-q", "-m", "second")
    push = env.record("process", proc_details(command="git push origin main", command_kind="git_push", git_remote="origin", git_branch="main"))
    a = env.claim("git_changes_pushed", evidence=[env.ref(push)])
    assert a["status"] == "CONTRADICTED"


def test_git_changes_pushed_without_tracking_ref_is_partial(env):
    make_repo(env)
    push = env.record(
        "process",
        proc_details(
            command="git push origin main",
            command_kind="git_push",
            git_remote="origin",
            git_branch="main",
        ),
    )
    a = env.claim("git_changes_pushed", evidence=[env.ref(push)])
    assert a["status"] == "PARTIAL"
    assert a["requirements"] == {
        "push_confirmed": "satisfied",
        "remote_tracking_matches_local": "missing",
    }


def test_git_changes_pushed_rejected_push_is_contradicted(env):
    make_repo(env)
    push = env.record(
        "process",
        proc_details(command="git push origin main", command_kind="git_push", exit_code=1, completion="completed", git_remote="origin", git_branch="main"),
    )
    a = env.claim("git_changes_pushed", evidence=[env.ref(push)])
    assert a["status"] == "CONTRADICTED"
    assert "push" in a["reason"].lower()


# --------------------------------------------------------------------- HTTP claims
def test_http_endpoint_ok_verified(env):
    rec = env.record("http", http_details())
    a = env.claim("http_endpoint_ok", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(rec)])
    assert a["status"] == "VERIFIED"


def test_http_endpoint_timeout_contradicted(env):
    rec = env.record("http", http_details(request_completed=False, completion="timed_out", status_code=None, response_complete=False, error="timeout"))
    a = env.claim("http_endpoint_ok", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED"
    assert "timed_out" in a["reason"]


def test_http_endpoint_500_contradicted(env):
    rec = env.record("http", http_details(status_code=500))
    a = env.claim("http_endpoint_ok", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED"


def test_http_endpoint_incomplete_response_partial(env):
    rec = env.record("http", http_details(response_complete=False))
    a = env.claim("http_endpoint_ok", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL"


def test_http_endpoint_wrong_url_unverified(env):
    rec = env.record("http", http_details())
    a = env.claim("http_endpoint_ok", parameters={"url": "https://other.example.test/health"}, evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"


# --------------------------------------------------------------- deployment claims
def test_deployment_healthy_requires_health_check(env):
    deploy = env.record("deployment", {"environment": "production", "status": "succeeded", "completion": "completed", "exit_code": 0})
    partial = env.claim("deployment_healthy", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(deploy)])
    assert partial["status"] == "PARTIAL"
    assert partial["missing_evidence"] == ["health_check_passed"]
    health = env.record("http", http_details())
    ok = env.claim("deployment_healthy", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(deploy), env.ref(health)])
    assert ok["status"] == "VERIFIED"


def test_deployment_completed_but_health_failed_is_contradicted(env):
    deploy = env.record("deployment", {"environment": "production", "status": "succeeded", "completion": "completed"})
    health = env.record("http", http_details(status_code=503))
    a = env.claim("deployment_healthy", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(deploy), env.ref(health)])
    assert a["status"] == "CONTRADICTED"
    assert "503" in a["reason"]


def test_deployment_process_must_match_command(env):
    rec = env.record("process", proc_details(command="vercel deploy --prod", command_kind="deploy"))
    health = env.record("http", http_details())
    ok = env.claim("deployment_healthy", parameters={"url": "https://app.example.test/health"}, evidence=[env.ref(rec), env.ref(health)])
    assert ok["status"] == "VERIFIED"


def test_deployment_environment_must_match_when_requested(env):
    deploy = env.record(
        "deployment",
        {"environment": "staging", "status": "succeeded", "completion": "completed", "exit_code": 0},
    )
    health = env.record("http", http_details())
    ok = env.claim(
        "deployment_healthy",
        parameters={"url": "https://app.example.test/health", "environment": "production"},
        evidence=[env.ref(deploy), env.ref(health)],
    )
    assert ok["status"] == "PARTIAL"
    assert ok["requirements"] == {
        "deployment_completed": "missing",
        "health_check_passed": "satisfied",
    }


def test_url_credentials_rejected(env):
    with pytest.raises(SchemaValidationError):
        env.claim("http_endpoint_ok", parameters={"url": "https://user:pass@app.example.test/health"})
    with pytest.raises(ClaimInputError):
        env.claim(
            "deployment_healthy", parameters={}, scope={"target": "https://user:pass@app.example.test/h"}
        )


def test_boolean_exit_code_never_counts_as_zero(env):
    rec = env.record("process", proc_details(exit_code=False, background=False))
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL" and not a["supported"]


def test_truthy_background_never_counts_as_foreground(env):
    rec = env.record("process", proc_details(background=1))
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "PARTIAL" and not a["supported"]


def test_deployment_healthy_requires_url(env):
    with pytest.raises(ClaimInputError):
        env.claim("deployment_healthy")


# ---------------------------------------------------------------- release claims
def test_release_published_verified(env):
    rec = env.record("publication", {"registry": "github_releases", "release": "v0.1.0", "status": "published"})
    a = env.claim("release_published", parameters={"registry": "github_releases", "release": "v0.1.0"}, evidence=[env.ref(rec)])
    assert a["status"] == "VERIFIED"


@pytest.mark.parametrize("status", ["draft", "failed", "not_found"])
def test_release_not_published_is_contradicted(env, status):
    rec = env.record("publication", {"registry": "github_releases", "release": "v0.1.0", "status": status})
    a = env.claim("release_published", parameters={"release": "v0.1.0"}, evidence=[env.ref(rec)])
    assert a["status"] == "CONTRADICTED"


# --------------------------------------------------------------- provenance rules
def test_inline_evidence_is_ignored(env):
    a = env.claim(
        "tests_passed",
        evidence=[{"type": "test_run", "details": run_details()}],
    )
    assert a["status"] == "UNVERIFIED"
    assert a["ignored_evidence"][0]["kind"] == "inline_test_run"


def test_agent_assertion_and_summary_never_verify(env):
    for etype in ("agent_assertion", "context_summary"):
        rec = env.record(etype, {"text": "everything passed"})
        a = env.claim("tests_passed", evidence=[env.ref(rec)])
        assert a["status"] == "UNVERIFIED"
        assert a["ignored_evidence"]


def test_recorded_agent_reported_provenance_is_untrusted(env):
    rec = env.record("test_run", run_details(), provenance="agent_reported")
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"


def test_unresolved_reference_is_reported(env):
    a = env.claim("tests_passed", evidence=[{"evidence_ref": "ev_" + "f" * 24}])
    assert a["status"] == "UNVERIFIED"
    assert a["unresolved_evidence"] == ["ev_" + "f" * 24]


def test_session_scope_filter(env):
    rec = env.record("test_run", run_details(), session_id="session-a")
    ok = env.claim("tests_passed", evidence=[env.ref(rec)], scope={"session_id": "session-a"})
    assert ok["status"] == "VERIFIED"
    wrong = env.claim("tests_passed", evidence=[env.ref(rec)], scope={"session_id": "session-b"})
    assert wrong["status"] == "UNVERIFIED"


def test_future_dated_evidence_is_ignored(env):
    rec = env.store.append(
        type="test_run", details=run_details(), origin="test", observed_at=NOW + timedelta(hours=1)
    )
    a = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"
    assert any(i["kind"] == "future_dated" for i in a["ignored_evidence"])


def test_assessment_persisted_and_retrievable(env):
    rec = env.record("process", proc_details())
    payload = {
        "schema_version": "1.0",
        "claim_type": "command_succeeded",
        "subject": "build",
        "requested_assertion": "build succeeded",
        "parameters": {},
        "evidence": [env.ref(rec)],
    }
    a = env.engine.claim_evidence(payload)
    assert a["claim_id"].startswith("claim_")
    assert env.engine.get_claim(a["claim_id"]) == a
    assert env.engine.get_claim("claim_" + "0" * 24) is None
    listed = env.engine.list_evidence(limit=5)
    assert listed[0]["evidence_id"] == rec["evidence_id"]


def test_tampered_store_prevents_verification(env):
    rec = env.record("process", proc_details(exit_code=0))
    raw = env.store.evidence_path.read_text().replace('"exit_code":0', '"exit_code":1')
    env.store.evidence_path.write_text(raw)
    a = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert a["status"] == "UNVERIFIED"
    assert "integrity check failed" in a["reason"]


def test_schema_rejects_top_level_status(env):
    with pytest.raises(SchemaValidationError):
        env.engine.submit_claim(
            {
                "schema_version": "1.0",
                "claim_type": "tests_passed",
                "subject": "s",
                "requested_assertion": "a",
                "parameters": {},
                "evidence": [],
                "status": "VERIFIED",
            }
        )


def test_evaluate_for_hook_uses_session_evidence_only(env):
    rec = env.record("test_run", run_details(), session_id="s1")
    ok = env.engine.evaluate_for_hook("tests_passed", "s1")
    assert ok["claim_type"] == "tests_passed"
    other = env.engine.evaluate_for_hook("tests_passed", "s2")
    assert other["status"] == "UNVERIFIED"
    assert rec["evidence_id"]
