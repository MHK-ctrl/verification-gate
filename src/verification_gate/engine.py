"""Framework-agnostic verification engine.

The engine is the only component allowed to assign an evidence status. It evaluates a
claim against trusted, fresh evidence (gate-recorded observations, independent
validators and probe records) and returns a structured assessment.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .evidence import EvidenceStore
from .models import (
    DEFAULT_MAX_EVIDENCE_AGE,
    ENGINE_VERSION,
    FUTURE_SKEW_SECONDS,
    SCHEMA_VERSION,
    TRUSTED_PROVENANCE,
    UNTRUSTED_EVIDENCE_TYPES,
    Provenance,
    Status,
    isoformat_z,
    parse_timestamp,
    utcnow,
)
from .schema import validate_instance
from .validators import (
    ValidatorError,
    validate_commit_exists,
    validate_filesystem,
    validate_push_state,
    validate_repository_state,
)
from .validators.filesystem import resolve_path

_FRESHNESS_ENV = "VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS"


def _default_max_age(claim_type: str) -> int:
    """Default freshness window: env override (1..604800s) else per-type default."""
    raw = os.environ.get(_FRESHNESS_ENV)
    if raw is not None:
        try:
            value = int(raw.strip())
        except ValueError:
            value = 0
        if 1 <= value <= 604800:
            return value
    return DEFAULT_MAX_EVIDENCE_AGE.get(claim_type, 1800)



class ClaimInputError(ValueError):
    """Raised when claim parameters are well-formed JSON but invalid for the claim type."""


_BAD_COMPLETION = ("timed_out", "killed", "interrupted", "failed", "error")
_OK_DEPLOY_COMPLETION = ("completed", "succeeded", "success", "deployed")
_BAD_DEPLOY_STATUS = ("failed", "rolled_back", "cancelled", "error", "rejected")
_OK_PUBLICATION = ("published", "released", "live")
_BAD_PUBLICATION = ("draft", "failed", "not_found", "unpublished", "deleted", "pending")
_REQ_STATES = ("satisfied", "incomplete", "missing", "stale", "contradicted")


@dataclass
class EvidenceItem:
    evidence_id: str
    type: str
    provenance: str
    details: dict[str, Any]
    observed_at: datetime
    expires_at: datetime | None
    source: str  # "store" | "validator"
    origin: str = ""
    session_id: str | None = None
    tool_use_id: str | None = None


@dataclass
class EvalOutcome:
    requirements: dict[str, str]
    reason: str
    contradicted_by: list[str]
    stale_ids: list[str]


def _norm(text: Any) -> str:
    return " ".join(str(text).split()) if isinstance(text, str) else ""


def _norm_path(path: str) -> str:
    return os.path.normpath(path).replace(os.sep, "/")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_2xx(code: Any) -> bool:
    return _is_int(code) and 200 <= code <= 299


def _outcome(
    requirements: dict[str, str],
    reason: str,
    contradicted_by: list[str] | None = None,
    stale: list[EvidenceItem] | None = None,
) -> EvalOutcome:
    return EvalOutcome(
        requirements={k: (v if v in _REQ_STATES else "missing") for k, v in requirements.items()},
        reason=reason,
        contradicted_by=list(contradicted_by or []),
        stale_ids=[i.evidence_id for i in (stale or [])],
    )


def _no_fresh(requirements: list[str], stale_rel: list[EvidenceItem], what: str) -> EvalOutcome:
    state = "stale" if stale_rel else "missing"
    if stale_rel:
        reason = (
            f"The only relevant {what} evidence is stale (outside the freshness window or expired); "
            "no fresh evidence supports this claim."
        )
    else:
        reason = f"No trusted {what} evidence supports this claim."
    return _outcome({r: state for r in requirements}, reason, stale=stale_rel)


class VerificationEngine:
    """Evaluates completion claims against an EvidenceStore and read-only validators."""

    def __init__(
        self,
        store: EvidenceStore,
        *,
        root: Path | None = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.store = store
        self.root = Path(os.path.realpath(os.fspath(root if root is not None else store.project_root)))
        self._clock = clock

    def now(self) -> datetime:
        return self._clock()

    # ------------------------------------------------------------------ public API
    def claim_evidence(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Canonical evidence-submission interface.

        A caller submits a claim plus references to gate-recorded evidence. The engine
        — never the caller — computes and persists the status. ``submit_claim`` is an
        equivalent alias kept for readability.
        """
        return self.submit_claim(payload)

    def submit_claim(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate, evaluate and persist an assessment for a claim submission."""
        validate_instance("claim-submission", payload)
        claim_id = "claim_" + secrets.token_hex(12)
        claim = self._prepare_claim(payload, claim_id)
        assessment = self._evaluate(claim)
        validate_instance("claim-assessment", assessment)
        self.store.save_assessment(assessment)
        return assessment

    def get_claim(self, claim_id: str) -> dict[str, Any] | None:
        return self.store.get_assessment(claim_id)

    def list_evidence(self, *, limit: int = 20, session_id: str | None = None) -> list[dict[str, Any]]:
        records = self.store.recent(limit=limit, session_id=session_id)
        safe = []
        for rec in records:
            details = rec.get("details", {})
            summary: dict[str, Any] = {}
            for key in ("command", "command_kind", "path", "completion", "exit_code", "url", "operation", "status"):
                if key in details and details[key] is not None:
                    summary[key] = details[key]
            safe.append(
                {
                    "evidence_id": rec["evidence_id"],
                    "type": rec["type"],
                    "provenance": rec.get("provenance"),
                    "origin": rec.get("origin"),
                    "observed_at": rec.get("observed_at"),
                    "session_id": rec.get("session_id"),
                    "summary": summary,
                }
            )
        return safe

    def evaluate_for_hook(self, claim_type: str, session_id: str | None) -> dict[str, Any]:
        """Evaluate an auto-detected claim using evidence recorded for one session.

        Used only by the Claude Code Stop hook. It never persists an assessment and it
        bypasses submission parsing because the claim was inferred from prose, not submitted.
        """
        records = self.store.load()
        if records.errors:
            store_errors = records.errors
            usable: list[dict[str, Any]] = []
        else:
            store_errors = []
            usable = records.records
        pool = [r for r in usable if session_id is None or r.get("session_id") == session_id]
        pool = pool[-100:]
        evidence: list[dict[str, Any]] = [{"evidence_ref": r["evidence_id"]} for r in pool]
        now = self.now()
        params: dict[str, Any] = {}
        if claim_type == "deployment_healthy":
            http_items = [r for r in pool if r.get("type") == "http"]
            if http_items:
                url = http_items[-1].get("details", {}).get("url")
                if isinstance(url, str) and url.startswith(("http://", "https://")):
                    params["url"] = url
        claim = {
            "claim_id": "hook_" + secrets.token_hex(8),
            "claim_type": claim_type,
            "subject": "auto-detected completion claim",
            "requested_assertion": "auto-detected completion claim",
            "scope": {"session_id": session_id} if session_id else {},
            "parameters": params,
            "max_evidence_age_seconds": _default_max_age(claim_type),
            "evidence": evidence,
            "hook_mode": True,
            "store_integrity_errors": store_errors,
            "base_root": self.root,
        }
        claim["builtin_items"] = self._run_validators(claim_type, params, self.root, strict=False)
        claim["now"] = now
        assessment = self._evaluate(claim)
        assessment["claim_id"] = "claim_" + secrets.token_hex(12)
        return assessment

    # --------------------------------------------------------------- claim preparation
    def _prepare_claim(self, payload: dict[str, Any], claim_id: str) -> dict[str, Any]:
        now = self.now()
        scope = payload.get("scope", {})
        base_root = self._scope_root(scope)
        params = dict(payload["parameters"])
        claim_type = payload["claim_type"]
        if (
            claim_type in ("file_exists", "file_hash_matches")
            and "path" not in params
            and scope.get("target")
        ):
            params["path"] = str(scope["target"])
        if claim_type == "deployment_healthy" and "url" not in params:
            target = scope.get("target", "")
            if isinstance(target, str) and target.startswith(("http://", "https://")):
                params["url"] = target
        self._validate_claim_inputs(claim_type, params, scope, base_root)
        builtin = self._run_validators(claim_type, params, base_root, strict=True)
        return {
            "claim_id": claim_id,
            "claim_type": claim_type,
            "subject": payload["subject"],
            "requested_assertion": payload["requested_assertion"],
            "scope": payload.get("scope", {}),
            "parameters": params,
            "max_evidence_age_seconds": payload.get(
                "max_evidence_age_seconds", _default_max_age(claim_type)
            ),
            "evidence": payload.get("evidence", []),
            "hook_mode": False,
            "store_integrity_errors": [],
            "base_root": base_root,
            "builtin_items": builtin,
            "now": now,
        }

    def _scope_root(self, scope: dict[str, Any]) -> Path:
        raw = scope.get("root")
        if raw is None:
            return self.root
        if not isinstance(raw, str) or not raw or "\x00" in raw or len(raw) > 512:
            raise ClaimInputError("scope.root is invalid")
        candidate = Path(raw)
        joined = os.fspath(candidate) if candidate.is_absolute() else os.path.join(self.root, raw)
        resolved = os.path.realpath(joined)
        root_text = os.fspath(self.root)
        try:
            inside = os.path.commonpath([root_text, resolved]) == root_text
        except ValueError:
            inside = False
        if not inside:
            raise ClaimInputError("scope.root must be inside the allowed project root")
        if not os.path.isdir(resolved):
            raise ClaimInputError("scope.root must be an existing directory")
        return Path(resolved)

    def _target_path(self, claim_type: str, params: dict[str, Any], scope: dict[str, Any]) -> str | None:
        if claim_type in ("file_exists", "file_hash_matches"):
            raw = params.get("path", scope.get("target"))
            if not isinstance(raw, str) or not raw:
                raise ClaimInputError(f"{claim_type} requires parameters.path or scope.target")
            return raw
        return None

    def _validate_claim_inputs(
        self, claim_type: str, params: dict[str, Any], scope: dict[str, Any], base_root: Path
    ) -> None:
        path = self._target_path(claim_type, params, scope)
        if path is not None:
            try:
                resolve_path(base_root, path)
            except ValidatorError as exc:
                raise ClaimInputError(f"invalid path: {exc}") from exc
        if claim_type == "deployment_healthy":
            url = params.get("url") or scope.get("target")
            if (
                not isinstance(url, str)
                or not url.startswith(("http://", "https://"))
                or "@" in url
                or len(url) > 2048
                or any(ch.isspace() for ch in url)
            ):
                raise ClaimInputError(
                    "deployment_healthy requires parameters.url or scope.target with an http(s) URL "
                    "that contains no credentials"
                )
            if scope.get("target") and not params.get("url"):
                # The scope target was validated above and copied into params.url by
                # _prepare_claim; nothing else to do here.
                pass
        if claim_type in ("git_commit_exists", "git_changes_committed", "git_changes_pushed"):
            repo = params.get("repo", ".")
            try:
                resolve_path(base_root, repo)
            except ValidatorError as exc:
                raise ClaimInputError(f"invalid repo path: {exc}") from exc

    def _run_validators(
        self, claim_type: str, params: dict[str, Any], base_root: Path, *, strict: bool
    ) -> list[EvidenceItem]:
        items: list[dict[str, Any]] = []
        try:
            if claim_type in ("file_exists", "file_hash_matches"):
                path = params.get("path")
                if path is None:
                    if not strict:
                        return []
                    raise ValidatorError("missing path")
                items.append(
                    validate_filesystem(base_root, path, hash_file=(claim_type == "file_hash_matches"))
                )
            elif claim_type == "git_commit_exists":
                items.append(
                    validate_commit_exists(base_root, repo=params.get("repo", "."), commit=params["commit"])
                )
            elif claim_type == "git_changes_committed":
                items.append(
                    validate_repository_state(
                        base_root, repo=params.get("repo", "."), commit=params.get("commit")
                    )
                )
            elif claim_type == "git_changes_pushed":
                items.append(
                    validate_push_state(
                        base_root,
                        repo=params.get("repo", "."),
                        remote=params.get("remote", "origin"),
                        branch=params.get("branch"),
                    )
                )
                if os.environ.get("VERIFICATION_GATE_VERIFY_GIT_REMOTE") == "1":
                    from .validators.git import validate_remote_state

                    items.append(
                        validate_remote_state(
                            base_root,
                            repo=params.get("repo", "."),
                            remote=params.get("remote", "origin"),
                            branch=params.get("branch"),
                            timeout=5,
                        )
                    )
            elif claim_type == "release_published":
                registry = params.get("registry")
                release = params.get("release")
                if (
                    registry
                    and release
                    and os.environ.get("VERIFICATION_GATE_DISABLE_RELEASE_PROBE") != "1"
                ):
                    # A trusted collector's publication evidence takes precedence;
                    # probe only when no trusted record exists for this release.
                    recorded = [
                        r
                        for r in self.store.load().records
                        if r.get("type") == "publication"
                        and r.get("provenance") in TRUSTED_PROVENANCE
                        and str(r.get("details", {}).get("registry", "")).lower()
                        == str(registry).lower()
                        and str(r.get("details", {}).get("release", "")) == str(release)
                    ]
                    if not recorded:
                        # Read-only registry observation. The probe returns an
                        # observation, not a status; the engine decides below.
                        from .validators.release import ReleaseInputError, probe_release

                        try:
                            observed = probe_release(str(registry), str(release), timeout=5)
                        except (ReleaseInputError, OSError):
                            observed = None
                        if observed and observed.get("status") in ("published", "not_found"):
                            now_iso = isoformat_z(utcnow())
                            items.append(
                                {
                                    "evidence_id": "val_release_" + hashlib.sha256(
                                        f"{registry}|{release}|{observed.get('status')}|{now_iso}".encode()
                                    ).hexdigest()[:24],
                                    "type": "publication",
                                    "provenance": Provenance.INDEPENDENT_VALIDATOR.value,
                                    "details": {
                                        "registry": registry,
                                        "release": release,
                                        "status": observed.get("status"),
                                        "url": observed.get("url"),
                                        "method": observed.get("method"),
                                        "observed_by": "verification-gate.validators.release",
                                    },
                                    "observed_at": now_iso,
                                    "origin": "validator:release",
                                }
                            )
        except (ValidatorError, KeyError, OSError) as exc:
            if strict:
                raise ClaimInputError(f"validator rejected claim parameters: {exc}") from exc
            return []
        out = []
        for raw in items:
            out.append(
                EvidenceItem(
                    evidence_id=raw["evidence_id"],
                    type=raw["type"],
                    provenance=raw["provenance"],
                    details=raw["details"],
                    observed_at=parse_timestamp(raw["observed_at"]),
                    expires_at=None,
                    source="validator",
                    origin=raw.get("origin", "validator"),
                )
            )
        return out

    # ------------------------------------------------------------------- evaluation
    def _evaluate(self, claim: dict[str, Any]) -> dict[str, Any]:
        now: datetime = claim["now"]
        claim_type: str = claim["claim_type"]
        scope: dict[str, Any] = claim.get("scope", {})
        ignored: list[dict[str, Any]] = []
        unresolved: list[str] = []

        store_result = self.store.load()
        records = store_result.records
        store_ok = not store_result.errors
        if claim.get("store_integrity_errors"):
            store_ok = False

        trusted_store: list[dict[str, Any]] = []
        session_filter = scope.get("session_id")
        for entry in claim.get("evidence", []):
            if "evidence_ref" in entry:
                ref = entry["evidence_ref"]
                matches = [r for r in records if r.get("evidence_id") == ref] if store_ok else []
                if not matches:
                    unresolved.append(ref)
                    continue
                record = matches[-1]
                if record.get("type") in UNTRUSTED_EVIDENCE_TYPES:
                    ignored.append(
                        {
                            "kind": "recorded_" + str(record.get("type")),
                            "evidence_id": ref,
                            "reason": "agent assertions and conversation summaries are never evidence",
                        }
                    )
                    continue
                if record.get("provenance") not in TRUSTED_PROVENANCE:
                    ignored.append(
                        {
                            "kind": "provenance_" + str(record.get("provenance")),
                            "evidence_id": ref,
                            "reason": "provenance is not trusted (self-reported evidence does not count)",
                        }
                    )
                    continue
                if session_filter is not None and record.get("session_id") != session_filter:
                    ignored.append(
                        {
                            "kind": "scope_mismatch",
                            "evidence_id": ref,
                            "reason": "evidence was recorded for a different session",
                        }
                    )
                    continue
                trusted_store.append(record)
            else:
                etype = entry.get("type")
                if etype == "agent_assertion":
                    note = "agent assertion is not evidence and was ignored"
                elif etype == "context_summary":
                    note = "conversation summary is not evidence and was ignored"
                else:
                    note = "inline evidence is agent-reported, not independently observed; it was ignored"
                ignored.append({"kind": "inline_" + str(etype), "evidence_id": None, "reason": note})

        fresh: list[EvidenceItem] = []
        stale: list[EvidenceItem] = []
        age_limit = int(claim.get("max_evidence_age_seconds") or _default_max_age(claim_type))
        for record in trusted_store:
            try:
                observed = parse_timestamp(record["observed_at"])
                expires = parse_timestamp(record["expires_at"]) if record.get("expires_at") else None
            except (ValueError, KeyError):
                unresolved.append(str(record.get("evidence_id")))
                continue
            if observed > now + timedelta(seconds=FUTURE_SKEW_SECONDS):
                ignored.append(
                    {
                        "kind": "future_dated",
                        "evidence_id": record.get("evidence_id"),
                        "reason": "observation timestamp is in the future",
                    }
                )
                continue
            item = EvidenceItem(
                evidence_id=record["evidence_id"],
                type=record["type"],
                provenance=record["provenance"],
                details=record.get("details", {}),
                observed_at=observed,
                expires_at=expires,
                source="store",
                origin=record.get("origin", ""),
                session_id=record.get("session_id"),
                tool_use_id=record.get("tool_use_id"),
            )
            is_stale = (now - observed) > timedelta(seconds=age_limit) or (
                expires is not None and expires <= now
            )
            (stale if is_stale else fresh).append(item)

        builtins: list[EvidenceItem] = claim.get("builtin_items", [])
        fresh.extend(builtins)
        fresh.sort(key=lambda i: i.observed_at, reverse=True)
        stale.sort(key=lambda i: i.observed_at, reverse=True)

        outcome = self._evaluate_claim(claim, fresh, stale)

        contradicted = bool(outcome.contradicted_by) or any(
            v == "contradicted" for v in outcome.requirements.values()
        )
        if contradicted:
            status = Status.CONTRADICTED
        elif outcome.requirements and all(v == "satisfied" for v in outcome.requirements.values()):
            status = Status.VERIFIED
        elif any(v in ("satisfied", "incomplete") for v in outcome.requirements.values()):
            status = Status.PARTIAL
        elif any(v == "stale" for v in outcome.requirements.values()):
            status = Status.STALE
        else:
            status = Status.UNVERIFIED

        missing = [
            name for name, state in outcome.requirements.items() if state in ("missing", "incomplete", "stale")
        ]
        reason = outcome.reason
        if not store_ok and store_result.errors and status != Status.VERIFIED:
            reason = reason + " Evidence store integrity check failed; recorded evidence was not trusted."
        if unresolved:
            reason = reason + " Some referenced evidence could not be resolved and was not counted."
        if ignored:
            reason = reason + " Agent-reported or inline evidence was ignored."

        considered = [
            {
                "evidence_id": item.evidence_id,
                "type": item.type,
                "provenance": item.provenance,
                "observed_at": isoformat_z(item.observed_at),
                "source": item.source,
            }
            for item in fresh[:100]
        ]
        supported = status is Status.VERIFIED
        assessment: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "engine_version": ENGINE_VERSION,
            "claim_id": claim["claim_id"],
            "claim_type": claim_type,
            "subject": claim["subject"],
            "requested_assertion": claim["requested_assertion"],
            "status": status.value,
            "supported": supported,
            "allowed_to_claim": supported,
            "reason": reason[:4000],
            "missing_evidence": missing,
            "stale_evidence": outcome.stale_ids,
            "contradicted_by": outcome.contradicted_by,
            "unresolved_evidence": unresolved,
            "ignored_evidence": ignored[:50],
            "requirements": outcome.requirements,
            "evidence_considered": considered,
            "evaluated_at": isoformat_z(now),
            "validated_until": isoformat_z(now + timedelta(seconds=age_limit)),
        }
        return assessment

    # --------------------------------------------------------------- claim evaluators
    def _evaluate_claim(
        self, claim: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        ct = claim["claim_type"]
        params = claim.get("parameters", {})
        scope = claim.get("scope", {})
        hook_mode = bool(claim.get("hook_mode"))
        if ct == "command_succeeded":
            return self._eval_command(params, fresh, stale)
        if ct == "tests_passed":
            return self._eval_tests(params, fresh, stale)
        if ct == "file_exists":
            return self._eval_file_exists(self._claim_path(params, scope), fresh, stale)
        if ct == "file_hash_matches":
            return self._eval_file_hash(self._claim_path(params, scope), params["sha256"], fresh, stale)
        if ct == "git_commit_exists":
            return self._eval_git_commit(params, fresh, stale)
        if ct == "git_changes_committed":
            return self._eval_git_committed(params, fresh, stale)
        if ct == "git_changes_pushed":
            return self._eval_git_pushed(params, fresh, stale)
        if ct == "http_endpoint_ok":
            return self._eval_http(params.get("url"), fresh, stale)
        if ct == "deployment_healthy":
            url = params.get("url") or scope.get("target")
            if hook_mode and params.get("url") is None:
                url = None
            return self._eval_deployment(params, url, fresh, stale)
        if ct == "release_published":
            return self._eval_release(params, fresh, stale)
        return _outcome({}, f"Unsupported claim type: {ct}")

    @staticmethod
    def _claim_path(params: dict[str, Any], scope: dict[str, Any]) -> str:
        return str(params.get("path", scope.get("target")))

    @staticmethod
    def _cmd_matches(details: dict[str, Any], command: str | None) -> bool:
        if command is None:
            return True
        return _norm(details.get("command")) == _norm(command)

    @staticmethod
    def _latest_group(items: list[EvidenceItem]) -> list[EvidenceItem]:
        if not items:
            return []
        newest = max(i.observed_at for i in items)
        return [i for i in items if i.observed_at == newest]

    def _eval_command(
        self, params: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        wanted = params.get("command")
        rel = [
            i for i in fresh if i.type in ("process", "test_run") and self._cmd_matches(i.details, wanted)
        ]
        rel_stale = [
            i for i in stale if i.type in ("process", "test_run") and self._cmd_matches(i.details, wanted)
        ]
        if not rel:
            return _no_fresh(["process_completed", "exit_code_zero"], rel_stale, "process")
        group = self._latest_group(rel)

        def negative(it: EvidenceItem) -> bool:
            d = it.details
            exit_code = d.get("exit_code")
            return d.get("completion") in _BAD_COMPLETION or (_is_int(exit_code) and exit_code != 0)

        def complete(it: EvidenceItem) -> bool:
            d = it.details
            return (
                d.get("completion") == "completed"
                and _is_int(d.get("exit_code"))
                and d.get("exit_code") == 0
                and not d.get("background")
            )

        bad = [i for i in group if negative(i)]
        if bad:
            it = bad[0]
            d = it.details
            detail = f"completion={d.get('completion')}, exit_code={d.get('exit_code')}"
            return _outcome(
                {"process_completed": "contradicted", "exit_code_zero": "contradicted"},
                f"The most recent process evidence ({it.evidence_id}) does not show success: {detail}.",
                contradicted_by=[i.evidence_id for i in bad],
            )
        good = [i for i in group if complete(i)]
        if good:
            it = good[0]
            return _outcome(
                {"process_completed": "satisfied", "exit_code_zero": "satisfied"},
                f"Process evidence {it.evidence_id} records a completed command with exit code 0.",
            )
        it = group[0]
        d = it.details
        completion = d.get("completion")
        if completion == "completed" and d.get("exit_code") is None:
            return _outcome(
                {"process_completed": "satisfied", "exit_code_zero": "incomplete"},
                f"Process {it.evidence_id} completed, but its final exit status was not observed.",
            )
        return _outcome(
            {"process_completed": "incomplete", "exit_code_zero": "incomplete"},
            f"Process {it.evidence_id} was observed but completion and exit status are not established yet.",
        )

    def _eval_tests(
        self, params: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        wanted = params.get("command")
        rel = [i for i in fresh if i.type == "test_run" and self._cmd_matches(i.details, wanted)]
        rel_stale = [i for i in stale if i.type == "test_run" and self._cmd_matches(i.details, wanted)]
        reqs = ["test_run_completed", "zero_exit_code", "all_tests_passed_with_complete_counts"]
        if not rel:
            return _no_fresh(reqs, rel_stale, "test-run")
        group = self._latest_group(rel)

        def negative(it: EvidenceItem) -> str | None:
            d = it.details
            if d.get("completion") in _BAD_COMPLETION:
                return f"test process did not complete successfully (completion={d.get('completion')})"
            if _is_int(d.get("exit_code")) and d.get("exit_code") != 0:
                return f"test process exited with code {d.get('exit_code')}"
            if _is_int(d.get("failed")) and d.get("failed", 0) > 0:
                return f"{d.get('failed')} test(s) failed"
            if _is_int(d.get("incomplete")) and d.get("incomplete", 0) > 0:
                return f"{d.get('incomplete')} test(s) did not complete"
            if d.get("collected") == 0 and d.get("completion") == "completed":
                return "no tests were collected"
            return None

        for it in group:
            neg = negative(it)
            if neg:
                bad_ids = [i.evidence_id for i in group if negative(i)]
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"The most recent test-run evidence ({it.evidence_id}) shows failure: {neg}.",
                    contradicted_by=bad_ids,
                )
        it = group[0]
        # prefer an item with complete counts if tied at the same timestamp
        for candidate in group:
            if candidate.details.get("report_complete") is True:
                it = candidate
                break
        d = it.details
        completed = d.get("completion") == "completed"
        exit_zero = _is_int(d.get("exit_code")) and d.get("exit_code") == 0
        counts = [d.get(k) for k in ("collected", "passed", "failed", "skipped", "incomplete")]
        all_counts = all(
            isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in counts
        )
        if completed and exit_zero:
            if not all_counts:
                return _outcome(
                    {
                        "test_run_completed": "satisfied",
                        "zero_exit_code": "satisfied",
                        "all_tests_passed_with_complete_counts": "missing",
                    },
                    f"Test run {it.evidence_id} completed with exit code 0, but complete test counts "
                    "were not observed, so passing every test is not established.",
                )
            collected, passed, failed, skipped, incomplete = (
                int(v) for v in counts if v is not None
            )
            consistent = passed + failed + skipped + incomplete == collected and collected > 0
            if d.get("report_complete") is True and consistent:
                if passed == 0 or skipped > 0:
                    skipped_detail = (
                        "no tests passed (all collected tests were skipped or otherwise not run)"
                        if passed == 0
                        else f"{skipped} test(s) were skipped, so not every test passed"
                    )
                    return _outcome(
                        {
                            "test_run_completed": "satisfied",
                            "zero_exit_code": "satisfied",
                            "all_tests_passed_with_complete_counts": "incomplete",
                        },
                        f"Test run {it.evidence_id} completed with exit code 0, but {skipped_detail}.",
                    )
                return _outcome(
                    {r: "satisfied" for r in reqs},
                    f"Test run {it.evidence_id} completed with exit code 0: {passed} passed, "
                    f"{failed} failed, {skipped} skipped, {collected} collected.",
                )
            detail = (
                "the test report was not marked complete"
                if d.get("report_complete") is not True
                else f"test counts are inconsistent (sum={passed + failed + skipped + incomplete}, collected={collected})"
            )
            return _outcome(
                {
                    "test_run_completed": "satisfied",
                    "zero_exit_code": "satisfied",
                    "all_tests_passed_with_complete_counts": "incomplete",
                },
                f"Test run {it.evidence_id} exited 0, but {detail}; a partial report cannot confirm all tests passed.",
            )
        if completed and d.get("exit_code") is None:
            return _outcome(
                {
                    "test_run_completed": "satisfied",
                    "zero_exit_code": "incomplete",
                    "all_tests_passed_with_complete_counts": "incomplete" if all_counts else "missing",
                },
                f"Test run {it.evidence_id} is marked completed, but its exit status was not observed.",
            )
        return _outcome(
            {r: "incomplete" for r in reqs},
            f"Test run {it.evidence_id} started or is incomplete; completion, exit status and test "
            "counts are not yet established.",
        )

    @staticmethod
    def _path_matches(item: EvidenceItem, path: str) -> bool:
        if item.type != "filesystem":
            return False
        candidate = item.details.get("path")
        return isinstance(candidate, str) and _norm_path(candidate) == _norm_path(path)

    def _eval_file_exists(
        self, path: str, fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["path_exists", "regular_file"]
        rel = [i for i in fresh if self._path_matches(i, path)]
        rel_stale = [i for i in stale if self._path_matches(i, path)]
        if not rel:
            return _no_fresh(reqs, rel_stale, "filesystem")
        group = self._latest_group(rel)
        it = group[0]
        d = it.details
        if d.get("exists") is False:
            return _outcome(
                {r: "contradicted" for r in reqs},
                f"Path '{path}' does not exist according to filesystem observation {it.evidence_id}.",
                contradicted_by=[it.evidence_id],
            )
        if d.get("exists") is True and d.get("entry_type") != "file":
            etype = d.get("entry_type")
            return _outcome(
                {r: "contradicted" for r in reqs},
                f"Path '{path}' is a {etype}, not a regular file (evidence {it.evidence_id}).",
                contradicted_by=[it.evidence_id],
            )
        if d.get("exists") is True and d.get("entry_type") == "file":
            return _outcome(
                {"path_exists": "satisfied", "regular_file": "satisfied"},
                f"Path '{path}' exists and is a regular file (evidence {it.evidence_id}).",
            )
        return _outcome(
            {"path_exists": "incomplete", "regular_file": "incomplete"},
            f"Filesystem observation {it.evidence_id} could not determine the state of '{path}'"
            + (f": {d.get('error')}." if d.get("error") else "."),
        )

    def _eval_file_hash(
        self, path: str, expected: str, fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["regular_file_exists", "sha256_matches"]
        expected = expected.lower()
        rel = [i for i in fresh if self._path_matches(i, path)]
        rel_stale = [i for i in stale if self._path_matches(i, path)]
        if not rel:
            return _no_fresh(reqs, rel_stale, "filesystem")
        group = self._latest_group(rel)
        for it in group:
            d = it.details
            if d.get("exists") is False:
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"Path '{path}' does not exist (evidence {it.evidence_id}).",
                    contradicted_by=[it.evidence_id],
                )
            if d.get("exists") is True and d.get("entry_type") != "file":
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"Path '{path}' is a {d.get('entry_type')}, not a regular file (evidence {it.evidence_id}).",
                    contradicted_by=[it.evidence_id],
                )
            sha = d.get("sha256")
            if isinstance(sha, str) and sha.lower() != expected:
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"SHA-256 mismatch: expected {expected}, observed {sha.lower()} for '{path}' "
                    f"(evidence {it.evidence_id}).",
                    contradicted_by=[it.evidence_id],
                )
        it = group[0]
        d = it.details
        if (
            d.get("exists") is True
            and d.get("entry_type") == "file"
            and isinstance(d.get("sha256"), str)
            and d["sha256"].lower() == expected
        ):
            return _outcome(
                {r: "satisfied" for r in reqs},
                f"File '{path}' exists and its SHA-256 matches the expected value (evidence {it.evidence_id}).",
            )
        if d.get("exists") is True and d.get("entry_type") == "file":
            return _outcome(
                {"regular_file_exists": "satisfied", "sha256_matches": "incomplete"},
                f"File '{path}' exists, but its content hash could not be computed"
                + (f" ({d.get('error')})." if d.get("error") else "."),
            )
        return _outcome(
            {r: "incomplete" for r in reqs},
            f"Filesystem observation {it.evidence_id} could not determine the state of '{path}'"
            + (f": {d.get('error')}." if d.get("error") else "."),
        )

    def _eval_git_commit(
        self, params: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        wanted = params["commit"].lower()
        reqs = ["commit_object_exists"]
        rel = [i for i in fresh if i.type == "git" and i.details.get("operation") == "commit_exists"]
        rel_stale = [i for i in stale if i.type == "git" and i.details.get("operation") == "commit_exists"]
        if not rel:
            return _no_fresh(reqs, rel_stale, "git commit")
        it = self._latest_group(rel)[0]
        d = it.details
        if d.get("error"):
            return _outcome({"commit_object_exists": "missing"}, f"Git commit could not be checked: {d['error']}.")
        if d.get("exists") is False:
            return _outcome(
                {"commit_object_exists": "contradicted"},
                f"Commit '{params['commit']}' does not exist in the repository (evidence {it.evidence_id}).",
                contradicted_by=[it.evidence_id],
            )
        sha = d.get("commit_sha") or ""
        if d.get("exists") is True and (sha.lower().startswith(wanted) or wanted.startswith(sha.lower())):
            return _outcome(
                {"commit_object_exists": "satisfied"},
                f"Commit {sha} exists in the repository (evidence {it.evidence_id}).",
            )
        return _outcome({"commit_object_exists": "incomplete"}, f"Git commit state is inconclusive (evidence {it.evidence_id}).")

    def _eval_git_committed(
        self, params: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["worktree_clean", "commit_exists_on_branch"]
        rel = [i for i in fresh if i.type == "git" and i.details.get("operation") == "repository_state"]
        rel_stale = [i for i in stale if i.type == "git" and i.details.get("operation") == "repository_state"]
        if not rel:
            return _no_fresh(reqs, rel_stale, "git repository-state")
        it = self._latest_group(rel)[0]
        d = it.details
        if d.get("is_repo") is not True:
            return _outcome({r: "missing" for r in reqs}, f"Repository state could not be verified: {d.get('error')}.")
        if d.get("error"):
            return _outcome({r: "missing" for r in reqs}, f"Git status could not be checked: {d.get('error')}.")
        staged = d.get("staged_count")
        unstaged = d.get("unstaged_count")
        untracked = d.get("untracked_count")
        if d.get("worktree_clean") is False:
            detail = f"staged={staged}, unstaged={unstaged}, untracked={untracked}"
            return _outcome(
                {r: "contradicted" for r in reqs},
                f"Working tree is not clean ({detail}); staged or modified changes are not committed "
                f"(evidence {it.evidence_id}).",
                contradicted_by=[it.evidence_id],
            )
        if d.get("worktree_clean") is not True:
            return _outcome({r: "incomplete" for r in reqs}, "Working tree cleanliness could not be determined.")
        requested = params.get("commit")
        if requested:
            if d.get("commit_exists") is False:
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"Commit '{requested}' does not exist in the repository (evidence {it.evidence_id}).",
                    contradicted_by=[it.evidence_id],
                )
            if d.get("commit_exists") is True and d.get("commit_on_branch") is False:
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"Commit '{requested}' exists but is not contained in the current branch "
                    f"(evidence {it.evidence_id}).",
                    contradicted_by=[it.evidence_id],
                )
            if d.get("commit_exists") is True and d.get("commit_on_branch") is True:
                return _outcome(
                    {"worktree_clean": "satisfied", "commit_exists_on_branch": "satisfied"},
                    f"Working tree is clean and commit {d.get('commit_sha')} is on the current branch "
                    f"(evidence {it.evidence_id}).",
                )
            return _outcome(
                {"worktree_clean": "satisfied", "commit_exists_on_branch": "incomplete"},
                f"Working tree is clean, but commit '{requested}' could not be verified on the current branch.",
            )
        if not d.get("head_sha"):
            return _outcome(
                {r: "contradicted" for r in reqs},
                f"The repository has no commits on the current branch (evidence {it.evidence_id}).",
                contradicted_by=[it.evidence_id],
            )
        return _outcome(
            {r: "satisfied" for r in reqs},
            f"Working tree is clean and current branch points at commit {str(d.get('head_sha'))[:12]} "
            f"(evidence {it.evidence_id}).",
        )

    def _eval_git_pushed(
        self, params: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["push_confirmed", "remote_tracking_matches_local"]
        remote = params.get("remote", "origin")
        branch = params.get("branch")

        def push_obs_relevant(items: list[EvidenceItem], observed_at_filter: bool = True) -> list[EvidenceItem]:
            out = []
            for i in items:
                d = i.details
                if i.type in ("process", "test_run") and d.get("command_kind") == "git_push":
                    if d.get("git_remote") not in (None, remote):
                        continue
                    if branch is not None and d.get("git_branch") not in (None, branch):
                        continue
                    out.append(i)
                elif i.type == "git" and d.get("operation") == "push":
                    if d.get("remote") not in (None, remote):
                        continue
                    if branch is not None and d.get("branch") not in (None, branch):
                        continue
                    out.append(i)
            return out

        push_obs = push_obs_relevant(fresh)
        state_items = [i for i in fresh if i.type == "git" and i.details.get("operation") == "push_state"]
        state_items = [i for i in state_items if i.details.get("remote") == remote]
        if branch is not None:
            state_items = [i for i in state_items if i.details.get("branch") == branch]
        remote_items = [
            i for i in fresh if i.type == "git" and i.details.get("operation") == "remote_state"
        ]
        remote_items = [i for i in remote_items if i.details.get("remote") == remote]
        if branch is not None:
            remote_items = [i for i in remote_items if i.details.get("branch") == branch]
        if remote_items:
            # Live, read-only remote observation takes precedence over the local
            # remote-tracking ref when explicitly enabled.
            state_items = []
        stale_rel = push_obs_relevant(stale) + [
            i
            for i in stale
            if i.type == "git"
            and i.details.get("operation") == "push_state"
            and i.details.get("remote") == remote
        ]
        if not push_obs and not state_items and not remote_items:
            return _no_fresh(reqs, stale_rel, "git push")

        contradicted_by: list[str] = []
        reasons: list[str] = []
        req_state: dict[str, str] = {"push_confirmed": "missing", "remote_tracking_matches_local": "missing"}

        # Validate the live remote observation when present, else the local tracking ref.
        if remote_items:
            rt = self._latest_group(remote_items)[0]
            rd = rt.details
            if rd.get("in_sync") is True and not rd.get("error"):
                req_state["remote_tracking_matches_local"] = "satisfied"
                reasons.append(f"Live remote branch matches local HEAD (evidence {rt.evidence_id}).")
            elif rd.get("in_sync") is False and not rd.get("error"):
                if rd.get("remote_exists") is False:
                    req_state["remote_tracking_matches_local"] = "missing"
                    reasons.append(
                        f"Live remote branch does not exist; push is unverified (evidence {rt.evidence_id})."
                    )
                else:
                    req_state["remote_tracking_matches_local"] = "contradicted"
                    contradicted_by.append(rt.evidence_id)
                    reasons.append(
                        f"Live remote branch differs from local HEAD (evidence {rt.evidence_id})."
                    )
            else:
                req_state["remote_tracking_matches_local"] = "missing"
                reasons.append(
                    f"Live remote state could not be checked (evidence {rt.evidence_id}, "
                    f"{rd.get('error') or 'unknown error'})."
                )
        elif state_items:
            st = self._latest_group(state_items)[0]
            sd = st.details
            if sd.get("in_sync") is False and not sd.get("error"):
                if sd.get("tracking_exists") is False:
                    # Absence of a local remote-tracking ref is missing evidence, not proof
                    # that the push failed.
                    req_state["remote_tracking_matches_local"] = "missing"
                    reasons.append(
                        f"No remote-tracking ref exists for {remote}/{sd.get('branch')}; "
                        f"remote state is unverified (evidence {st.evidence_id})."
                    )
                else:
                    req_state["remote_tracking_matches_local"] = "contradicted"
                    contradicted_by.append(st.evidence_id)
                    reasons.append(
                        f"Local branch {sd.get('branch')} is not in sync with the remote-tracking ref "
                        f"(evidence {st.evidence_id})."
                    )
            elif sd.get("in_sync") is True and not sd.get("error"):
                req_state["remote_tracking_matches_local"] = "satisfied"
            else:
                req_state["remote_tracking_matches_local"] = "missing"
        else:
            reasons.append("Remote-tracking state could not be checked.")

        if push_obs:
            group = self._latest_group(push_obs)

            def obs_bad(i: EvidenceItem) -> str | None:
                d = i.details
                if i.type == "git":
                    if d.get("push_status") in ("rejected", "failed", "not_pushed"):
                        return f"push status is {d.get('push_status')}"
                    return None
                if d.get("completion") in _BAD_COMPLETION:
                    return f"push process completion is {d.get('completion')}"
                exit_code = d.get("exit_code")
                if _is_int(exit_code) and exit_code != 0:
                    return f"push process exited with code {exit_code}"
                return None

            bad = [i for i in group if obs_bad(i)]
            if bad:
                req_state["push_confirmed"] = "contradicted"
                contradicted_by.extend(i.evidence_id for i in bad)
                reasons.append(f"Push evidence reports failure: {obs_bad(bad[0])} (evidence {bad[0].evidence_id}).")
            else:
                good = False
                for i in group:
                    d = i.details
                    if i.type == "git" and d.get("push_status") == "confirmed":
                        good = True
                    if (
                        i.type in ("process", "test_run")
                        and d.get("completion") == "completed"
                        and _is_int(d.get("exit_code"))
                        and d.get("exit_code") == 0
                        and not d.get("background")
                    ):
                        good = True
                if good:
                    req_state["push_confirmed"] = "satisfied"
                else:
                    req_state["push_confirmed"] = "incomplete"
                    reasons.append("A push operation was observed, but its completion is not yet confirmed.")

        if contradicted_by:
            return _outcome(
                {r: ("contradicted" if req_state[r] == "contradicted" else req_state[r]) for r in reqs},
                " ".join(reasons),
                contradicted_by=contradicted_by,
            )
        if all(v == "satisfied" for v in req_state.values()):
            return _outcome(
                req_state,
                f"Push to {remote}"
                + (f"/{branch}" if branch else "")
                + " is confirmed and the remote-tracking ref matches local HEAD.",
            )
        if all(v == "missing" for v in req_state.values()) and not push_obs:
            # No usable fresh push evidence (e.g., validator could not inspect a repository).
            return _outcome(
                req_state,
                " ".join(reasons) or "No trusted push evidence supports this claim.",
                stale=[],
            )
        return _outcome(req_state, " ".join(reasons) or "Push evidence is incomplete.")

    def _eval_http(
        self, url: str | None, fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["request_completed", "success_status_code", "response_complete"]

        def relevant(items: list[EvidenceItem]) -> list[EvidenceItem]:
            return [
                i
                for i in items
                if i.type == "http" and (url is None or _norm(i.details.get("url")) == _norm(url))
            ]

        rel = relevant(fresh)
        rel_stale = relevant(stale)
        if not rel:
            return _no_fresh(reqs, rel_stale, "HTTP")
        group = self._latest_group(rel)

        def neg_reason(it: EvidenceItem) -> str | None:
            d = it.details
            if d.get("completion") in _BAD_COMPLETION:
                err = d.get("error")
                return f"request did not complete ({d.get('completion')}" + (f": {err})" if err else ")")
            if d.get("request_completed") is False:
                return "request did not complete" + (f" ({d.get('error')})" if d.get("error") else "")
            code = d.get("status_code")
            if _is_int(code) and not _is_2xx(code):
                return f"HTTP status code was {code}, not 2xx"
            return None

        for it in group:
            neg = neg_reason(it)
            if neg:
                bad_ids = [i.evidence_id for i in group if neg_reason(i)]
                return _outcome(
                    {r: "contradicted" for r in reqs},
                    f"HTTP evidence {it.evidence_id} does not show a successful response: {neg}.",
                    contradicted_by=bad_ids,
                )
        it = group[0]
        d = it.details
        req_completed = d.get("request_completed")
        code = d.get("status_code")
        resp_complete = d.get("response_complete")
        state = {
            "request_completed": "satisfied" if req_completed is True else "incomplete",
            "success_status_code": "satisfied" if _is_2xx(code) else "incomplete",
            "response_complete": "satisfied" if resp_complete is True else "incomplete",
        }
        if req_completed is None and code is None and resp_complete is None:
            state = {r: "missing" for r in reqs}
            return _outcome(state, f"HTTP evidence {it.evidence_id} contains no usable observation.")
        if all(v == "satisfied" for v in state.values()):
            return _outcome(
                state,
                f"HTTP request completed with status {code} and a complete response (evidence {it.evidence_id}).",
            )
        return _outcome(
            state,
            f"HTTP observation {it.evidence_id} is incomplete: status={code}, "
            f"request_completed={req_completed}, response_complete={resp_complete}.",
        )

    def _eval_deployment(
        self, params: dict[str, Any], url: str | None, fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["deployment_completed", "health_check_passed"]
        deploy_command = params.get("deploy_command")
        environment = params.get("environment")

        def deploy_relevant(items: list[EvidenceItem]) -> list[EvidenceItem]:
            out = []
            for i in items:
                if i.type == "deployment":
                    if environment is not None and i.details.get("environment") != environment:
                        continue
                    out.append(i)
                elif i.type in ("process", "test_run"):
                    d = i.details
                    if deploy_command is not None:
                        if _norm(d.get("command")) != _norm(deploy_command):
                            continue
                    elif d.get("command_kind") != "deploy":
                        continue
                    if environment is not None and d.get("environment") != environment:
                        continue
                    out.append(i)
            return out

        deploy_rel = deploy_relevant(fresh)
        deploy_stale = deploy_relevant(stale)
        health_rel = [
            i for i in fresh if i.type == "http" and (url is None or _norm(i.details.get("url")) == _norm(url))
        ]
        health_stale = [
            i for i in stale if i.type == "http" and (url is None or _norm(i.details.get("url")) == _norm(url))
        ]

        contradicted_by: list[str] = []
        reasons: list[str] = []
        state: dict[str, str] = {}

        # Deployment leg
        if deploy_rel:
            group = self._latest_group(deploy_rel)

            def deploy_neg(it: EvidenceItem) -> str | None:
                d = it.details
                if it.type == "deployment":
                    if d.get("status") in _BAD_DEPLOY_STATUS:
                        return f"deployment status is {d.get('status')}"
                    return None
                if d.get("completion") in _BAD_COMPLETION:
                    return f"deployment command completion is {d.get('completion')}"
                exit_code = d.get("exit_code")
                if _is_int(exit_code) and exit_code != 0:
                    return f"deployment command exited with code {exit_code}"
                return None

            bad = [i for i in group if deploy_neg(i)]
            if bad:
                state["deployment_completed"] = "contradicted"
                contradicted_by.extend(i.evidence_id for i in bad)
                reasons.append(f"Deployment failed: {deploy_neg(bad[0])} (evidence {bad[0].evidence_id}).")
            else:
                ok = False
                for i in group:
                    d = i.details
                    if i.type == "deployment":
                        if d.get("status") in ("succeeded", "completed", "success", "deployed"):
                            ok = True
                    elif (
                        d.get("completion") == "completed"
                        and _is_int(d.get("exit_code"))
                        and d.get("exit_code") == 0
                        and not d.get("background")
                    ):
                        ok = True
                if ok:
                    state["deployment_completed"] = "satisfied"
                else:
                    state["deployment_completed"] = "incomplete"
                    reasons.append("Deployment was started, but completion was not confirmed.")
        else:
            state["deployment_completed"] = "stale" if deploy_stale else "missing"

        # Health leg
        if health_rel:
            group = self._latest_group(health_rel)
            for it in group:
                d = it.details
                neg = None
                if d.get("completion") in _BAD_COMPLETION:
                    neg = f"health check request did not complete ({d.get('completion')})"
                elif d.get("request_completed") is False:
                    neg = "health check request did not complete"
                elif _is_int(d.get("status_code")) and not _is_2xx(d.get("status_code")):
                    neg = f"health check returned HTTP {d.get('status_code')}"
                if neg:
                    state["health_check_passed"] = "contradicted"
                    contradicted_by.append(it.evidence_id)
                    reasons.append(f"{neg.capitalize()} (evidence {it.evidence_id}).")
                    break
            if state.get("health_check_passed") != "contradicted":
                it = self._latest_group(group)[0]
                d = it.details
                if (
                    d.get("request_completed") is True
                    and _is_2xx(d.get("status_code"))
                    and d.get("response_complete") is True
                ):
                    state["health_check_passed"] = "satisfied"
                else:
                    state["health_check_passed"] = "incomplete"
                    reasons.append(f"Health check evidence {it.evidence_id} is incomplete.")
        else:
            state["health_check_passed"] = "stale" if health_stale else "missing"

        if contradicted_by:
            return _outcome(
                {r: state[r] for r in reqs},
                " ".join(reasons),
                contradicted_by=contradicted_by,
            )
        if all(state[r] == "satisfied" for r in reqs):
            return _outcome(
                state,
                "Deployment completed and an independent HTTP health check returned a complete 2xx response.",
            )
        if state["deployment_completed"] == "satisfied" and state["health_check_passed"] != "satisfied":
            reasons.append(
                "Deployment execution is recorded, but no fresh successful health check confirms availability."
            )
        elif state["health_check_passed"] == "satisfied" and state["deployment_completed"] != "satisfied":
            reasons.append("A health check passed, but deployment completion is not established.")
        elif (
            state["deployment_completed"] in ("missing", "stale")
            and state["health_check_passed"] in ("missing", "stale")
            and not deploy_rel
            and not health_rel
        ):
            stale_all = deploy_stale + health_stale
            if stale_all:
                state = {r: "stale" for r in reqs}
                reasons = [
                    "Relevant deployment/health evidence exists but is stale; obtain fresh observations."
                ]
                return _outcome(state, " ".join(reasons), stale=stale_all)
            state = {r: "missing" for r in reqs}
            reasons = ["No trusted deployment or health-check evidence supports this claim."]
            return _outcome(state, " ".join(reasons))
        return _outcome(state, " ".join(reasons), stale=deploy_stale + health_stale if (
            not deploy_rel and not health_rel
        ) else [])

    def _eval_release(
        self, params: dict[str, Any], fresh: list[EvidenceItem], stale: list[EvidenceItem]
    ) -> EvalOutcome:
        reqs = ["publication_confirmed"]
        registry = params.get("registry")
        release = params.get("release")

        def relevant(items: list[EvidenceItem]) -> list[EvidenceItem]:
            out = []
            for i in items:
                if i.type != "publication":
                    continue
                d = i.details
                if registry and str(d.get("registry", "")).lower() != str(registry).lower():
                    continue
                if release and str(d.get("release", "")) != str(release):
                    continue
                out.append(i)
            return out

        rel = relevant(fresh)
        rel_stale = relevant(stale)
        if not rel:
            return _no_fresh(reqs, rel_stale, "publication")
        group = self._latest_group(rel)
        for it in group:
            if it.details.get("status") in _BAD_PUBLICATION:
                return _outcome(
                    {"publication_confirmed": "contradicted"},
                    f"Publication status is '{it.details.get('status')}', not published "
                    f"(evidence {it.evidence_id}).",
                    contradicted_by=[it.evidence_id],
                )
        for it in group:
            if it.details.get("status") in _OK_PUBLICATION:
                return _outcome(
                    {"publication_confirmed": "satisfied"},
                    f"Publication '{it.details.get('release') or it.details.get('name') or 'release'}' on "
                    f"{it.details.get('registry') or 'registry'} is confirmed ({it.details.get('status')}, "
                    f"evidence {it.evidence_id}).",
                )
        it = group[0]
        return _outcome(
            {"publication_confirmed": "incomplete"},
            f"Publication evidence {it.evidence_id} has no confirmed published status.",
        )
