"""Adversarial tests for best-effort secret redaction and output handling."""

from __future__ import annotations

import json

import pytest
from conftest import Env, proc_details

from verification_gate import redact_secrets


@pytest.mark.parametrize(
    "raw,marker",
    [
        (
            'curl -H "Authorization: Bearer DUMMYBEARERTOKEN1234567890" https://example.test',
            "DUMMYBEARERTOKEN1234567890",
        ),
        (
            'curl -H "Authorization: Token DUMMYTOKENVALUE123456" https://example.test',
            "DUMMYTOKENVALUE123456",
        ),
        (
            'curl -H "Authorization: Basic DUMMYBASICVALUE12345" https://example.test',
            "DUMMYBASICVALUE12345",
        ),
        (
            'curl -H "authorization: bearer DUMMY_LOWER_TOKEN_123" https://example.test',
            "DUMMY_LOWER_TOKEN_123",
        ),
        (
            "curl -H 'X: value' -H 'Bearer DUMMYRAWBEARER1234567890' https://example.test",
            "DUMMYRAWBEARER1234567890",
        ),
    ],
)
def test_redacts_authorization_headers_and_bearer_tokens(raw: str, marker: str) -> None:
    redacted = redact_secrets(raw)
    assert marker not in redacted
    assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
    "template",
    [
        "tool --password MARKER",
        "tool --passwd MARKER",
        "tool --token MARKER",
        "tool --api-key MARKER",
        "tool --apikey MARKER",
        "tool --secret MARKER",
        "tool --password=MARKER",
        "tool --token=MARKER",
    ],
)
def test_redacts_secret_cli_flags(template: str) -> None:
    marker = "DUMMYCLISECRET123456"
    redacted = redact_secrets(template.replace("MARKER", marker))
    assert marker not in redacted
    assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
    "assignment",
    [
        "GITHUB_TOKEN=DUMMYGHTOKEN123",
        "AWS_SECRET_ACCESS_KEY=DUMMYAWSKEY123",
        "DB_PASSWORD=DUMMYDBPASS123",
        "MY_API_KEY=DUMMYAPI123",
        "api_key=DUMMYAPI456",
        "export NPM_TOKEN=DUMMYNPM123",
        "MY_ACCESS_KEY=DUMMYACCESS123",
    ],
)
def test_redacts_secret_environment_assignments(assignment: str) -> None:
    marker = assignment.split("=", 1)[1]
    redacted = redact_secrets("env " + assignment + " pytest -q")
    assert marker not in redacted
    assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
    "url,secret",
    [
        ("https://alice:DUMMYURLPASS123@example.test/api", "DUMMYURLPASS123"),
        ("postgres://user:DUMMYDBPASS123@db.internal/app", "DUMMYDBPASS123"),
    ],
)
def test_redacts_url_credentials(url: str, secret: str) -> None:
    redacted = redact_secrets("connect " + url)
    assert secret not in redacted
    assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
    "token",
    [
        "ghp_" + "DummyTokenABCDEFGHIJ" + "1234567890",
        "gho_" + "DummyOAuthABCDEFGHIJ" + "1234567890",
        "ghs_" + "DummyServerABCDEFGHI" + "1234567890",
        "sk-" + "dummy_key_value_1234567890",
        "AKIA" + "DUMMYEXAMPLEKEY1",
    ],
)
def test_redacts_common_token_shapes(token: str) -> None:
    redacted = redact_secrets(f"using {token} for auth")
    assert token not in redacted
    assert "[REDACTED]" in redacted


def test_redaction_preserves_plain_commands_and_is_idempotent() -> None:
    plain = "pytest -q tests/unit -k test_ok --maxfail=1"
    assert redact_secrets(plain) == plain
    once = redact_secrets("curl -H 'Authorization: Bearer DUMMYTOKEN12345678' https://example.test")
    assert redact_secrets(once) == once


def test_redacted_command_in_store_and_assessment_contains_no_marker(env: Env) -> None:
    marker = "DUMMYSTORE_SECRET_98765"
    raw = f"deploy --password {marker} --environment staging"
    redacted = redact_secrets(raw)
    assert marker not in redacted

    rec = env.record("process", proc_details(command=redacted, command_kind="deploy"))
    assert marker not in env.store.evidence_path.read_text(encoding="utf-8")

    assessment = env.claim(
        "command_succeeded",
        parameters={"command": redacted},
        evidence=[env.ref(rec)],
    )
    assert assessment["status"] == "VERIFIED"
    assert marker not in json.dumps(assessment)
    assert marker not in json.dumps(env.engine.list_evidence())


def test_list_evidence_only_exposes_allowlisted_summary_fields(env: Env) -> None:
    rec = env.record(
        "process",
        {
            "command": "echo ok",
            "exit_code": 0,
            "stdout": "RAW_STDOUT_MARKER",
            "stderr": "RAW_STDERR_MARKER",
            "body": "RESPONSE_BODY_MARKER",
            "headers": {"set-cookie": "SESSION_COOKIE_MARKER"},
        },
    )
    listed = env.engine.list_evidence(limit=10)
    assert listed and listed[0]["evidence_id"] == rec["evidence_id"]
    rendered = json.dumps(listed)
    for marker in (
        "RAW_STDOUT_MARKER",
        "RAW_STDERR_MARKER",
        "RESPONSE_BODY_MARKER",
        "SESSION_COOKIE_MARKER",
    ):
        assert marker not in rendered
    assert listed[0]["summary"]["command"] == "echo ok"
    assert listed[0]["summary"]["exit_code"] == 0
