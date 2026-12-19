"""Adversarial schema and parser tests: bounds, types, injection strings, timestamps."""

from __future__ import annotations

import pytest
from conftest import Env, init_repo

from verification_gate.engine import ClaimInputError
from verification_gate.schema import (
    MAX_PAYLOAD_BYTES,
    PayloadTooLarge,
    SchemaValidationError,
    parse_json_bounded,
    validate_instance,
)
from verification_gate.validators import ValidatorError, validate_commit_exists, validate_push_state


def submission(claim_type: str = "tests_passed", **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "schema_version": "1.0",
        "claim_type": claim_type,
        "subject": "tests",
        "requested_assertion": "all tests pass",
        "parameters": {"command": "pytest -q"},
        "evidence": [],
    }
    if claim_type in ("file_exists", "file_hash_matches"):
        base["parameters"] = {"path": "a.txt"}
    if claim_type == "file_hash_matches":
        base["parameters"] = {"path": "a.txt", "sha256": "0" * 64}
    if claim_type in ("git_commit_exists", "git_changes_committed"):
        base["parameters"] = {"commit": "deadbeef"}
    if claim_type == "git_changes_pushed":
        base["parameters"] = {"remote": "origin", "branch": "main"}
    if claim_type == "http_endpoint_ok":
        base["parameters"] = {"url": "https://app.example.test/health"}
    if claim_type == "deployment_healthy":
        base["parameters"] = {"url": "https://app.example.test/health"}
    base.update(overrides)
    return base


# ---------------------------------------------------------------- bounded JSON parser
def test_parse_json_bounded_enforces_byte_limit_including_utf8() -> None:
    data = b'{"a": 1}'
    assert parse_json_bounded(data, max_bytes=len(data)) == {"a": 1}
    with pytest.raises(PayloadTooLarge):
        parse_json_bounded(data, max_bytes=len(data) - 1)

    multibyte = '{"a":"é"}'
    assert len(multibyte.encode("utf-8")) > len(multibyte)
    with pytest.raises(PayloadTooLarge):
        parse_json_bounded(multibyte, max_bytes=len(multibyte))

    huge = b'{"x": "' + b"a" * MAX_PAYLOAD_BYTES + b'"}'
    with pytest.raises(PayloadTooLarge):
        parse_json_bounded(huge)
    # Size check must happen before UTF-8 decoding.
    with pytest.raises(PayloadTooLarge):
        parse_json_bounded(b"\xff" * (MAX_PAYLOAD_BYTES + 1))


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "",
        "{}{}",
        '{"a": NaN}',
        '{"a": Infinity}',
        '{"a": -Infinity}',
        b"\xff\xfe",
        b'{"a":"\xff"}',
    ],
)
def test_parse_json_bounded_rejects_malformed_and_non_finite(raw: str | bytes) -> None:
    with pytest.raises(SchemaValidationError):
        parse_json_bounded(raw)


def test_parse_json_bounded_accepts_plain_json() -> None:
    assert parse_json_bounded('{"a": [1, true, null]}') == {"a": [1, True, None]}


# ---------------------------------------------------------------- structure and types
@pytest.mark.parametrize(
    "field,value",
    [
        ("subject", 123),
        ("subject", ""),
        ("requested_assertion", ""),
        ("requested_assertion", ["VERIFIED"]),
        ("parameters", []),
        ("parameters", "command=ls"),
        ("evidence", "none"),
        ("description", 5),
        ("schema_version", "2.0"),
        ("schema_version", 1.0),
        ("claim_type", "everything_works"),
        ("max_evidence_age_seconds", 0),
        ("max_evidence_age_seconds", 604801),
        ("max_evidence_age_seconds", True),
        ("max_evidence_age_seconds", "60"),
        ("scope", []),
    ],
)
def test_wrong_types_versions_and_bounds_rejected(field: str, value: object) -> None:
    payload = submission()
    payload[field] = value
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


def test_unknown_evidence_type_and_extra_inline_fields_rejected() -> None:
    with pytest.raises(SchemaValidationError):
        validate_instance(
            "claim-submission",
            submission(evidence=[{"type": "vibes", "details": {}, "provenance": "agent_reported"}]),
        )
    with pytest.raises(SchemaValidationError):
        validate_instance(
            "claim-submission",
            submission(evidence=[{"evidence_ref": "ev_" + "a" * 24, "type": "process"}]),
        )
    with pytest.raises(SchemaValidationError):
        validate_instance(
            "claim-submission",
            submission(evidence=[{"type": "process", "details": {}, "notes": "x" * 1001}]),
        )
    # Exactly 1000 characters is allowed.
    validate_instance(
        "claim-submission",
        submission(evidence=[{"type": "process", "details": {}, "notes": "x" * 1000}]),
    )


def test_evidence_count_boundaries() -> None:
    ref = {"evidence_ref": "ev_" + "a" * 24}
    validate_instance("claim-submission", submission(evidence=[ref] * 50))
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", submission(evidence=[ref] * 51))


@pytest.mark.parametrize(
    "value",
    [
        "not-an-id",
        "ev_short",
        "ev_" + "A" * 24,
        "ev_" + "a" * 65,
        "EV_" + "a" * 24,
        "ev_" + "g" * 24,
        "../ev_" + "a" * 24,
    ],
)
def test_bad_evidence_reference_identifiers_rejected(value: str) -> None:
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", submission(evidence=[{"evidence_ref": value}]))


@pytest.mark.parametrize(
    "commit",
    [
        "123456",
        "g" * 40,
        "1" * 65,
        "--upload-pack=evil",
        "HEAD;rm -rf /",
        "deadbeef main",
        "deadbeef\n",
    ],
)
def test_bad_commit_identifiers_rejected(commit: str) -> None:
    payload = submission("git_commit_exists", parameters={"commit": commit})
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


@pytest.mark.parametrize("sha", ["a" * 63, "a" * 65, "z" * 64, "../" + "a" * 61, "A" * 64 + " "])
def test_bad_sha256_values_rejected(sha: str) -> None:
    payload = submission("file_hash_matches", parameters={"path": "a.txt", "sha256": sha})
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


@pytest.mark.parametrize(
    "remote",
    ["--upload-pack=evil", "-o", "origin main", "a=b", "main;rm -rf /", "/main", "a" * 201, ""],
)
def test_bad_remote_and_branch_references_rejected(remote: str) -> None:
    for parameters in ({"remote": remote}, {"branch": remote}):
        with pytest.raises(SchemaValidationError):
            validate_instance("claim-submission", submission("git_changes_pushed", parameters=parameters))


@pytest.mark.parametrize(
    "repo", ["repo dir", "repo;rm -rf /", "repo=evil", "repo$HOME", "repo`id`", "r" * 513, ""]
)
def test_bad_repo_paths_rejected_by_schema(repo: str) -> None:
    payload = submission("git_commit_exists", parameters={"commit": "deadbeef", "repo": repo})
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


def test_oversized_claim_strings_rejected() -> None:
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", submission(subject="s" * 301))
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", submission(requested_assertion="a" * 501))
    with pytest.raises(SchemaValidationError):
        validate_instance(
            "claim-submission",
            submission("command_succeeded", parameters={"command": "c" * 2001}),
        )
    with pytest.raises(SchemaValidationError):
        validate_instance(
            "claim-submission",
            submission("file_exists", parameters={"path": "p" * 1025}),
        )


def test_unknown_extra_parameter_fields_and_missing_required_rejected() -> None:
    cases = [
        ("command_succeeded", {"command": "ls", "shell": True}),
        ("command_succeeded", {"command": "ls", "env": {"TOKEN": "x"}}),
        ("tests_passed", {"command": "pytest -q", "timeout": 10}),
        ("file_hash_matches", {"path": "a.txt"}),
        ("file_hash_matches", {"path": "a.txt", "sha256": "a" * 64, "extra": 1}),
        ("http_endpoint_ok", {"url": "file:///etc/passwd"}),
        ("http_endpoint_ok", {"url": "ftp://example.test/file"}),
        ("http_endpoint_ok", {"url": "https://example.test/a b"}),
        ("git_commit_exists", {"commit": "deadbeef", "upload_pack": "evil"}),
    ]
    for claim_type, parameters in cases:
        with pytest.raises(SchemaValidationError):
            validate_instance("claim-submission", submission(claim_type, parameters=parameters))


def test_inline_observed_at_requires_rfc3339_with_timezone() -> None:
    for bad in ("not-a-timestamp", "2026-12-18T00:00:00", "2026-12-18 00:00:00Z", "2026-12-18"):
        payload = submission(evidence=[{"type": "process", "details": {}, "observed_at": bad}])
        with pytest.raises(SchemaValidationError):
            validate_instance("claim-submission", payload)
    ok = submission(
        evidence=[{"type": "process", "details": {}, "observed_at": "2026-12-18T00:00:00Z"}]
    )
    validate_instance("claim-submission", ok)


# ---------------------------------------------------------------- store input validation
def test_store_rejects_naive_or_malformed_timestamps_without_creating_log(tmp_path) -> None:
    from verification_gate import EvidenceStore

    root = tmp_path / "project"
    root.mkdir()
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=root)
    for bad in ("2026-12-18T00:00:00", "2026-12-18", "not-a-timestamp", "2026-12-18 00:00:00+00:00"):
        with pytest.raises(ValueError):
            store.append(type="process", details={}, origin="test", observed_at=bad)
        with pytest.raises(ValueError):
            store.append(
                type="process",
                details={},
                origin="test",
                expires_at=bad,
            )
    assert store.integrity_errors() == []
    assert not store.evidence_path.exists()


def test_store_rejects_invalid_type_provenance_notes_and_details_shape(tmp_path) -> None:
    from verification_gate import EvidenceStore

    root = tmp_path / "project"
    root.mkdir()
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=root)
    with pytest.raises(ValueError):
        store.append(type="vibes", details={}, origin="test")
    with pytest.raises(ValueError):
        store.append(type="process", details={}, origin="test", provenance="totally_trusted")
    with pytest.raises(ValueError):
        store.append(type="process", details={}, origin="test", notes="n" * 1001)
    with pytest.raises(ValueError):
        store.append(type="process", details={f"k{i}": i for i in range(41)}, origin="test")
    with pytest.raises(ValueError):
        store.append(type="process", details=[], origin="test")  # type: ignore[arg-type]


# ---------------------------------------------------------------- validators reject injection
def test_engine_rejects_traversal_repo_paths(tmp_path, env: Env) -> None:
    init_repo(env.root)
    outside = tmp_path / "outside-repo"
    init_repo(outside)
    for repo in ("../outside-repo", str(outside), "sub/../../outside-repo"):
        with pytest.raises((ClaimInputError, SchemaValidationError)):
            env.claim(
                "git_commit_exists",
                parameters={"commit": "deadbeef", "repo": repo},
            )


def test_injection_arguments_rejected_before_any_git_execution(tmp_path, monkeypatch) -> None:
    from verification_gate.validators import git as git_validator

    root = tmp_path / "project"
    root.mkdir()
    commit = init_repo(root)

    def forbidden(*args, **kwargs):
        raise AssertionError(f"git must not be executed for invalid input: {args!r}")

    monkeypatch.setattr(git_validator, "_git", forbidden)
    for bad_commit in ("--upload-pack=evil", "HEAD; rm -rf /", "main", "g" * 40):
        with pytest.raises(ValidatorError):
            validate_commit_exists(root, commit=bad_commit)
    for bad_remote in ("--upload-pack=evil", "-o", "origin main", "a..b", "a//b", "main.lock", "/main"):
        with pytest.raises(ValidatorError):
            validate_push_state(root, remote=bad_remote)
        with pytest.raises(ValidatorError):
            validate_push_state(root, branch=bad_remote)
    # Sanity: the commit exists and the patched _git was never needed.
    assert len(commit) == 40


def test_validator_accepts_valid_ref_names_without_shell(tmp_path) -> None:
    root = tmp_path / "project"
    commit = init_repo(root)
    # Valid names that pass both schema and validator heuristics.
    for remote in ("origin", "upstream-1", "team/remote"):
        result = validate_push_state(root, remote=remote, branch="main")
        assert result["details"]["operation"] == "push_state"
    commit_result = validate_commit_exists(root, commit=commit[:7])
    assert commit_result["details"]["exists"] is True
