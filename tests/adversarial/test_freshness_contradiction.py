"""Adversarial tests: freshness, replay/staleness, contradictions and claim rules."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import NOW, Env, http_details, proc_details, run_details


# ------------------------------------------------------- contradiction and precedence
def test_same_timestamp_conflicting_process_evidence_is_contradicted(env: Env) -> None:
    ok = env.record("process", proc_details(exit_code=0), age=10)
    bad = env.record("process", proc_details(exit_code=1), age=10)
    assessment = env.claim("command_succeeded", evidence=[env.ref(ok), env.ref(bad)])
    assert assessment["status"] == "CONTRADICTED"
    assert bad["evidence_id"] in assessment["contradicted_by"]


def test_latest_negative_supersedes_older_positive(env: Env) -> None:
    old = env.record("process", proc_details(exit_code=0), age=60)
    new = env.record("process", proc_details(exit_code=1), age=5)
    assessment = env.claim("command_succeeded", evidence=[env.ref(old), env.ref(new)])
    assert assessment["status"] == "CONTRADICTED"
    assert new["evidence_id"] in assessment["contradicted_by"]


def test_latest_positive_supersedes_older_negative(env: Env) -> None:
    old = env.record("process", proc_details(exit_code=1), age=60)
    new = env.record("process", proc_details(exit_code=0), age=5)
    assessment = env.claim("command_succeeded", evidence=[env.ref(old), env.ref(new)])
    assert assessment["status"] == "VERIFIED"
    assert new["evidence_id"] in assessment["reason"]


# --------------------------------------------------------------- staleness and expiry
def test_expired_evidence_is_stale_not_verified(env: Env) -> None:
    rec = env.store.append(
        type="process",
        details=proc_details(),
        origin="test",
        observed_at=NOW - timedelta(seconds=5),
        expires_at=NOW - timedelta(seconds=1),
    )
    assessment = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert assessment["status"] == "STALE"
    assert rec["evidence_id"] in assessment["stale_evidence"]
    assert assessment["supported"] is False


def test_old_observed_evidence_beyond_max_age_is_stale(env: Env) -> None:
    rec = env.record("process", proc_details(), age=4000)
    assessment = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert assessment["status"] == "STALE"
    assert rec["evidence_id"] in assessment["stale_evidence"]

    fresh_but_custom_limit = env.record("process", proc_details(), age=120)
    custom = env.claim(
        "command_succeeded",
        evidence=[env.ref(fresh_but_custom_limit)],
        max_evidence_age_seconds=60,
    )
    assert custom["status"] == "STALE"


def test_session_scope_mismatch_is_ignored(env: Env) -> None:
    rec = env.record("process", proc_details(), session_id="session-a")
    wrong = env.claim("command_succeeded", evidence=[env.ref(rec)], scope={"session_id": "session-b"})
    assert wrong["status"] == "UNVERIFIED"
    assert any(item["kind"] == "scope_mismatch" for item in wrong["ignored_evidence"])

    no_session = env.record("process", proc_details(command="other"), session_id=None)
    missing = env.claim(
        "command_succeeded",
        parameters={"command": "other"},
        evidence=[env.ref(no_session)],
        scope={"session_id": "session-b"},
    )
    assert missing["status"] == "UNVERIFIED"

    unscope = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert unscope["status"] == "VERIFIED"


def test_future_dated_evidence_is_ignored(env: Env) -> None:
    rec = env.store.append(
        type="process",
        details=proc_details(),
        origin="test",
        observed_at=NOW + timedelta(hours=2),
    )
    assessment = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert assessment["status"] == "UNVERIFIED"
    assert any(
        item["kind"] == "future_dated" and item["evidence_id"] == rec["evidence_id"]
        for item in assessment["ignored_evidence"]
    )


# ---------------------------------------------------------------- mismatching evidence
def test_wrong_command_and_wrong_type_cannot_support_claim(env: Env) -> None:
    proc = env.record("process", proc_details(command="pytest -q"))
    wrong_cmd = env.claim(
        "command_succeeded",
        parameters={"command": "make build"},
        evidence=[env.ref(proc)],
    )
    assert wrong_cmd["status"] == "UNVERIFIED"
    assert wrong_cmd["missing_evidence"] == ["process_completed", "exit_code_zero"]

    odd = env.record("filesystem", {"path": "pytest -q", "exists": True, "entry_type": "file"})
    wrong_type = env.claim("command_succeeded", evidence=[env.ref(odd)])
    assert wrong_type["status"] == "UNVERIFIED"


@pytest.mark.parametrize(
    "overrides",
    [
        {"report_complete": False},
        {"report_complete": None},
        {"collected": None, "passed": None, "failed": None, "skipped": None, "incomplete": None},
        {"passed": 4, "collected": 5, "failed": 0, "skipped": 0, "incomplete": 0},
    ],
)
def test_tests_passed_incomplete_counts_are_partial(env: Env, overrides: dict[str, object]) -> None:
    rec = env.record("test_run", run_details(**overrides))
    assessment = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert assessment["status"] == "PARTIAL"
    assert assessment["supported"] is False
    assert assessment["requirements"]["all_tests_passed_with_complete_counts"] in (
        "missing",
        "incomplete",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"exit_code": 2},
        {"failed": 1, "passed": 4, "collected": 5},
        {"failed": 5, "passed": 0, "collected": 5},
        {"collected": 0, "passed": 0},
        {"completion": "timed_out", "exit_code": None},
        {"completion": "killed", "exit_code": None},
        {"completion": "interrupted", "exit_code": None},
        {"incomplete": 1, "passed": 4, "collected": 5},
    ],
)
def test_tests_passed_failures_and_abnormal_completions_are_contradicted(
    env: Env, overrides: dict[str, object]
) -> None:
    rec = env.record("test_run", run_details(**overrides))
    assessment = env.claim("tests_passed", evidence=[env.ref(rec)])
    assert assessment["status"] == "CONTRADICTED"
    assert assessment["supported"] is False
    assert rec["evidence_id"] in assessment["contradicted_by"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"exit_code": 1},
        {"exit_code": 127},
        {"completion": "timed_out", "exit_code": None},
        {"completion": "killed", "exit_code": None},
        {"completion": "interrupted", "exit_code": None},
        {"completion": "failed", "exit_code": None},
        {"completion": "error", "exit_code": None},
    ],
)
def test_command_nonzero_or_abnormal_completion_is_contradicted(
    env: Env, overrides: dict[str, object]
) -> None:
    rec = env.record("process", proc_details(**overrides))
    assessment = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert assessment["status"] == "CONTRADICTED"
    assert rec["evidence_id"] in assessment["contradicted_by"]


def test_command_completed_without_exit_code_and_background_are_partial(env: Env) -> None:
    completed_no_exit = env.record("process", proc_details(completion="completed", exit_code=None))
    a = env.claim(
        "command_succeeded",
        parameters={"command": "pytest -q"},
        evidence=[env.ref(completed_no_exit)],
    )
    assert a["status"] == "PARTIAL"
    assert a["requirements"] == {"process_completed": "satisfied", "exit_code_zero": "incomplete"}

    background = env.record(
        "process",
        proc_details(command="sleep 30", completion="started", exit_code=None, background=True),
    )
    b = env.claim(
        "command_succeeded",
        parameters={"command": "sleep 30"},
        evidence=[env.ref(background)],
    )
    assert b["status"] == "PARTIAL"
    assert b["supported"] is False


# -------------------------------------------------------------- http/deployment/release
def test_http_failures_and_incomplete_responses(env: Env) -> None:
    url = "https://app.example.test/health"
    ok = env.record("http", http_details(url=url))
    assert (
        env.claim("http_endpoint_ok", parameters={"url": url}, evidence=[env.ref(ok)])["status"]
        == "VERIFIED"
    )

    failed = env.record("http", http_details(url=url, status_code=503))
    assert (
        env.claim("http_endpoint_ok", parameters={"url": url}, evidence=[env.ref(failed)])["status"]
        == "CONTRADICTED"
    )

    timeout = env.record(
        "http",
        http_details(
            url=url,
            status_code=None,
            request_completed=False,
            response_complete=False,
            completion="timed_out",
            error="timeout",
        ),
    )
    assert (
        env.claim("http_endpoint_ok", parameters={"url": url}, evidence=[env.ref(timeout)])["status"]
        == "CONTRADICTED"
    )

    partial = env.record(
        "http", http_details(url=url, status_code=200, response_complete=False)
    )
    assessment = env.claim("http_endpoint_ok", parameters={"url": url}, evidence=[env.ref(partial)])
    assert assessment["status"] == "PARTIAL"
    assert assessment["supported"] is False

    wrong = env.claim(
        "http_endpoint_ok",
        parameters={"url": "https://other.example.test/health"},
        evidence=[env.ref(ok)],
    )
    assert wrong["status"] == "UNVERIFIED"


def test_deployment_requires_both_deployment_and_independent_health_check(env: Env) -> None:
    url = "https://app.example.test/health"
    deploy = env.record(
        "deployment",
        {"environment": "production", "status": "succeeded", "completion": "completed", "exit_code": 0},
    )
    only_deploy = env.claim("deployment_healthy", parameters={"url": url}, evidence=[env.ref(deploy)])
    assert only_deploy["status"] == "PARTIAL"
    assert only_deploy["missing_evidence"] == ["health_check_passed"]

    failed_health = env.record("http", http_details(url=url, status_code=503))
    contradicted = env.claim(
        "deployment_healthy",
        parameters={"url": url},
        evidence=[env.ref(deploy), env.ref(failed_health)],
    )
    assert contradicted["status"] == "CONTRADICTED"

    good_health = env.record("http", http_details(url=url, status_code=200))
    verified = env.claim(
        "deployment_healthy",
        parameters={"url": url},
        evidence=[env.ref(deploy), env.ref(good_health)],
    )
    assert verified["status"] == "VERIFIED"


def test_release_publication_status(env: Env) -> None:
    draft = env.record(
        "publication", {"registry": "pypi", "release": "1.2.3", "status": "draft"}
    )
    a = env.claim(
        "release_published",
        parameters={"registry": "pypi", "release": "1.2.3"},
        evidence=[env.ref(draft)],
    )
    assert a["status"] == "CONTRADICTED"

    published = env.record(
        "publication", {"registry": "pypi", "release": "1.2.3", "status": "published"}
    )
    b = env.claim(
        "release_published",
        parameters={"registry": "pypi", "release": "1.2.3"},
        evidence=[env.ref(published)],
    )
    assert b["status"] == "VERIFIED"


def test_hook_evaluation_does_not_trust_tampered_store(env: Env) -> None:
    env.record("test_run", run_details(), session_id="s1")
    path = env.store.evidence_path
    raw = path.read_text(encoding="utf-8")
    tampered = raw.replace('"exit_code":0', '"exit_code":1')
    assert tampered != raw
    path.write_text(tampered, encoding="utf-8")

    assessment = env.engine.evaluate_for_hook("tests_passed", "s1")
    assert assessment["status"] != "VERIFIED"
    assert "integrity check failed" in assessment["reason"]
