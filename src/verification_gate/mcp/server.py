"""MCP stdio server exposing verification-gate's evidence contract as tools.

The server exposes only three tools: ``claim_evidence``, ``get_claim`` and
``list_evidence``. It provides no shell execution, no arbitrary filesystem
access and no network tools. Evidence must be recorded by gate-owned
collectors (hooks, validators, the CLI HTTP probe) before a claim can verify.
stdout is reserved for the MCP protocol; all diagnostics go to stderr.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ..engine import ClaimInputError, VerificationEngine
from ..evidence import EvidenceStore
from ..models import ENGINE_VERSION, PACKAGE_NAME
from ..schema import MAX_PAYLOAD_BYTES, PayloadTooLarge, SchemaValidationError

logger = logging.getLogger("verification_gate.mcp")

_CLAIM_ID_RE = re.compile(r"^claim_[0-9a-f]{16,32}$")

INSTRUCTIONS = (
    "verification-gate is an evidence contract for completion claims. The engine, not the "
    "agent, assigns a claim's status (VERIFIED, PARTIAL, UNVERIFIED, CONTRADICTED or STALE) "
    "from trusted evidence recorded by gate-owned collectors (hooks, validators, the CLI HTTP "
    "probe). Only VERIFIED means the claim is supported and allowed to be stated as complete.\n\n"
    "Workflow:\n"
    "1. Obtain fresh evidence before claiming: recorded evidence ids (ev_...) come from gate "
    "hooks or the CLI (`verification-gate probe http URL`, `verification-gate evidence`). "
    "This server cannot record evidence, run commands, read arbitrary files or access the "
    "network. Inline evidence inside a submission is treated as agent-reported and ignored.\n"
    "2. Call claim_evidence with a claim-submission schema_version \"1.0\" object describing "
    "what you claim and referencing recorded evidence ids in `evidence`. Never send a status "
    "field: the engine computes it and rejects forged or extra fields.\n"
    "3. Read the returned assessment. If status is not VERIFIED, do not claim completion; "
    "address missing, stale or contradicted requirements and obtain fresh evidence first.\n"
    "4. Use get_claim to reread a stored assessment by claim_id and list_evidence to inspect "
    "recent recorded evidence summaries (newest first).\n\n"
    "State is scoped to the server's project root and stored in the local evidence store; "
    "stdout is reserved for the MCP protocol and diagnostics go to stderr."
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
    def claim_evidence(submission: dict[str, Any]) -> dict[str, Any]:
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
    def get_claim(claim_id: str) -> dict[str, Any]:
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
    def list_evidence(limit: int = 20, session_id: str | None = None) -> dict[str, Any]:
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
