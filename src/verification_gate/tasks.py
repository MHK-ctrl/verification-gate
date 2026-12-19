"""Task-scoped verification lifecycle.

A task records *what must be proven* separately from *what was observed*. Task
requirements are never inferred from evidence and evidence is never treated as a
requirement. Registration stores a policy fingerprint so a task evaluated against
a different policy is reported as ``policy_mismatch`` instead of silently passing.

The engine remains the only component that assigns evidence status. Each
requirement is evaluated by submitting a normal claim (claim type + parameters +
explicit evidence references) to :class:`verification_gate.engine.VerificationEngine`;
the task layer only maps engine statuses to requirement states.

Persistence lives in the project state directory (shared with the evidence store)
as one JSON file per task, file-locked with the portable helper in :mod:`verification_gate.locking`
and written atomically.
Task records contain requirement parameters and evidence IDs only; credential
shaped text is rejected rather than stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from .engine import ClaimInputError, VerificationEngine
from .evidence import default_state_dir, project_id_for, redact_secrets
from .locking import file_lock
from .models import SCHEMA_VERSION, canonical_json, isoformat_z, utcnow
from .policy import (
    ClaimRequirement,
    Policy,
    RequirementSet,
    fingerprint_is_valid,
    validate_claim_parameters,
)
from .policy import policy_fingerprint as _policy_fingerprint
from .schema import SchemaValidationError

TASK_SCHEMA_VERSION = "1.0"
TASK_STATUSES = ("open", "completed")
REQUIREMENT_STATUSES = (
    "satisfied",
    "incomplete",
    "missing",
    "stale",
    "contradicted",
    "invalid",
    "policy_mismatch",
)

_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_REQUIREMENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_EVIDENCE_REF = re.compile(r"^ev_[0-9a-f]{16,64}$")

_STATUS_MAP = {
    "VERIFIED": "satisfied",
    "PARTIAL": "incomplete",
    "UNVERIFIED": "missing",
    "STALE": "stale",
    "CONTRADICTED": "contradicted",
}


class TaskError(RuntimeError):
    """Raised for invalid task state, requirements, identifiers or storage."""


# Stable name for callers that group task-store failures; all task errors derive
# from TaskError, so catching either name catches every task failure.
TaskStoreError = TaskError


class TaskNotFoundError(TaskError):
    """Raised when a task id has no persisted record."""


class TaskExistsError(TaskError):
    """Raised when beginning a task id that already exists."""


class TaskNotCompleteError(TaskError):
    """Raised when completion is requested while requirements are unsatisfied."""

    def __init__(self, message: str, evaluation: dict[str, Any]):
        self.evaluation = evaluation
        super().__init__(message)


def _ensure_no_credentials(payload: Any, where: str) -> None:
    try:
        text = canonical_json(payload)
    except (TypeError, ValueError) as exc:
        raise TaskError(f"{where} is not JSON-serializable: {exc}") from exc
    if redact_secrets(text) != text:
        raise TaskError(f"{where} appears to contain credentials and will not be stored")


def _validate_task_id(task_id: Any) -> str:
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise TaskError("task_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
    return task_id


def _requirement_id_for(claim_type: str, parameters: dict[str, Any]) -> str:
    digest = hashlib.sha256(
        canonical_json({"claim_type": claim_type, "params": parameters}).encode("utf-8")
    ).hexdigest()
    return "req_" + digest[:16]


def _normalize_claim_requirement(
    raw: Any, *, default_max_age: int | None = None
) -> dict[str, Any]:
    claim_type: Any
    parameters: Any
    explicit_id: Any
    max_age: Any
    description: Any = None
    if isinstance(raw, ClaimRequirement):
        claim_type = raw.claim_type
        parameters = dict(raw.params)
        explicit_id = None
        max_age = default_max_age
    elif isinstance(raw, dict):
        entry = {str(key): value for key, value in raw.items()}
        unknown = sorted(
            set(entry)
            - {
                "claim_type",
                "parameters",
                "params",
                "requirement_id",
                "max_evidence_age_seconds",
                "description",
            }
        )
        if unknown:
            raise TaskError(f"task requirement: unknown key(s): {', '.join(unknown)}")
        if "params" in entry and "parameters" in entry:
            raise TaskError("task requirement: use either 'parameters' or 'params', not both")
        claim_type = entry.get("claim_type")
        parameters = entry.get("parameters", entry.get("params", {}))
        explicit_id = entry.get("requirement_id")
        max_age = entry.get("max_evidence_age_seconds", default_max_age)
        description = entry.get("description")
    else:
        raise TaskError("task requirement must be a ClaimRequirement or a mapping")
    if not isinstance(claim_type, str):
        raise TaskError("task requirement: claim_type is required")
    parameters = validate_claim_parameters(claim_type, parameters)
    if description is not None and (
        not isinstance(description, str) or len(description) > 500 or "\x00" in description
    ):
        raise TaskError("task requirement: description must be a string of at most 500 characters")
    if max_age is not None and (
        isinstance(max_age, bool) or not isinstance(max_age, int) or not (1 <= max_age <= 604800)
    ):
        raise TaskError(
            "task requirement: max_evidence_age_seconds must be an integer in [1, 604800]"
        )
    if explicit_id is None:
        requirement_id = _requirement_id_for(claim_type, parameters)
    elif isinstance(explicit_id, str) and _REQUIREMENT_ID.fullmatch(explicit_id):
        requirement_id = explicit_id
    else:
        raise TaskError("task requirement: requirement_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    record = {
        "requirement_id": requirement_id,
        "claim_type": claim_type,
        "params": parameters,
        "max_evidence_age_seconds": max_age,
        "description": description,
    }
    _ensure_no_credentials(record, "task requirement")
    return record


def _requirements_from_set(source: RequirementSet) -> list[dict[str, Any]]:
    default_max_age = source.max_evidence_age_seconds
    return [
        _normalize_claim_requirement(claim, default_max_age=default_max_age)
        for claim in source.as_claim_requirements()
    ]


def _coerce_requirements(source: Any) -> list[dict[str, Any]]:
    """Accept a RequirementSet, a requirements mapping, or an iterable of claims."""
    if isinstance(source, RequirementSet):
        return _requirements_from_set(source)
    if isinstance(source, dict):
        entry = {str(key): value for key, value in source.items()}
        unknown = sorted(set(entry) - {"required_claims", "required_test_commands", "max_evidence_age_seconds"})
        if unknown:
            raise TaskError(f"task requirements: unknown key(s): {', '.join(unknown)}")
        default_max_age = entry.get("max_evidence_age_seconds")
        if default_max_age is not None and (
            isinstance(default_max_age, bool)
            or not isinstance(default_max_age, int)
            or not (1 <= default_max_age <= 604800)
        ):
            raise TaskError("task requirements: max_evidence_age_seconds must be an integer in [1, 604800]")
        claims = entry.get("required_claims", [])
        commands = entry.get("required_test_commands", [])
        if not isinstance(claims, list) or not isinstance(commands, list):
            raise TaskError("task requirements: required_claims and required_test_commands must be arrays")
        result = [_normalize_claim_requirement(item, default_max_age=default_max_age) for item in claims]
        for command in commands:
            result.append(
                _normalize_claim_requirement(
                    {"claim_type": "tests_passed", "params": {"command": command}},
                    default_max_age=default_max_age,
                )
            )
        return result
    if isinstance(source, (list, tuple)) or (
        isinstance(source, Iterable) and not isinstance(source, (str, bytes))
    ):
        return [_normalize_claim_requirement(item) for item in source]
    raise TaskError("requirements must be a RequirementSet, mapping or iterable of claims")


def _merge_requirements(
    existing: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    merged = list(existing)
    by_id = {item["requirement_id"]: item for item in merged}
    for item in incoming:
        current = by_id.get(item["requirement_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(item):
                raise TaskError(
                    f"requirement_id {item['requirement_id']} already exists with different content"
                )
            continue
        merged.append(item)
        by_id[item["requirement_id"]] = item
    return merged


class TaskStore:
    """Per-project task records with file locking and atomic writes."""

    def __init__(
        self,
        state_dir: Path | None = None,
        project_root: Path | None = None,
        *,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.state_dir = Path(state_dir) if state_dir is not None else default_state_dir()
        self.project_root = Path(os.path.realpath(os.fspath(project_root or Path.cwd())))
        self.project_id = project_id_for(self.project_root)
        self.project_dir = self.state_dir / "projects" / self.project_id
        self.tasks_dir = self.project_dir / "tasks"
        self._clock = clock

    def _now(self) -> datetime:
        return self._clock()

    def _task_path(self, task_id: str) -> Path:
        return self.tasks_dir / f"{task_id}.json"

    @contextmanager
    def _locked(self, task_id: str) -> Iterator[None]:
        self.tasks_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.tasks_dir / f"{task_id}.lock"
        with open(lock_path, "a+b") as handle, file_lock(handle):
            yield

    def _read(self, task_id: str) -> dict[str, Any]:
        path = self._task_path(task_id)
        if not path.exists():
            raise TaskNotFoundError(f"task {task_id} does not exist")
        try:
            raw = path.read_text(encoding="utf-8")
            record = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise TaskError(f"task {task_id} is unreadable: {exc}") from exc
        if not isinstance(record, dict):
            raise TaskError(f"task {task_id} record is not an object")
        if record.get("schema_version") != TASK_SCHEMA_VERSION:
            raise TaskError(f"task {task_id} has an unsupported schema_version")
        if record.get("task_id") != task_id:
            raise TaskError(f"task {task_id} record has a mismatched task_id")
        if record.get("status") not in TASK_STATUSES:
            raise TaskError(f"task {task_id} record has an invalid status")
        if not isinstance(record.get("requirements"), list) or not isinstance(record.get("evidence_refs"), list):
            raise TaskError(f"task {task_id} record is missing requirements or evidence_refs")
        return record

    def _write(self, task_id: str, record: dict[str, Any]) -> None:
        self.tasks_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n"
        descriptor, temp_name = tempfile.mkstemp(dir=self.tasks_dir, prefix=f".{task_id}.", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_name, 0o600)
            os.replace(temp_name, self._task_path(task_id))
        except BaseException:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
            raise

    # ------------------------------------------------------------------ lifecycle
    def begin_task(
        self, task_id: str, requirements: Any, policy_fingerprint: str
    ) -> dict[str, Any]:
        """Create an open task with requirements and the policy it was scoped by."""
        task_id = _validate_task_id(task_id)
        if not fingerprint_is_valid(policy_fingerprint):
            raise TaskError("policy_fingerprint must be 64 lowercase hex characters")
        normalized = _merge_requirements([], _coerce_requirements(requirements))
        now = isoformat_z(self._now())
        with self._locked(task_id):
            if self._task_path(task_id).exists():
                raise TaskExistsError(f"task {task_id} already exists")
            record: dict[str, Any] = {
                "schema_version": TASK_SCHEMA_VERSION,
                "task_id": task_id,
                "status": "open",
                "policy_fingerprint": policy_fingerprint,
                "requirements": normalized,
                "evidence_refs": [],
                "created_at": now,
                "updated_at": now,
                "completed_at": None,
            }
            self._write(task_id, record)
        return record

    def register_requirements(self, task_id: str, requirements: Any) -> dict[str, Any]:
        """Add requirements to an open task; identical duplicates are idempotent."""
        task_id = _validate_task_id(task_id)
        incoming = _coerce_requirements(requirements)
        with self._locked(task_id):
            record = self._read(task_id)
            if record["status"] != "open":
                raise TaskError(f"task {task_id} is already completed")
            record["requirements"] = _merge_requirements(record["requirements"], incoming)
            record["updated_at"] = isoformat_z(self._now())
            self._write(task_id, record)
        return record

    def add_evidence_ref(
        self, task_id: str, evidence_ref: str, requirement_id: str | None = None
    ) -> dict[str, Any]:
        """Reference recorded evidence for the task, optionally scoped to a requirement."""
        task_id = _validate_task_id(task_id)
        if not isinstance(evidence_ref, str) or not _EVIDENCE_REF.fullmatch(evidence_ref):
            raise TaskError("evidence_ref must match ^ev_[0-9a-f]{16,64}$")
        if requirement_id is not None and not _REQUIREMENT_ID.fullmatch(str(requirement_id)):
            raise TaskError("requirement_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
        with self._locked(task_id):
            record = self._read(task_id)
            if record["status"] != "open":
                raise TaskError(f"task {task_id} is already completed")
            known = {item["requirement_id"] for item in record["requirements"]}
            if requirement_id is not None and requirement_id not in known:
                raise TaskError(f"task {task_id} has no requirement {requirement_id}")
            entry = {"evidence_ref": evidence_ref, "requirement_id": requirement_id}
            if entry not in record["evidence_refs"]:
                record["evidence_refs"].append(entry)
                record["updated_at"] = isoformat_z(self._now())
                self._write(task_id, record)
        return record

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        task_id = _validate_task_id(task_id)
        if not self._task_path(task_id).exists():
            return None
        with self._locked(task_id):
            return self._read(task_id)

    def list_tasks(self) -> list[dict[str, Any]]:
        if not self.tasks_dir.exists():
            return []
        tasks: list[dict[str, Any]] = []
        for path in sorted(self.tasks_dir.glob("*.json")):
            task_id = path.stem
            try:
                with self._locked(task_id):
                    tasks.append(self._read(task_id))
            except TaskError:
                continue
        return tasks

    def summary(self) -> dict[str, Any]:
        """Aggregate counts for reports; never includes requirement/evidence content."""
        tasks = self.list_tasks()
        updated = [str(task.get("updated_at")) for task in tasks if task.get("updated_at")]
        return {
            "total_tasks": len(tasks),
            "total_requirements": sum(len(task["requirements"]) for task in tasks),
            "latest_updated_at": max(updated) if updated else None,
        }

    # ------------------------------------------------------------------ evaluation
    def _refs_for(self, record: dict[str, Any], requirement_id: str) -> list[str]:
        scoped = [
            entry["evidence_ref"]
            for entry in record["evidence_refs"]
            if entry.get("requirement_id") == requirement_id
        ]
        if scoped:
            return list(dict.fromkeys(scoped))
        return list(
            dict.fromkeys(
                entry["evidence_ref"] for entry in record["evidence_refs"] if entry.get("requirement_id") is None
            )
        )

    def evaluate_task(
        self, task_id: str, engine: VerificationEngine, *, policy: Policy | None = None
    ) -> dict[str, Any]:
        """Evaluate every requirement against the engine and summarise the task."""
        task_id = _validate_task_id(task_id)
        record = self.get_task(task_id)
        if record is None:
            raise TaskNotFoundError(f"task {task_id} does not exist")
        stored_fingerprint = str(record["policy_fingerprint"])
        if policy is not None and _policy_fingerprint(policy) != stored_fingerprint:
            mismatch_results = [
                {
                    "requirement_id": item["requirement_id"],
                    "claim_type": item["claim_type"],
                    "params": item["params"],
                    "status": "policy_mismatch",
                    "assessment_status": None,
                    "claim_id": None,
                    "reason": "the supplied policy fingerprint differs from the one recorded at task start",
                }
                for item in record["requirements"]
            ]
            return {
                "task_id": task_id,
                "status": "policy_mismatch",
                "policy_fingerprint": stored_fingerprint,
                "requirements": mismatch_results,
                "total": len(mismatch_results),
                "satisfied": 0,
                "missing": [item["requirement_id"] for item in mismatch_results],
                "evaluated_at": isoformat_z(self._now()),
            }

        results: list[dict[str, Any]] = []
        for item in record["requirements"]:
            refs = self._refs_for(record, item["requirement_id"])
            payload: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "claim_type": item["claim_type"],
                "subject": f"task:{task_id}:{item['requirement_id']}",
                "requested_assertion": f"task requirement {item['requirement_id']} is satisfied",
                "parameters": dict(item["params"]),
                "evidence": [{"evidence_ref": ref} for ref in refs],
            }
            max_age = item.get("max_evidence_age_seconds")
            if isinstance(max_age, int):
                payload["max_evidence_age_seconds"] = max_age
            entry: dict[str, Any] = {
                "requirement_id": item["requirement_id"],
                "claim_type": item["claim_type"],
                "params": item["params"],
                "status": "invalid",
                "assessment_status": None,
                "claim_id": None,
                "reason": "",
            }
            try:
                assessment = engine.submit_claim(payload)
            except (ClaimInputError, SchemaValidationError, ValueError) as exc:
                entry["reason"] = f"requirement could not be evaluated: {exc}"[:600]
            else:
                status = str(assessment.get("status"))
                entry["status"] = _STATUS_MAP.get(status, "missing")
                entry["assessment_status"] = status
                entry["claim_id"] = assessment.get("claim_id")
                entry["reason"] = " ".join(str(assessment.get("reason", "")).split())[:600]
            results.append(entry)

        total = len(results)
        satisfied = sum(1 for item in results if item["status"] == "satisfied")
        status = "complete" if total > 0 and satisfied == total else "incomplete"
        return {
            "task_id": task_id,
            "status": status,
            "policy_fingerprint": stored_fingerprint,
            "requirements": results,
            "total": total,
            "satisfied": satisfied,
            "missing": [item["requirement_id"] for item in results if item["status"] != "satisfied"],
            "evaluated_at": isoformat_z(self._now()),
        }

    def complete_task(
        self, task_id: str, engine: VerificationEngine, *, policy: Policy | None = None
    ) -> dict[str, Any]:
        """Mark a task completed only when every requirement is satisfied."""
        task_id = _validate_task_id(task_id)
        existing = self.get_task(task_id)
        if existing is None:
            raise TaskNotFoundError(f"task {task_id} does not exist")
        if existing["status"] != "open":
            raise TaskError(f"task {task_id} is already completed")
        evaluation = self.evaluate_task(task_id, engine, policy=policy)
        if evaluation["status"] != "complete":
            raise TaskNotCompleteError(
                f"task {task_id} is not complete: {len(evaluation['missing'])} requirement(s) unsatisfied",
                evaluation,
            )
        completed_at = isoformat_z(self._now())
        with self._locked(task_id):
            record = self._read(task_id)
            if record["status"] != "open":
                raise TaskError(f"task {task_id} is already completed")
            record["status"] = "completed"
            record["completed_at"] = completed_at
            record["updated_at"] = completed_at
            self._write(task_id, record)
        evaluation["completed_at"] = completed_at
        return evaluation


def _store(state_dir: Path | None, project_root: Path | None) -> TaskStore:
    return TaskStore(state_dir=state_dir, project_root=project_root)


def begin_task(
    task_id: str,
    requirements: Any,
    policy_fingerprint: str,
    *,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Module-level convenience wrapper for :meth:`TaskStore.begin_task`."""
    return _store(state_dir, project_root).begin_task(task_id, requirements, policy_fingerprint)


def register_requirements(
    task_id: str,
    requirements: Any,
    *,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Module-level convenience wrapper for :meth:`TaskStore.register_requirements`."""
    return _store(state_dir, project_root).register_requirements(task_id, requirements)


def add_evidence_ref(
    task_id: str,
    evidence_ref: str,
    requirement_id: str | None = None,
    *,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Module-level convenience wrapper for :meth:`TaskStore.add_evidence_ref`."""
    return _store(state_dir, project_root).add_evidence_ref(task_id, evidence_ref, requirement_id)


def evaluate_task(
    task_id: str,
    engine: VerificationEngine,
    *,
    policy: Policy | None = None,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Module-level convenience wrapper for :meth:`TaskStore.evaluate_task`."""
    return _store(state_dir, project_root).evaluate_task(task_id, engine, policy=policy)


def complete_task(
    task_id: str,
    engine: VerificationEngine,
    *,
    policy: Policy | None = None,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Module-level convenience wrapper for :meth:`TaskStore.complete_task`."""
    return _store(state_dir, project_root).complete_task(task_id, engine, policy=policy)
