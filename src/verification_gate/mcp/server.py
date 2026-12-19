"""MCP stdio server exposing verification-gate's evidence contract as tools.

The server exposes the evidence-contract tools (``claim_evidence``, ``get_claim``,
``list_evidence``) plus a practical verification workflow:

* ``verify_filesystem``, ``verify_git``, ``verify_git_remote`` — read-only
  observations from the existing validators.
* ``probe_http`` — one HTTP GET recorded as evidence, restricted to http(s)
  URLs without credentials, with a timeout, a response cap and a network policy
  that denies private/loopback/link-local/reserved targets unless
  ``VERIFICATION_GATE_ALLOW_PRIVATE=1`` is set.
* ``begin_task``, ``get_task``, ``register_requirements`` — task requirements
  via :mod:`verification_gate.tasks` (requirements are claim specifications,
  not evidence).
* ``get_session_status``, ``get_verification_report`` — summaries computed from
  stored engine assessments.

It provides no shell execution, no arbitrary file write (only the task store's
own JSON files under the state directory) and no unrestricted network access.
File and repository access is contained to the project root. stdout is reserved
for the MCP protocol; all diagnostics go to stderr.
"""

from __future__ import annotations

import inspect
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import urllib.parse
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ..engine import ClaimInputError, VerificationEngine
from ..evidence import EvidenceStore
from ..models import (
    CLAIM_TYPES,
    ENGINE_VERSION,
    PACKAGE_NAME,
    Status,
    isoformat_z,
)
from ..policy import (
    DEFAULT_POLICY_FILENAME,
    ClaimRequirement,
    Policy,
    PolicyError,
    default_policy,
    load_policy,
    policy_fingerprint,
    validate_claim_parameters,
)
from ..probe import ProbeInputError
from ..probe import probe_http as perform_http_probe
from ..schema import MAX_PAYLOAD_BYTES, PayloadTooLarge, SchemaValidationError
from ..tasks import TaskError, TaskExistsError, TaskStore
from ..validators import ValidatorError, validate_filesystem, validate_repository_state
from ..validators import git as git_validators

logger = logging.getLogger("verification_gate.mcp")

_CLAIM_ID_RE = re.compile(r"^claim_[0-9a-f]{16,32}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_HTTP_SCHEMES = ("http", "https")
_PRIVATE_ALLOW_ENV = "VERIFICATION_GATE_ALLOW_PRIVATE"
_MAX_REPORT_ASSESSMENTS = 1000
_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_REMOTE_URL_SCHEMES = ("file", "https", "ssh")
_MAX_REQUIREMENTS = 100
_REQUIREMENT_FIELDS = frozenset({"claim_type", "parameters"})
# Fields that belong to evidence or computed assessments, never to a requirement.
_REQUIREMENT_FORBIDDEN_FIELDS = frozenset(
    {
        "evidence",
        "evidence_ref",
        "evidence_id",
        "status",
        "supported",
        "allowed_to_claim",
        "verdict",
        "reason",
    }
)

# Effective policy when the project has no ``verification-gate.toml``. The task
# store records a policy fingerprint, so the source is reported to the caller.
_DEFAULT_POLICY = default_policy()

INSTRUCTIONS = (
    "verification-gate is an evidence contract for completion claims. The engine, not the "
    "agent, assigns a claim's status (VERIFIED, PARTIAL, UNVERIFIED, CONTRADICTED or STALE) "
    "from trusted evidence recorded by gate-owned collectors (hooks, validators, the HTTP "
    "probe). Only VERIFIED means the claim is supported and allowed to be stated as complete.\n\n"
    "Workflow:\n"
    "1. Optionally call begin_task with a task_id and requirements (claim_type + params) "
    "to record what must be verified; requirements are claim specifications, not evidence. "
    "register_requirements adds more and get_task reads the stored task.\n"
    "2. Obtain fresh evidence before claiming. verify_filesystem and verify_git return live "
    "read-only observations from the same validators the engine runs; probe_http performs one "
    "HTTP GET and records it as evidence. probe_http accepts only http/https URLs, refuses "
    "URL credentials, caps the response and denies private, loopback, link-local and reserved "
    "targets unless VERIFICATION_GATE_ALLOW_PRIVATE=1 is set. Recorded evidence ids (ev_...) "
    "also come from gate hooks and the CLI (`verification-gate probe http URL`, "
    "`verification-gate evidence`). The server never runs shell commands and never writes "
    "arbitrary files.\n"
    "3. Call claim_evidence with a claim-submission schema_version \"1.0\" object describing "
    "what you claim and referencing recorded evidence ids in `evidence`. Never send a status "
    "field: the engine computes it and rejects forged or extra fields.\n"
    "4. Read the returned assessment. If status is not VERIFIED, do not claim completion; "
    "address missing, stale or contradicted requirements and obtain fresh evidence first.\n"
    "5. Use get_claim to reread a stored assessment, list_evidence for recent evidence "
    "summaries, get_session_status for status counts, and get_verification_report for a "
    "consolidated project summary. verify_git_remote performs one live git ls-remote when "
    "the validator supports it and reports a structured UNSUPPORTED result otherwise; it "
    "never fabricates remote state.\n\n"
    "State is scoped to the server's project root and stored in the local evidence and task "
    "stores; stdout is reserved for the MCP protocol and diagnostics go to stderr."
)

_CLAIM_EVIDENCE_DESCRIPTION = (
    "Evaluate and record a completion claim against gate-recorded evidence. The `submission` "
    "argument must be a JSON object following the verification-gate claim-submission schema "
    'schema_version "1.0" with required fields: schema_version, claim_type, subject, '
    "requested_assertion, parameters, and evidence. `evidence` is a list of items that "
    "reference gate-recorded evidence by evidence_ref id (ev_...); inline evidence items "
    "describe what the agent reports and are ignored. The agent only describes what it "
    "claims; the engine computes the status (VERIFIED, PARTIAL, UNVERIFIED, CONTRADICTED, "
    "or STALE) from trusted, fresh evidence. Caller-supplied status or verdict fields are "
    "rejected, never trusted. Returns the persisted assessment dict (claim_id, "
    "schema_version, engine_version, claim_type, subject, requested_assertion, status, "
    "supported, allowed_to_claim, reason, requirements, missing_evidence, stale_evidence, "
    "contradicted_by, unresolved_evidence, ignored_evidence, evidence_considered, "
    "evaluated_at). Claim completion only when status is VERIFIED and allowed_to_claim is "
    "true. Use list_evidence to find recorded evidence_ref ids. Submissions larger than "
    f"{MAX_PAYLOAD_BYTES} bytes are rejected."
)

_GET_CLAIM_DESCRIPTION = (
    "Return a stored claim assessment by claim_id (claim_ followed by 16-32 lowercase hex "
    "characters). Read-only: returns the exact engine-computed assessment persisted when "
    "claim_evidence was called; fails with an error if the claim does not exist."
)

_LIST_EVIDENCE_DESCRIPTION = (
    "List recent gate-recorded evidence summaries for this project, newest first. Read-only: "
    "returns only safe summary fields (evidence_id, type, provenance, origin, observed_at, "
    "session_id, summary) and never raw command output or response bodies. `limit` is "
    "clamped to 1-100 (default 20); `session_id` optionally filters to evidence recorded for "
    "one session. Use an evidence_id from the result as an evidence_ref in claim_evidence."
)

_VERIFY_FILESYSTEM_DESCRIPTION = (
    "Observe one path inside the project root with the filesystem validator. Read-only and "
    "does not record evidence: the engine re-runs the same validator when evaluating a "
    "file_exists or file_hash_matches claim. `path` must be relative to the project root (or "
    "an absolute path inside it); path traversal and symlink escapes are rejected. Returns "
    "exists, entry_type (file, directory, symlink, other or missing), size_bytes, the "
    "observed sha256 (only when `sha256` is supplied), expected_sha256 and sha256_matches "
    "(true/false, null when undetermined), plus evidence_id and observed_at."
)

_VERIFY_GIT_DESCRIPTION = (
    "Inspect the local git repository state with the git validator (fixed argv, no shell, no "
    "network). `repo` is relative to the project root and must stay inside it. Optionally "
    "pass `commit` (7-64 hex characters) to also report commit_sha, commit_exists and "
    "commit_on_branch. Returns is_repo, head_sha, branch, staged/unstaged/untracked counts, "
    "worktree_clean and any error code. Read-only and does not record evidence."
)

_VERIFY_GIT_REMOTE_DESCRIPTION = (
    "Check live remote git state with the git validator's `validate_remote_state`: one "
    "read-only `git ls-remote` with fixed argv, no shell, a sanitized environment and a "
    "bounded timeout. `remote` is a configured remote name or an allowed file://, https:// or "
    "ssh:// URL; a configured name is resolved to its URL and allowlisted before git runs. "
    "`branch` defaults to the checked-out branch. Returns remote_url, local_sha, remote_sha, "
    "remote_exists, in_sync, method and error. A probe is one observation and does not prove "
    "that a push completed. Read-only and records no evidence. If the installed git validator "
    "has no live remote check, a structured UNSUPPORTED result is returned instead of "
    "inventing remote state."
)

_PROBE_HTTP_DESCRIPTION = (
    "Perform exactly one HTTP GET against `url` and record the observation as evidence "
    "(evidence_id, status_code, completion, content_type, response_bytes, body_sha256, "
    "error). Redirects are not followed and response bodies are never stored. Only http and "
    "https URLs without credentials are accepted; `timeout` is 1-60 seconds (default 10); "
    "`session_id` optionally tags the evidence. Network policy: the MCP layer and the probe "
    "resolve the host and refuse private, loopback, link-local, multicast, reserved and "
    "unspecified targets (and unresolvable hosts) unless VERIFICATION_GATE_ALLOW_PRIVATE=1 is "
    "set. Address checks happen before each request, so a DNS answer that changes between the "
    "check and the connection is a documented limitation. Use the returned evidence_id as an "
    "evidence_ref in claim_evidence."
)

_BEGIN_TASK_DESCRIPTION = (
    "Create a task record with optional verification requirements. `task_id` is 1-120 "
    "characters of letters, digits, '.', '_' or '-'. Each requirement object accepts exactly "
    "claim_type (a supported claim type) and parameters (validated against that claim type's "
    "parameter schema); requirement ids are derived deterministically from both. "
    "Requirements are claim specifications, not evidence: evidence, status and verdict fields "
    "are rejected, and credential-shaped values are refused. Tasks are scoped by the project "
    "policy (verification-gate.toml in the project root when present, otherwise a fixed empty "
    "advisory policy); the response reports policy_source and policy_fingerprint. Creating an "
    "existing task_id is an error."
)

_GET_TASK_DESCRIPTION = (
    "Return a stored task record by task_id (created by begin_task). Read-only: returns the "
    "task status, policy fingerprint, requirements and evidence references, and states that "
    "the task is not automatically evaluated. Requirements are claim specifications; verify "
    "them by submitting claims with claim_evidence."
)

_REGISTER_REQUIREMENTS_DESCRIPTION = (
    "Append requirements to an open task using the same schema as begin_task (claim_type and "
    "parameters). Registering an identical requirement is idempotent; unknown fields, "
    "evidence/status fields and invalid claim_type or parameters are rejected. Returns the "
    "updated task record and the requirement ids that were added."
)

_ADD_TASK_EVIDENCE_DESCRIPTION = (
    "Attach an already-recorded evidence id (ev_...) to a task, optionally scoped to one "
    "requirement_id. The evidence id must exist in the project's signed store; this never "
    "creates or edits evidence and never marks anything verified. Returns the updated task "
    "record and the evidence_ref."
)

_EVALUATE_TASK_DESCRIPTION = (
    "Evaluate a stored task's requirements with the real verification engine (same engine as "
    "claim_evidence). Returns per-requirement statuses, assessment statuses, claim ids and "
    "reasons, plus overall status complete|incomplete|policy_mismatch. Requirements with no "
    "evidence refs still use built-in read-only validators where the claim type supports "
    "them (filesystem/git). With complete=true, marks the task completed only when every "
    "requirement is satisfied; otherwise completed is false and the evaluation explains why."
)

_GET_SESSION_STATUS_DESCRIPTION = (
    "Summarise stored assessments as counts of VERIFIED, PARTIAL, UNVERIFIED, CONTRADICTED "
    "and STALE, plus assessments_total, allowed_to_claim and the five most recent assessment "
    "summaries. Read-only. Assessments do not persist a session id, so `session_id` selects "
    "assessments whose considered evidence was recorded for that session "
    "(session_filter=\"evidence_linkage\"); without it all assessments in the project are "
    "counted (session_filter=\"none\")."
)

_GET_VERIFICATION_REPORT_DESCRIPTION = (
    "Return a consolidated, read-only verification report for this project: project_id and "
    "root, assessment totals and status counts, allowed_to_claim totals, per-claim-type "
    "totals, recorded evidence totals by type, task and requirement counts, and evidence "
    "store integrity status. The report only aggregates engine-computed assessments and does "
    "not assign any status itself."
)


def _validation_message(exc: SchemaValidationError) -> str:
    detail = " ".join("; ".join(exc.errors[:5]).split())[:600]
    return f"invalid claim submission: {detail}"


def _internal_error(tool_name: str, exc: BaseException) -> ToolError:
    """Log an unexpected failure to stderr and return a generic client error."""
    logger.error(
        "internal verification error in %s: %s",
        tool_name,
        type(exc).__name__,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return ToolError("internal verification error")


# --------------------------------------------------------------------------- arguments


def _raw_arguments(ctx: Context) -> dict[str, Any]:
    """Return the unvalidated tool arguments from the request context.

    The MCP SDK's generated argument model ignores unknown fields. New workflow tools
    therefore read the raw arguments and reject unknown keys explicitly; the
    evidence-contract tools keep their previous (permissive) behavior.
    """
    params: Any = ctx.request_context.params
    arguments: Any = params.get("arguments") if isinstance(params, dict) else getattr(params, "arguments", None)
    return arguments if isinstance(arguments, dict) else {}


def _reject_unknown(ctx: Context, allowed: frozenset[str]) -> None:
    unknown = sorted(set(_raw_arguments(ctx)) - allowed)
    if unknown:
        raise ToolError("invalid arguments: unknown field(s): " + ", ".join(unknown[:10]))


def _short(value: str, limit: int = 300) -> str:
    return " ".join(value.split())[:limit]


def _validate_session_id(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > 200:
        raise ToolError("invalid session_id: expected a non-empty string of at most 200 characters")
    return value


def _validate_ref(value: Any, *, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or not _REF_RE.match(value)
        or ".." in value
        or "//" in value
        or value.endswith((".", "/", ".lock"))
        or "/." in value
    ):
        raise ToolError(
            f"invalid {field}: expected 1-200 characters of letters, digits, '.', '_', '/' or "
            "'-' without '..', '//', '/.' or a trailing '.'/'/'"
        )
    return value


# ----------------------------------------------------------------------------- tasks


def _effective_policy(root: Path) -> tuple[Policy, str]:
    """Return the policy that scopes new tasks and where it came from.

    ``verification-gate.toml`` in the project root is authoritative when present.
    Otherwise a fixed, empty advisory policy is used; the fingerprint is reported
    so callers can see which policy a task was scoped by.
    """
    path = root / DEFAULT_POLICY_FILENAME
    if not path.is_file():
        return _DEFAULT_POLICY, "default"
    try:
        return load_policy(path), "file"
    except PolicyError as exc:
        raise ToolError(f"project policy is invalid: {_short(str(exc))}") from None


_EVIDENCE_REF_RE = re.compile(r"^ev_[0-9a-f]{16,64}$")
_REQUIREMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_evidence_ref(value: Any, *, field: str = "evidence_ref") -> str:
    if not isinstance(value, str) or not _EVIDENCE_REF_RE.fullmatch(value):
        raise ToolError(f"invalid {field}: expected ev_ followed by 16-64 lowercase hex characters")
    return value


def _validate_task_id(value: Any) -> str:
    if not isinstance(value, str) or not _TASK_ID_RE.fullmatch(value):
        raise ToolError(
            "invalid task_id: expected 1-120 characters of letters, digits, '.', '_' or '-'"
        )
    return value


def _coerce_claim_requirements(raw: Any) -> list[ClaimRequirement]:
    """Validate MCP requirement objects and convert them to policy requirements.

    A requirement declares what must be verified: ``claim_type`` plus the
    ``parameters`` that claim type needs. Evidence references and computed
    assessment fields (status, verdict, ...) are never requirements and are
    rejected. Requirement ids are derived deterministically by the task store
    from the claim type and parameters.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ToolError("invalid requirements: expected a list of requirement objects")
    if len(raw) > _MAX_REQUIREMENTS:
        raise ToolError(f"invalid requirements: at most {_MAX_REQUIREMENTS} requirements are allowed")
    requirements: list[ClaimRequirement] = []
    for index, item in enumerate(raw):
        where = f"invalid requirements[{index}]"
        if not isinstance(item, dict):
            raise ToolError(f"{where}: expected an object")
        forbidden = sorted(set(item) & _REQUIREMENT_FORBIDDEN_FIELDS)
        if forbidden:
            raise ToolError(
                f"{where}: {', '.join(forbidden)} describes evidence or an assessment, not a "
                "requirement; requirements only declare claim_type and parameters"
            )
        unknown = sorted(set(item) - _REQUIREMENT_FIELDS)
        if unknown:
            raise ToolError(f"{where}: unknown field(s): {', '.join(unknown[:10])}")
        claim_type = item.get("claim_type")
        if not isinstance(claim_type, str) or claim_type not in CLAIM_TYPES:
            raise ToolError(
                f"{where}: claim_type must be one of: {', '.join(sorted(CLAIM_TYPES))}"
            )
        try:
            parameters = validate_claim_parameters(claim_type, item.get("parameters", {}))
        except PolicyError as exc:
            raise ToolError(f"{where}: {_short(str(exc))}") from None
        requirements.append(ClaimRequirement(claim_type=claim_type, params=parameters))
    return requirements


def _validate_remote_value(value: Any) -> str:
    """Validate a configured remote name or an allowed remote URL."""
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ToolError(
            "invalid remote: expected a configured remote name or an allowed file://, https:// "
            "or ssh:// URL"
        )
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ToolError("invalid remote: must not contain whitespace or control characters")
    if "://" in value:
        try:
            parts = urllib.parse.urlsplit(value)
        except ValueError:
            raise ToolError("invalid remote: not a valid URL") from None
        if parts.scheme not in _REMOTE_URL_SCHEMES:
            raise ToolError("invalid remote: URL scheme must be file, https or ssh")
        if parts.scheme != "file" and not parts.hostname:
            raise ToolError("invalid remote: URL must include a host")
        if parts.password is not None:
            raise ToolError("invalid remote: credentials in URLs are not allowed")
        return value
    if not _REMOTE_NAME_RE.fullmatch(value):
        raise ToolError(
            "invalid remote: expected a configured remote name of letters, digits, '.', '_' or '-'"
        )
    return value


# ----------------------------------------------------------------------- network policy


def _allow_private_targets() -> bool:
    return os.environ.get(_PRIVATE_ALLOW_ENV) == "1"


def _blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _resolve_addresses(host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return []
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        raw = info[4][0]
        if not isinstance(raw, str):
            continue
        try:
            addresses.append(ipaddress.ip_address(raw.split("%", 1)[0]))
        except ValueError:
            continue
    return addresses


def _http_target(url: Any) -> tuple[str, int]:
    """Validate an http(s) URL shape and return (host, port)."""
    if not isinstance(url, str) or not url:
        raise ToolError("invalid url: expected a non-empty string")
    if len(url) > 2048:
        raise ToolError("invalid url: exceeds 2048 characters")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ToolError("invalid url: must not contain whitespace or control characters")
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        raise ToolError("invalid url: not a valid URL") from None
    if parts.scheme.lower() not in _HTTP_SCHEMES:
        raise ToolError("invalid url: scheme must be http or https")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise ToolError("invalid url: credentials in URLs are not allowed")
    host = parts.hostname
    if not host:
        raise ToolError("invalid url: must include a host")
    try:
        port = parts.port
    except ValueError:
        raise ToolError("invalid url: port is invalid") from None
    default_port = 443 if parts.scheme.lower() == "https" else 80
    return host, port if port is not None else default_port


def _enforce_network_policy(url: Any) -> None:
    host, port = _http_target(url)
    if _allow_private_targets():
        return
    addresses = _resolve_addresses(host, port)
    if not addresses:
        raise ToolError(
            "blocked by network policy: the url host did not resolve; no request was made"
        )
    if any(_blocked_address(address) for address in addresses):
        raise ToolError(
            "blocked by network policy: private, loopback, link-local, multicast, reserved and "
            f"unspecified targets require {_PRIVATE_ALLOW_ENV}=1; no request was made"
        )


# ---------------------------------------------------------------------------- tool impl


def _now_iso() -> str:
    return isoformat_z(datetime.now(UTC))


def _filesystem_result(item: dict[str, Any], *, path: str, expected: str | None) -> dict[str, Any]:
    details = item["details"]
    observed = details.get("sha256")
    matches: bool | None = None
    if isinstance(observed, str) and expected is not None:
        matches = observed.lower() == expected.lower()
    return {
        "tool": "verify_filesystem",
        "path": path,
        "exists": details.get("exists"),
        "entry_type": details.get("entry_type"),
        "size_bytes": details.get("size_bytes"),
        "sha256": observed,
        "expected_sha256": expected.lower() if expected is not None else None,
        "sha256_matches": matches,
        "error": details.get("error"),
        "evidence_id": item["evidence_id"],
        "provenance": item["provenance"],
        "observed_at": item["observed_at"],
        "recorded": False,
    }


def _git_result(item: dict[str, Any], *, repo: str) -> dict[str, Any]:
    details = item["details"]
    return {
        "tool": "verify_git",
        "repo": repo,
        "is_repo": details.get("is_repo"),
        "head_sha": details.get("head_sha"),
        "branch": details.get("branch"),
        "staged_count": details.get("staged_count"),
        "unstaged_count": details.get("unstaged_count"),
        "untracked_count": details.get("untracked_count"),
        "worktree_clean": details.get("worktree_clean"),
        "requested_commit": details.get("requested_commit"),
        "commit_sha": details.get("commit_sha"),
        "commit_exists": details.get("commit_exists"),
        "commit_on_branch": details.get("commit_on_branch"),
        "error": details.get("error"),
        "evidence_id": item["evidence_id"],
        "provenance": item["provenance"],
        "observed_at": item["observed_at"],
        "recorded": False,
    }


_REMOTE_VERIFIER_NAMES = ("validate_remote_state", "validate_remote", "verify_remote")


def _remote_verifier() -> Callable[..., dict[str, Any]] | None:
    for name in _REMOTE_VERIFIER_NAMES:
        candidate = getattr(git_validators, name, None)
        if callable(candidate):
            return cast("Callable[..., dict[str, Any]]", candidate)
    return None


def _call_remote_verifier(
    verifier: Callable[..., dict[str, Any]],
    root: Path,
    *,
    repo: str,
    remote: str,
    branch: str | None,
) -> dict[str, Any]:
    """Call a future live remote verifier with only the keywords it declares."""
    kwargs: dict[str, Any] = {"repo": repo, "remote": remote}
    if branch is not None:
        kwargs["branch"] = branch
    try:
        parameters: Mapping[str, inspect.Parameter] = inspect.signature(verifier).parameters
    except (TypeError, ValueError):
        parameters = {}
    if parameters and not any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    ):
        kwargs = {key: value for key, value in kwargs.items() if key in parameters}
    return verifier(root, **kwargs)


def _status_counts(assessments: list[dict[str, Any]]) -> dict[str, int]:
    counts = {status.value: 0 for status in Status}
    for assessment in assessments:
        status = assessment.get("status")
        if isinstance(status, str) and status in counts:
            counts[status] += 1
    return counts


def _assessment_summaries(assessments: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    return [
        {
            "claim_id": assessment.get("claim_id"),
            "claim_type": assessment.get("claim_type"),
            "status": assessment.get("status"),
            "allowed_to_claim": assessment.get("allowed_to_claim"),
            "evaluated_at": assessment.get("evaluated_at"),
        }
        for assessment in assessments[:limit]
    ]


def _session_assessments(
    engine: VerificationEngine, session_id: str | None
) -> list[dict[str, Any]]:
    assessments = engine.store.load_assessments(limit=_MAX_REPORT_ASSESSMENTS)
    if session_id is None:
        return assessments
    records = engine.store.load()
    session_by_evidence: dict[str, Any] = {
        str(record.get("evidence_id")): record.get("session_id") for record in records.records
    }
    matches: list[dict[str, Any]] = []
    for assessment in assessments:
        considered = assessment.get("evidence_considered")
        if not isinstance(considered, list):
            continue
        for entry in considered:
            if isinstance(entry, dict) and session_by_evidence.get(str(entry.get("evidence_id"))) == session_id:
                matches.append(assessment)
                break
    return matches


def create_server(
    *,
    engine: VerificationEngine | None = None,
    root: Path | None = None,
    state_dir: Path | None = None,
) -> MCPServer:
    """Build the verification-gate MCP server.

    If ``engine`` is omitted, an engine backed by an ``EvidenceStore`` in
    ``state_dir`` (or the default state dir) scoped to ``root`` (or the current
    working directory) is created.
    """
    if engine is None:
        base = Path(os.path.realpath(os.fspath(root))) if root is not None else Path(os.path.realpath(os.fspath(Path.cwd())))
        store = EvidenceStore(state_dir=state_dir, project_root=base)
        engine = VerificationEngine(store, root=base)

    task_store = TaskStore(state_dir=engine.store.state_dir, project_root=engine.root)

    server = MCPServer(
        PACKAGE_NAME,
        version=ENGINE_VERSION,
        instructions=INSTRUCTIONS,
    )

    @server.tool(
        name="claim_evidence",
        description=_CLAIM_EVIDENCE_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Evaluate and record a claim",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def claim_evidence(ctx: Context, submission: dict[str, Any]) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"submission"}))
        if not isinstance(submission, dict):
            raise ToolError("invalid claim submission: submission must be a JSON object")
        try:
            encoded = json.dumps(submission, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError, RecursionError, OverflowError):
            raise ToolError("invalid claim submission: submission must be JSON-serializable") from None
        if len(encoded) > MAX_PAYLOAD_BYTES:
            raise ToolError(f"invalid claim submission: payload exceeds {MAX_PAYLOAD_BYTES} bytes")
        try:
            return engine.submit_claim(submission)
        except SchemaValidationError as exc:
            raise ToolError(_validation_message(exc)) from None
        except ClaimInputError as exc:
            detail = " ".join(str(exc).split())[:300]
            raise ToolError(f"invalid claim submission: {detail}") from None
        except PayloadTooLarge as exc:
            raise ToolError(f"invalid claim submission: {exc}") from None
        except Exception as exc:
            raise _internal_error("claim_evidence", exc) from None

    @server.tool(
        name="get_claim",
        description=_GET_CLAIM_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Get stored claim assessment",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def get_claim(ctx: Context, claim_id: str) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"claim_id"}))
        if not isinstance(claim_id, str) or not _CLAIM_ID_RE.fullmatch(claim_id):
            raise ToolError(
                "invalid claim_id: expected claim_ followed by 16-32 lowercase hex characters"
            )
        try:
            assessment = engine.get_claim(claim_id)
        except Exception as exc:
            raise _internal_error("get_claim", exc) from None
        if assessment is None:
            raise ToolError("claim not found")
        return assessment

    @server.tool(
        name="list_evidence",
        description=_LIST_EVIDENCE_DESCRIPTION,
        annotations=ToolAnnotations(
            title="List recorded evidence summaries",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def list_evidence(
        ctx: Context, limit: int = 20, session_id: str | None = None
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"limit", "session_id"}))
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ToolError("invalid limit: expected an integer")
        bounded_limit = max(1, min(limit, 100))
        if session_id is not None and (
            not isinstance(session_id, str) or not session_id or len(session_id) > 200
        ):
            raise ToolError("invalid session_id: expected a non-empty string of at most 200 characters")
        try:
            evidence = engine.list_evidence(limit=bounded_limit, session_id=session_id)
        except Exception as exc:
            raise _internal_error("list_evidence", exc) from None
        return {"project_id": engine.store.project_id, "evidence": evidence}

    @server.tool(
        name="verify_filesystem",
        description=_VERIFY_FILESYSTEM_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Observe a filesystem path",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def verify_filesystem(
        ctx: Context,
        path: str,
        sha256: str | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"path", "sha256"}))
        if not isinstance(path, str) or not path or "\x00" in path or len(path) > 1024:
            raise ToolError("invalid path: expected a non-empty string of at most 1024 characters")
        expected: str | None = None
        if sha256 is not None:
            if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
                raise ToolError("invalid sha256: expected 64 hexadecimal characters")
            expected = sha256
        try:
            item = validate_filesystem(engine.root, path, hash_file=expected is not None)
        except ValidatorError as exc:
            raise ToolError(f"invalid path: {_short(str(exc))}") from None
        return _filesystem_result(item, path=path, expected=expected)

    @server.tool(
        name="verify_git",
        description=_VERIFY_GIT_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Observe local git state",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def verify_git(
        ctx: Context,
        repo: str = ".",
        commit: str | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"repo", "commit"}))
        if not isinstance(repo, str) or not repo or "\x00" in repo or len(repo) > 512:
            raise ToolError("invalid repo: expected a non-empty string of at most 512 characters")
        if commit is not None and (not isinstance(commit, str) or not _COMMIT_RE.fullmatch(commit)):
            raise ToolError("invalid commit: expected 7-64 hexadecimal characters")
        try:
            item = validate_repository_state(engine.root, repo=repo, commit=commit)
        except ValidatorError as exc:
            raise ToolError(f"invalid repository: {_short(str(exc))}") from None
        return _git_result(item, repo=repo)

    @server.tool(
        name="verify_git_remote",
        description=_VERIFY_GIT_REMOTE_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Check live remote git state (read-only)",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    def verify_git_remote(
        ctx: Context,
        repo: str = ".",
        remote: str = "origin",
        branch: str | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"repo", "remote", "branch"}))
        if not isinstance(repo, str) or not repo or "\x00" in repo or len(repo) > 512:
            raise ToolError("invalid repo: expected a non-empty string of at most 512 characters")
        _validate_remote_value(remote)
        if branch is not None:
            _validate_ref(branch, field="branch")
        verifier = _remote_verifier()
        base = {"tool": "verify_git_remote", "repo": repo, "remote": remote, "branch": branch}
        if verifier is None:
            return {
                **base,
                "status": "UNSUPPORTED",
                "supported": False,
                "unverified": True,
                "reason": (
                    "No live remote verification is implemented: validators/git.py provides only "
                    "validate_push_state, which compares local refs/heads with the local "
                    "remote-tracking ref refs/remotes/<remote>/<branch> and never contacts the "
                    "remote. No remote state is reported."
                ),
                "available_alternative": "git_changes_pushed claim (local remote-tracking check)",
            }
        try:
            item = _call_remote_verifier(
                verifier, engine.root, repo=repo, remote=remote, branch=branch
            )
        except ValidatorError as exc:
            raise ToolError(f"invalid remote check: {_short(str(exc))}") from None
        details = item.get("details", {})
        return {
            **base,
            "supported": True,
            "checked": True,
            "operation": details.get("operation"),
            "remote_url": details.get("remote_url"),
            "local_sha": details.get("local_sha"),
            "remote_sha": details.get("remote_sha"),
            "remote_exists": details.get("remote_exists"),
            "in_sync": details.get("in_sync"),
            "method": details.get("method"),
            "error": details.get("error"),
            "evidence_id": item.get("evidence_id"),
            "provenance": item.get("provenance"),
            "observed_at": item.get("observed_at"),
            "recorded": False,
        }

    @server.tool(
        name="probe_http",
        description=_PROBE_HTTP_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Probe an HTTP endpoint",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        ),
    )
    def probe_http(
        ctx: Context,
        url: str,
        timeout: float = 10.0,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"url", "timeout", "session_id"}))
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ToolError("invalid timeout: expected a number between 1 and 60 seconds")
        timeout_value = float(timeout)
        if not 1.0 <= timeout_value <= 60.0:
            raise ToolError("invalid timeout: expected a number between 1 and 60 seconds")
        session = _validate_session_id(session_id)
        _enforce_network_policy(url)
        try:
            record = perform_http_probe(
                url,
                timeout=timeout_value,
                root=engine.root,
                state_dir=engine.store.state_dir,
                session_id=session,
            )
        except ProbeInputError as exc:
            raise ToolError(f"invalid probe request: {_short(str(exc))}") from None
        except Exception as exc:
            raise _internal_error("probe_http", exc) from None
        details = record.get("details", {})
        return {
            "tool": "probe_http",
            "evidence_id": record.get("evidence_id"),
            "url": details.get("url"),
            "status_code": details.get("status_code"),
            "request_completed": details.get("request_completed"),
            "response_complete": details.get("response_complete"),
            "completion": details.get("completion"),
            "content_type": details.get("content_type"),
            "response_bytes": details.get("response_bytes"),
            "body_sha256": details.get("body_sha256"),
            "error": details.get("error"),
            "provenance": record.get("provenance"),
            "origin": record.get("origin"),
            "session_id": record.get("session_id"),
            "observed_at": record.get("observed_at"),
            "recorded": True,
            "private_targets_allowed": _allow_private_targets(),
        }

    @server.tool(
        name="begin_task",
        description=_BEGIN_TASK_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Create a task with requirements",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def begin_task(
        ctx: Context,
        task_id: str,
        requirements: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"task_id", "requirements"}))
        _validate_task_id(task_id)
        if requirements is not None and not isinstance(requirements, list):
            raise ToolError("invalid requirements: expected a list of requirement objects")
        policy, policy_source = _effective_policy(engine.root)
        if requirements is None:
            # Match CLI: with no explicit requirements, materialize the project policy's
            # task requirements (or requirements) when present.
            policy_set = policy.task_requirements
            if not policy_set.as_claim_requirements():
                policy_set = policy.requirements
            required: Any = policy_set if policy_set.as_claim_requirements() else []
        else:
            required = _coerce_claim_requirements(requirements)
        try:
            record = task_store.begin_task(task_id, required, policy_fingerprint(policy))
        except TaskExistsError:
            raise ToolError(f"task already exists: {task_id}") from None
        except (TaskError, PolicyError) as exc:
            raise ToolError(f"invalid task: {_short(str(exc))}") from None
        return {
            "tool": "begin_task",
            "task": record,
            "requirement_count": len(record["requirements"]),
            "policy_source": policy_source,
            "policy_fingerprint": policy_fingerprint(policy),
        }

    @server.tool(
        name="get_task",
        description=_GET_TASK_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Get a stored task",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def get_task(ctx: Context, task_id: str) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"task_id"}))
        _validate_task_id(task_id)
        try:
            record = task_store.get_task(task_id)
        except TaskError as exc:
            raise _internal_error("get_task", exc) from None
        if record is None:
            raise ToolError("task not found")
        requirements = record.get("requirements")
        return {
            "tool": "get_task",
            "task": record,
            "requirement_count": len(requirements) if isinstance(requirements, list) else 0,
            "evaluated": False,
            "note": (
                "Requirements are claim specifications, not evidence. Submit a claim with "
                "claim_evidence to verify each one."
            ),
        }

    @server.tool(
        name="register_requirements",
        description=_REGISTER_REQUIREMENTS_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Register task requirements",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def register_requirements(
        ctx: Context,
        task_id: str,
        requirements: list[dict[str, Any]],
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"task_id", "requirements"}))
        _validate_task_id(task_id)
        if not isinstance(requirements, list) or not requirements:
            raise ToolError("invalid requirements: expected a non-empty list of requirement objects")
        required = _coerce_claim_requirements(requirements)
        try:
            before = task_store.get_task(task_id)
        except TaskError as exc:
            raise _internal_error("register_requirements", exc) from None
        if before is None:
            raise ToolError("task not found")
        before_ids = {
            item.get("requirement_id")
            for item in before.get("requirements", [])
            if isinstance(item, dict)
        }
        try:
            updated = task_store.register_requirements(task_id, required)
        except (TaskError, PolicyError) as exc:
            raise ToolError(f"invalid requirements: {_short(str(exc))}") from None
        after_items = [item for item in updated["requirements"] if isinstance(item, dict)]
        added = [
            str(item.get("requirement_id"))
            for item in after_items
            if item.get("requirement_id") not in before_ids
        ]
        return {
            "tool": "register_requirements",
            "task": updated,
            "added": added,
            "requirement_count": len(updated["requirements"]),
        }

    @server.tool(
        name="add_task_evidence",
        description=_ADD_TASK_EVIDENCE_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Attach recorded evidence to a task",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def add_task_evidence(
        ctx: Context,
        task_id: str,
        evidence_ref: str,
        requirement_id: str | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"task_id", "evidence_ref", "requirement_id"}))
        _validate_task_id(task_id)
        evidence_ref = _validate_evidence_ref(evidence_ref)
        if requirement_id is not None and (
            not isinstance(requirement_id, str) or not _REQUIREMENT_ID_RE.fullmatch(requirement_id)
        ):
            raise ToolError(
                "invalid requirement_id: expected 1-64 characters of letters, digits, "
                "'.', '_' or '-'"
            )
        if engine.store.get(evidence_ref) is None:
            raise ToolError("evidence not found in this project store")
        try:
            updated = task_store.add_evidence_ref(task_id, evidence_ref, requirement_id)
        except TaskError as exc:
            raise ToolError(f"invalid task evidence: {_short(str(exc))}") from None
        return {
            "tool": "add_task_evidence",
            "task": updated,
            "evidence_ref": evidence_ref,
            "requirement_id": requirement_id,
            "recorded": False,
            "note": "The evidence was recorded earlier; this links it to the task.",
        }

    @server.tool(
        name="evaluate_task",
        description=_EVALUATE_TASK_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Evaluate a task with the verification engine",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def evaluate_task(
        ctx: Context,
        task_id: str,
        complete: bool = False,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"task_id", "complete"}))
        raw_args = _raw_arguments(ctx)
        if "complete" in raw_args and not isinstance(raw_args["complete"], bool):
            raise ToolError("invalid complete: expected a boolean (true/false)")
        if "task_id" in raw_args and not isinstance(raw_args["task_id"], str):
            raise ToolError("invalid task_id: expected a string")
        _validate_task_id(task_id)
        if not isinstance(complete, bool):
            raise ToolError("invalid complete: expected a boolean")
        try:
            record = task_store.get_task(task_id)
        except TaskError as exc:
            raise _internal_error("evaluate_task", exc) from None
        if record is None:
            raise ToolError("task not found")
        try:
            policy, policy_source = _effective_policy(engine.root)
        except ToolError as exc:
            raise ToolError(str(exc)) from None
        try:
            evaluation = task_store.evaluate_task(task_id, engine, policy=policy)
        except TaskError as exc:
            raise _internal_error("evaluate_task", exc) from None
        completed = False
        if complete and evaluation.get("status") == "complete":
            try:
                evaluation = task_store.complete_task(task_id, engine, policy=policy)
                completed = True
            except TaskError as exc:
                raise ToolError(f"task could not be completed: {_short(str(exc))}") from None
        return {
            "tool": "evaluate_task",
            "task_id": task_id,
            "complete_requested": complete,
            "completed": completed,
            "status": evaluation.get("status"),
            "policy_source": policy_source,
            "evaluation": evaluation,
        }

    @server.tool(
        name="get_session_status",
        description=_GET_SESSION_STATUS_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Get verification status counts",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def get_session_status(
        ctx: Context,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset({"session_id"}))
        session = _validate_session_id(session_id)
        try:
            assessments = _session_assessments(engine, session)
        except Exception as exc:
            raise _internal_error("get_session_status", exc) from None
        return {
            "tool": "get_session_status",
            "session_id": session,
            "session_filter": "evidence_linkage" if session is not None else "none",
            "assessments_total": len(assessments),
            "counts": _status_counts(assessments),
            "allowed_to_claim": sum(
                1 for assessment in assessments if assessment.get("allowed_to_claim") is True
            ),
            "latest_assessments": _assessment_summaries(assessments, 5),
        }

    @server.tool(
        name="get_verification_report",
        description=_GET_VERIFICATION_REPORT_DESCRIPTION,
        annotations=ToolAnnotations(
            title="Get consolidated verification report",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def get_verification_report(ctx: Context) -> dict[str, Any]:
        _reject_unknown(ctx, frozenset())
        store = engine.store
        try:
            assessments = store.load_assessments(limit=_MAX_REPORT_ASSESSMENTS)
            records = store.load()
        except Exception as exc:
            raise _internal_error("get_verification_report", exc) from None

        by_claim_type: dict[str, dict[str, int]] = {}
        for assessment in assessments:
            claim_type = assessment.get("claim_type")
            if not isinstance(claim_type, str):
                continue
            bucket = by_claim_type.setdefault(claim_type, {"total": 0, "allowed_to_claim": 0})
            bucket["total"] += 1
            if assessment.get("allowed_to_claim") is True:
                bucket["allowed_to_claim"] += 1

        evidence_by_type: dict[str, int] = {}
        for record in records.records:
            evidence_type = record.get("type")
            if isinstance(evidence_type, str):
                evidence_by_type[evidence_type] = evidence_by_type.get(evidence_type, 0) + 1

        try:
            task_records = task_store.list_tasks()
            latest: str | None = None
            requirement_count = 0
            completed = 0
            for record in task_records:
                requirements = record.get("requirements")
                if isinstance(requirements, list):
                    requirement_count += len(requirements)
                if record.get("status") == "completed":
                    completed += 1
                updated = record.get("updated_at")
                if isinstance(updated, str) and (latest is None or updated > latest):
                    latest = updated
            tasks: dict[str, Any] = {
                "available": True,
                "total_tasks": len(task_records),
                "completed_tasks": completed,
                "total_requirements": requirement_count,
                "latest_updated_at": latest,
            }
        except (TaskError, OSError):
            tasks = {
                "available": False,
                "total_tasks": None,
                "completed_tasks": None,
                "total_requirements": None,
                "latest_updated_at": None,
            }

        integrity: dict[str, Any]
        try:
            errors = store.integrity_errors()
            integrity = {"ok": not errors, "error_count": len(errors), "errors": errors[:10]}
        except Exception as exc:
            integrity = {
                "ok": None,
                "error_count": None,
                "errors": [f"integrity check failed: {type(exc).__name__}"],
            }

        return {
            "tool": "get_verification_report",
            "project_id": store.project_id,
            "root": os.fspath(engine.root),
            "generated_at": _now_iso(),
            "assessments": {
                "total": len(assessments),
                "counts": _status_counts(assessments),
                "allowed_to_claim": sum(
                    1 for assessment in assessments if assessment.get("allowed_to_claim") is True
                ),
                "by_claim_type": by_claim_type,
            },
            "evidence": {
                "total": len(records.records),
                "by_type": evidence_by_type,
                "store_errors": len(records.errors),
            },
            "tasks": tasks,
            "store_integrity": integrity,
        }

    return server


def main() -> None:
    """Run the MCP server over stdio using the current directory as project root."""
    raw_root = os.environ.get("VERIFICATION_GATE_ROOT")
    root: Path | None = None
    if raw_root:
        candidate = Path(raw_root).expanduser()
        if not candidate.is_dir():
            print(
                "verification-gate: VERIFICATION_GATE_ROOT must be an existing directory",
                file=sys.stderr,
            )
            raise SystemExit(2)
        root = Path(os.path.realpath(os.fspath(candidate)))
    try:
        server = create_server(root=root)
    except OSError as exc:
        print(f"verification-gate: cannot initialize server ({type(exc).__name__})", file=sys.stderr)
        raise SystemExit(3) from None
    server.run("stdio")


if __name__ == "__main__":
    main()
