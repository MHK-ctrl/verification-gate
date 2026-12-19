"""Versioned JSON Schemas and bounded validation helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .models import (
    CLAIM_TYPES,
    ENGINE_VERSION,
    EVIDENCE_TYPES,
    SCHEMA_VERSION,
    Provenance,
    Status,
    parse_timestamp,
)

MAX_PAYLOAD_BYTES = 256 * 1024
_SHA256 = {"type": "string", "pattern": "^[0-9a-fA-F]{64}(?![\\s\\S])"}
_COMMIT = {"type": "string", "pattern": "^[0-9a-fA-F]{7,64}(?![\\s\\S])"}
# Refs deny path traversal, empty path segments and leading '-' so a ref can never be
# mistaken for an option by git.
_REF_NAME = {
    "type": "string",
    "minLength": 1,
    "maxLength": 200,
    "pattern": "^(?!.*\\.\\.)(?!.*//)(?!.*/\\.)[A-Za-z0-9][A-Za-z0-9._/-]*(?![\\s\\S])",
}
_REPO = {
    "type": "string",
    "minLength": 1,
    "maxLength": 512,
    "pattern": "^[A-Za-z0-9._/-]+(?![\\s\\S])",
}
_URL = {
    "type": "string",
    "minLength": 8,
    "maxLength": 2048,
    "pattern": "^https?://[^\\s@]+(?![\\s\\S])",
}


def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": props,
    }
    if required:
        out["required"] = required
    return out


PARAMETER_SCHEMAS: dict[str, dict[str, Any]] = {
    "command_succeeded": _obj({"command": {"type": "string", "minLength": 1, "maxLength": 2000}}),
    "tests_passed": _obj(
        {
            "command": {"type": "string", "minLength": 1, "maxLength": 2000},
            "framework": {"type": "string", "minLength": 1, "maxLength": 40},
        }
    ),
    "file_exists": _obj({"path": {"type": "string", "minLength": 1, "maxLength": 1024}}),
    "file_hash_matches": _obj(
        {"path": {"type": "string", "minLength": 1, "maxLength": 1024}, "sha256": _SHA256},
        ["path", "sha256"],
    ),
    "git_commit_exists": _obj({"commit": _COMMIT, "repo": _REPO}, ["commit"]),
    "git_changes_committed": _obj({"commit": _COMMIT, "repo": _REPO}),
    "git_changes_pushed": _obj({"remote": _REF_NAME, "branch": _REF_NAME, "repo": _REPO}),
    "http_endpoint_ok": _obj({"url": _URL}, ["url"]),
    "deployment_healthy": _obj(
        {
            "deploy_command": {"type": "string", "minLength": 1, "maxLength": 2000},
            "url": _URL,
            "environment": {"type": "string", "minLength": 1, "maxLength": 60},
        }
    ),
    "release_published": _obj(
        {
            "registry": {"type": "string", "minLength": 1, "maxLength": 60},
            "release": {"type": "string", "minLength": 1, "maxLength": 120},
        }
    ),
}

CLAIM_SUBMISSION_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://raw.githubusercontent.com/MHK-ctrl/verification-gate/main/schemas/claim-submission.schema.json",
    "title": "verification-gate claim submission",
    "description": (
        "Agent-submitted completion claim plus references to recorded evidence. The submission "
        "cannot carry a verification status; status is computed by the engine."
    ),
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "claim_type", "subject", "requested_assertion", "parameters", "evidence"],
    "properties": {
        "schema_version": {"const": SCHEMA_VERSION},
        "claim_type": {"enum": list(CLAIM_TYPES)},
        "subject": {"type": "string", "minLength": 1, "maxLength": 300},
        "description": {"type": "string", "maxLength": 2000},
        "requested_assertion": {"type": "string", "minLength": 1, "maxLength": 500},
        "scope": _obj(
            {
                "root": {"type": "string", "minLength": 1, "maxLength": 512},
                "target": {"type": "string", "minLength": 1, "maxLength": 512},
                "session_id": {"type": "string", "minLength": 1, "maxLength": 200},
                "environment": {"type": "string", "minLength": 1, "maxLength": 60},
            }
        ),
        "parameters": {"type": "object"},
        "evidence": {
            "type": "array",
            "maxItems": 50,
            "items": {
                "oneOf": [
                    _obj(
                        {"evidence_ref": {"type": "string", "pattern": "^ev_[0-9a-f]{16,64}(?![\\s\\S])"}},
                        ["evidence_ref"],
                    ),
                    _obj(
                        {
                            "type": {"enum": list(EVIDENCE_TYPES)},
                            "details": {"type": "object"},
                            "observed_at": {"type": "string", "format": "date-time"},
                            "notes": {"type": "string", "maxLength": 1000},
                        },
                        ["type", "details"],
                    ),
                ]
            },
        },
        "max_evidence_age_seconds": {"type": "integer", "minimum": 1, "maximum": 604800},
    },
    "allOf": [
        {
            "if": {"properties": {"claim_type": {"const": ct}}, "required": ["claim_type"]},
            "then": {"properties": {"parameters": PARAMETER_SCHEMAS[ct]}},
        }
        for ct in CLAIM_TYPES
    ],
}

EVIDENCE_RECORD_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://raw.githubusercontent.com/MHK-ctrl/verification-gate/main/schemas/evidence-record.schema.json",
    "title": "verification-gate recorded evidence",
    "description": (
        "A tamper-evident evidence observation recorded by a gate-owned collector (hook, validator "
        "or probe). Stored in the local signed hash-chained evidence log."
    ),
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "evidence_id",
        "seq",
        "prev_hash",
        "recorded_at",
        "observed_at",
        "project_id",
        "type",
        "provenance",
        "origin",
        "details",
    ],
    "properties": {
        "schema_version": {"const": SCHEMA_VERSION},
        "evidence_id": {"type": "string", "pattern": "^ev_[0-9a-f]{16,64}(?![\\s\\S])"},
        "seq": {"type": "integer", "minimum": 1},
        "prev_hash": {"type": "string", "pattern": "^[0-9a-f]{64}(?![\\s\\S])"},
        "recorded_at": {"type": "string", "format": "date-time"},
        "observed_at": {"type": "string", "format": "date-time"},
        "expires_at": {"type": ["string", "null"], "format": "date-time"},
        "project_id": {"type": "string", "pattern": "^[0-9a-f]{16}(?![\\s\\S])"},
        "type": {"enum": list(EVIDENCE_TYPES)},
        "provenance": {"enum": [p.value for p in Provenance]},
        "origin": {"type": "string", "minLength": 1, "maxLength": 120},
        "session_id": {"type": ["string", "null"], "maxLength": 200},
        "tool_use_id": {"type": ["string", "null"], "maxLength": 200},
        "agent_id": {"type": ["string", "null"], "maxLength": 200},
        "notes": {"type": ["string", "null"], "maxLength": 1000},
        "details": {"type": "object", "maxProperties": 40},
    },
}

ASSESSMENT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://raw.githubusercontent.com/MHK-ctrl/verification-gate/main/schemas/claim-assessment.schema.json",
    "title": "verification-gate claim assessment",
    "description": "Engine-computed assessment of a completion claim. The only place a status is assigned.",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "engine_version",
        "claim_id",
        "claim_type",
        "subject",
        "requested_assertion",
        "status",
        "supported",
        "allowed_to_claim",
        "reason",
        "missing_evidence",
        "stale_evidence",
        "contradicted_by",
        "unresolved_evidence",
        "ignored_evidence",
        "requirements",
        "evidence_considered",
        "evaluated_at",
    ],
    "properties": {
        "schema_version": {"const": SCHEMA_VERSION},
        "engine_version": {"const": ENGINE_VERSION},
        "claim_id": {"type": "string", "pattern": "^claim_[0-9a-f]{16,32}(?![\\s\\S])"},
        "claim_type": {"enum": list(CLAIM_TYPES)},
        "subject": {"type": "string", "minLength": 1, "maxLength": 300},
        "requested_assertion": {"type": "string", "minLength": 1, "maxLength": 500},
        "status": {"enum": [s.value for s in Status]},
        "supported": {"type": "boolean"},
        "allowed_to_claim": {"type": "boolean"},
        "reason": {"type": "string", "minLength": 1, "maxLength": 4000},
        "missing_evidence": {"type": "array", "items": {"type": "string", "maxLength": 120}, "maxItems": 40},
        "stale_evidence": {"type": "array", "items": {"type": "string"}, "maxItems": 40},
        "contradicted_by": {"type": "array", "items": {"type": "string"}, "maxItems": 40},
        "unresolved_evidence": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
        "ignored_evidence": {
            "type": "array",
            "maxItems": 50,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "reason"],
                "properties": {
                    "kind": {"type": "string", "maxLength": 80},
                    "evidence_id": {"type": ["string", "null"], "maxLength": 80},
                    "reason": {"type": "string", "maxLength": 400},
                },
            },
        },
        "requirements": {
            "type": "object",
            "additionalProperties": {
                "enum": ["satisfied", "missing", "incomplete", "stale", "contradicted"]
            },
        },
        "evidence_considered": {
            "type": "array",
            "maxItems": 100,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["evidence_id", "type", "provenance", "observed_at", "source"],
                "properties": {
                    "evidence_id": {"type": "string"},
                    "type": {"enum": list(EVIDENCE_TYPES)},
                    "provenance": {"enum": [p.value for p in Provenance]},
                    "observed_at": {"type": "string"},
                    "source": {"enum": ["store", "validator"]},
                },
            },
        },
        "evaluated_at": {"type": "string", "format": "date-time"},
        "validated_until": {"type": ["string", "null"]},
    },
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "claim-submission": CLAIM_SUBMISSION_SCHEMA,
    "evidence-record": EVIDENCE_RECORD_SCHEMA,
    "claim-assessment": ASSESSMENT_SCHEMA,
}

_VALIDATORS: dict[str, Draft202012Validator] = {}


class PayloadTooLarge(ValueError):
    """Raised when a JSON payload exceeds the configured byte limit."""


class SchemaValidationError(ValueError):
    """Raised when a payload fails schema validation, with structured error list."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors[:5]))


def _datetime_check(instance: object) -> bool:
    if not isinstance(instance, str):
        return True  # type errors are reported by the schema itself
    try:
        parse_timestamp(instance)
        return True
    except ValueError:
        return False


def _format_checker() -> FormatChecker:
    """FormatChecker with an always-available RFC 3339 date-time check.

    The stock jsonschema ``date-time`` checker depends on optional packages; this
    project validates timestamps with its own strict parser so the result is the
    same everywhere.
    """
    checker = FormatChecker()
    checker.checks("date-time", ValueError)(_datetime_check)
    return checker


_CHECKER = _format_checker()


def _validator(name: str) -> Draft202012Validator:
    if name not in _VALIDATORS:
        _VALIDATORS[name] = Draft202012Validator(SCHEMAS[name], format_checker=_CHECKER)
    return _VALIDATORS[name]


def validate_instance(name: str, instance: Any) -> None:
    """Validate ``instance`` against a named schema, raising SchemaValidationError."""
    if name not in SCHEMAS:
        raise KeyError(f"unknown schema: {name}")
    errors: list[str] = []
    for err in sorted(_validator(name).iter_errors(instance), key=lambda e: list(e.absolute_path)):
        loc = "/".join(str(p) for p in err.absolute_path) or "<root>"
        errors.append(f"{loc}: {err.message}")
        if len(errors) >= 20:
            break
    if errors:
        raise SchemaValidationError(errors)


def parse_json_bounded(raw: str | bytes, *, max_bytes: int = MAX_PAYLOAD_BYTES) -> Any:
    """Parse JSON while enforcing a hard byte limit. Rejects NaN/Infinity constants."""
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    if len(data) > max_bytes:
        raise PayloadTooLarge(f"payload exceeds {max_bytes} bytes")
    try:
        text = data.decode("utf-8")

        def _reject_constant(value: str) -> Any:
            raise ValueError(f"invalid JSON constant: {value}")

        return json.loads(text, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise SchemaValidationError([f"invalid JSON: {exc}"]) from exc


def dumps_schema(name: str) -> str:
    return json.dumps(SCHEMAS[name], indent=2, sort_keys=False) + "\n"


def write_schemas(target_dir: Path) -> list[Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in SCHEMAS:
        path = target_dir / f"{name}.schema.json"
        path.write_text(dumps_schema(name), encoding="utf-8")
        written.append(path)
    return written
