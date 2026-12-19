"""Shared constants, enumerations and helpers for verification-gate."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

SCHEMA_VERSION = "1.0"
ENGINE_VERSION = "0.3.0"
PACKAGE_NAME = "verification-gate"


class Status(StrEnum):
    """Epistemic status computed by the verification engine (never by the caller)."""

    VERIFIED = "VERIFIED"
    PARTIAL = "PARTIAL"
    UNVERIFIED = "UNVERIFIED"
    CONTRADICTED = "CONTRADICTED"
    STALE = "STALE"


class Provenance(StrEnum):
    """Where an evidence item came from and how much trust the engine places in it."""

    OBSERVED_TOOL_RESULT = "observed_tool_result"
    INDEPENDENT_VALIDATOR = "independent_validator"
    AGENT_REPORTED = "agent_reported"
    CONVERSATION_SUMMARY = "conversation_summary"


TRUSTED_PROVENANCE = frozenset(
    {Provenance.OBSERVED_TOOL_RESULT.value, Provenance.INDEPENDENT_VALIDATOR.value}
)
UNTRUSTED_PROVENANCE = frozenset(
    {Provenance.AGENT_REPORTED.value, Provenance.CONVERSATION_SUMMARY.value}
)

EVIDENCE_TYPES = (
    "process",
    "test_run",
    "filesystem",
    "git",
    "http",
    "deployment",
    "publication",
    "agent_assertion",
    "context_summary",
)

UNTRUSTED_EVIDENCE_TYPES = ("agent_assertion", "context_summary")

CLAIM_TYPES = (
    "command_succeeded",
    "tests_passed",
    "file_exists",
    "file_hash_matches",
    "git_commit_exists",
    "git_changes_committed",
    "git_changes_pushed",
    "http_endpoint_ok",
    "deployment_healthy",
    "release_published",
)

# Default maximum evidence age (seconds) by claim type. A claim may override this
# within the schema bounds (1 second .. 7 days).
DEFAULT_MAX_EVIDENCE_AGE: dict[str, int] = {
    "command_succeeded": 3600,
    "tests_passed": 3600,
    "file_exists": 300,
    "file_hash_matches": 300,
    "git_commit_exists": 300,
    "git_changes_committed": 300,
    "git_changes_pushed": 600,
    "http_endpoint_ok": 300,
    "deployment_healthy": 600,
    "release_published": 3600,
}

# A small clock-skew allowance for timestamps that appear slightly in the future.
FUTURE_SKEW_SECONDS = 60


def utcnow() -> datetime:
    return datetime.now(UTC)


def isoformat_z(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_timestamp(value: str) -> datetime:
    """Parse an RFC 3339 timestamp, normalising to UTC. Raises ValueError otherwise."""
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("timestamp must be an RFC 3339 date-time")
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("timestamp must include a UTC offset or 'Z'")
    return dt.astimezone(UTC)


def canonical_json(obj: Any) -> str:
    import json

    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
