"""Schema validation tests: structure, bounds, versioning and malformed payloads."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from verification_gate.schema import (
    CLAIM_SUBMISSION_SCHEMA,
    MAX_PAYLOAD_BYTES,
    SCHEMAS,
    PayloadTooLarge,
    SchemaValidationError,
    dumps_schema,
    parse_json_bounded,
    validate_instance,
)


def valid_submission(**overrides):
    base = {
        "schema_version": "1.0",
        "claim_type": "tests_passed",
        "subject": "unit test suite",
        "description": "Run tests after a change",
        "requested_assertion": "All unit tests pass",
        "scope": {"target": "tests"},
        "parameters": {"command": "pytest -q"},
        "evidence": [{"evidence_ref": "ev_" + "a" * 24}],
    }
    base.update(overrides)
    return base


def test_valid_submission_passes():
    validate_instance("claim-submission", valid_submission())


@pytest.mark.parametrize("missing", ["schema_version", "claim_type", "subject", "requested_assertion", "parameters", "evidence"])
def test_missing_required_fields(missing):
    payload = valid_submission()
    del payload[missing]
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


def test_forged_top_level_status_is_rejected():
    with pytest.raises(SchemaValidationError) as exc:
        validate_instance("claim-submission", valid_submission(status="VERIFIED"))
    assert "status" in str(exc.value)


def test_unsupported_schema_version_rejected():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(schema_version="2.0"))
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(schema_version=1.0))


def test_caller_supplied_claim_id_rejected():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(claim_id="claim_" + "a" * 24))


def test_unknown_claim_type_rejected():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(claim_type="everything_works"))


def test_unknown_evidence_type_rejected():
    payload = valid_submission(evidence=[{"type": "vibes", "details": {}}])
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


def test_inline_evidence_cannot_declare_provenance_or_status():
    for extra in ({"provenance": "independent_validator"}, {"status": "VERIFIED"}):
        payload = valid_submission(evidence=[{"type": "process", "details": {}, **extra}])
        with pytest.raises(SchemaValidationError):
            validate_instance("claim-submission", payload)


def test_evidence_ref_identifier_format():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(evidence=[{"evidence_ref": "not-an-id"}]))
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(evidence=[{"evidence_ref": "ev_short"}]))


def test_wrong_types_rejected():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(evidence="none"))
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(parameters=[]))
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(subject=123))


def test_claim_parameter_contracts_enforced():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", valid_submission(claim_type="file_hash_matches", parameters={"path": "a"}))
    bad = valid_submission(claim_type="file_hash_matches", parameters={"path": "a", "sha256": "zz"})
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", bad)
    extra = valid_submission(parameters={"command": "pytest", "shell": "rm -rf /"})
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", extra)
    bad_url = valid_submission(claim_type="http_endpoint_ok", parameters={"url": "file:///etc/passwd"})
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", bad_url)


def test_commit_and_ref_injection_strings_rejected():
    for commit in ("--upload-pack=evil", "HEAD;rm -rf /", "12345", "g" * 40):
        payload = valid_submission(claim_type="git_commit_exists", parameters={"commit": commit})
        with pytest.raises(SchemaValidationError):
            validate_instance("claim-submission", payload)
    for remote in ("--upload-pack=evil", "origin main", "-o", "a..b"):
        payload = valid_submission(claim_type="git_changes_pushed", parameters={"remote": remote})
        with pytest.raises(SchemaValidationError):
            validate_instance("claim-submission", payload)


def test_too_many_evidence_items_rejected():
    payload = valid_submission(evidence=[{"evidence_ref": "ev_" + "b" * 24}] * 51)
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


def test_malformed_timestamp_in_inline_evidence_rejected():
    payload = valid_submission(
        evidence=[{"type": "process", "details": {}, "observed_at": "not-a-timestamp"}]
    )
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-submission", payload)


def test_oversized_payload_rejected_before_parsing():
    huge = b'{"x": "' + b"a" * (MAX_PAYLOAD_BYTES + 1) + b'"}'
    with pytest.raises(PayloadTooLarge):
        parse_json_bounded(huge)


def test_parse_json_bounded_rejects_malformed_and_constants():
    for raw in ("{", "", "{\"a\": NaN}", "{\"a\": Infinity}", b"\xff\xfe"):
        with pytest.raises(SchemaValidationError):
            parse_json_bounded(raw)
    assert parse_json_bounded('{"a": 1}') == {"a": 1}


def test_schemas_are_meta_valid_and_serializable():
    for name, schema in SCHEMAS.items():
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"].endswith(f"schemas/{name}.schema.json")
        parsed = json.loads(dumps_schema(name))
        assert parsed["title"]
    assert "claim_type" in CLAIM_SUBMISSION_SCHEMA["properties"]


def test_checked_in_schema_files_match_generated():
    schemas_dir = Path(__file__).resolve().parents[2] / "schemas"
    for name in SCHEMAS:
        on_disk = (schemas_dir / f"{name}.schema.json").read_text(encoding="utf-8")
        assert on_disk == dumps_schema(name), f"schemas/{name}.schema.json is out of date"


def test_assessment_schema_rejects_unknown_status():
    with pytest.raises(SchemaValidationError):
        validate_instance("claim-assessment", {"schema_version": "1.0", "status": "TOTALLY_VERIFIED"})
