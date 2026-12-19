"""Task-scoped verification policy loader for ``verification-gate.toml``.

The policy is a small, strictly validated TOML document. It is *not* evidence and
never carries a verification status: it declares what a project or task must
prove before a completion claim is acceptable (required claims, test commands,
protected paths, branch/remote, environments, health URLs, release registries,
freshness bound and enforcement mode).

Unknown keys are rejected at every level so a typo cannot silently weaken a
policy. The policy fingerprint is the SHA-256 of the canonical JSON rendering of
the parsed policy; it is stable across formatting/ordering changes and changes
whenever any semantic value changes. Task state records the fingerprint, so a
policy edited after a task began can be detected (:mod:`verification_gate.tasks`).

Shape::

    schema_version = "1.0"

    [project]
    name = "verification-gate"
    root = "."

    [verification]
    mode = "advisory"            # advisory | strict

    [requirements]
    required_claims = [
      { claim_type = "tests_passed", params = { command = "pytest -q" } },
      { claim_type = "git_changes_pushed", params = { remote = "origin", branch = "main" } },
    ]
    required_test_commands = ["pytest -q"]
    protected_paths = ["src/**"]
    required_branch = "main"
    remote = "origin"
    environments = ["production"]
    health_urls = ["https://app.example.com/health"]
    release_registries = ["pypi"]
    max_evidence_age_seconds = 3600

    [task_requirements]
    required_claims = [
      { claim_type = "tests_passed", params = { command = "pytest -q" } },
    ]

There is no network access, no secret handling and no LLM in this module.
"""

from __future__ import annotations

import hashlib
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .models import CLAIM_TYPES, canonical_json
from .schema import PARAMETER_SCHEMAS

POLICY_SCHEMA_VERSION = "1.0"
DEFAULT_POLICY_FILENAME = "verification-gate.toml"
MODES = ("advisory", "strict")
MAX_POLICY_BYTES = 256 * 1024

_REF_NAME = re.compile(r"^(?!.*\.\.)(?!.*//)(?!.*/\.)[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_URL = re.compile(r"^https?://[^\s@]+$")
_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")


class PolicyError(ValueError):
    """Raised when a policy document is unreadable or fails validation."""


@dataclass(frozen=True)
class ClaimRequirement:
    """A claim type plus the parameters that an acceptable claim must carry."""

    claim_type: str
    params: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"claim_type": self.claim_type, "params": dict(self.params)}


@dataclass(frozen=True)
class RequirementSet:
    """One group of requirements (project-level or task-level)."""

    required_claims: tuple[ClaimRequirement, ...] = ()
    required_test_commands: tuple[str, ...] = ()
    protected_paths: tuple[str, ...] = ()
    required_branch: str | None = None
    remote: str | None = None
    environments: tuple[str, ...] = ()
    health_urls: tuple[str, ...] = ()
    release_registries: tuple[str, ...] = ()
    max_evidence_age_seconds: int | None = None

    @property
    def is_empty(self) -> bool:
        return not (
            self.required_claims
            or self.required_test_commands
            or self.protected_paths
            or self.required_branch
            or self.remote
            or self.environments
            or self.health_urls
            or self.release_registries
        )

    def as_claim_requirements(self) -> tuple[ClaimRequirement, ...]:
        """All claims implied by this requirement set.

        ``required_test_commands`` are materialised as ``tests_passed`` claims with
        the command bound, so the engine evaluates exactly that command. Explicit
        ``required_claims`` come first, in declaration order.
        """
        claims = list(self.required_claims)
        for command in self.required_test_commands:
            claims.append(ClaimRequirement(claim_type="tests_passed", params={"command": command}))
        return tuple(claims)

    def to_dict(self) -> dict[str, Any]:
        return {
            "required_claims": [claim.to_dict() for claim in self.required_claims],
            "required_test_commands": list(self.required_test_commands),
            "protected_paths": list(self.protected_paths),
            "required_branch": self.required_branch,
            "remote": self.remote,
            "environments": list(self.environments),
            "health_urls": list(self.health_urls),
            "release_registries": list(self.release_registries),
            "max_evidence_age_seconds": self.max_evidence_age_seconds,
        }


@dataclass(frozen=True)
class Policy:
    """A validated, immutable verification policy."""

    schema_version: str
    project_name: str
    project_root: str
    mode: str
    requirements: RequirementSet
    task_requirements: RequirementSet

    @property
    def is_strict(self) -> bool:
        return self.mode == "strict"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project": {"name": self.project_name, "root": self.project_root},
            "verification": {"mode": self.mode},
            "requirements": self.requirements.to_dict(),
            "task_requirements": self.task_requirements.to_dict(),
        }


def default_policy(project_name: str = "verification-gate") -> Policy:
    """Shared empty advisory policy used when a project has no verification-gate.toml."""
    return Policy(
        schema_version=POLICY_SCHEMA_VERSION,
        project_name=project_name,
        project_root=".",
        mode="advisory",
        requirements=RequirementSet(),
        task_requirements=RequirementSet(),
    )


def policy_fingerprint(policy: Policy) -> str:
    """SHA-256 of the canonical JSON rendering of ``policy`` (64 lowercase hex)."""
    return hashlib.sha256(canonical_json(policy.to_dict()).encode("utf-8")).hexdigest()


def _fail(message: str) -> PolicyError:
    return PolicyError(message)


def _reject_unknown(mapping: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise _fail(f"{where}: unknown key(s): {', '.join(unknown)}")


def _expect_table(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"{where} must be a table")
    return {str(key): item for key, item in value.items()}


def _expect_string(value: Any, where: str, *, max_length: int, min_length: int = 1) -> str:
    if not isinstance(value, str):
        raise _fail(f"{where} must be a string")
    if not (min_length <= len(value) <= max_length):
        raise _fail(f"{where} must be {min_length}..{max_length} characters")
    if "\x00" in value:
        raise _fail(f"{where} must not contain NUL")
    return value


def _expect_string_list(value: Any, where: str, *, max_items: int = 100) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _fail(f"{where} must be an array of strings")
    if len(value) > max_items:
        raise _fail(f"{where} has too many entries (max {max_items})")
    return tuple(_expect_string(item, f"{where}[{index}]", max_length=2048) for index, item in enumerate(value))


def _expect_int(value: Any, where: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(f"{where} must be an integer")
    if not (minimum <= value <= maximum):
        raise _fail(f"{where} must be between {minimum} and {maximum}")
    return value


def _expect_ref(value: Any, where: str) -> str:
    text = _expect_string(value, where, max_length=200)
    if not _REF_NAME.fullmatch(text):
        raise _fail(f"{where} is not a valid git ref name")
    return text


def _expect_relative_path(value: Any, where: str) -> str:
    text = _expect_string(value, where, max_length=1024)
    if text.startswith("/") or os.path.isabs(text):
        raise _fail(f"{where} must be a relative path")
    parts = text.replace("\\", "/").split("/")
    if any(part in ("..", "") for part in parts):
        raise _fail(f"{where} must not contain empty or '..' segments")
    return text


def validate_claim_parameters(claim_type: str, params: Any) -> dict[str, Any]:
    """Validate ``params`` for ``claim_type`` against the submission schema.

    Returns the params as a plain dict. Raises :class:`PolicyError` for unknown
    claim types, non-table params, unknown parameter keys or schema violations.
    """
    if claim_type not in CLAIM_TYPES:
        raise _fail(f"unknown claim_type: {claim_type}")
    if not isinstance(params, dict):
        raise _fail(f"parameters for {claim_type} must be a table")
    cfg: dict[str, Any] = {str(key): value for key, value in params.items()}
    schema = PARAMETER_SCHEMAS[claim_type]
    errors = sorted(Draft202012Validator(schema).iter_errors(cfg), key=lambda err: list(err.absolute_path))
    if errors:
        error = errors[0]
        location = "/".join(str(part) for part in error.absolute_path) or "<root>"
        raise _fail(f"invalid parameters for {claim_type} at {location}: {error.message}")
    return cfg


def _parse_claim_requirements(value: Any, where: str) -> tuple[ClaimRequirement, ...]:
    if not isinstance(value, list):
        raise _fail(f"{where} must be an array of tables")
    if len(value) > 100:
        raise _fail(f"{where} has too many entries (max 100)")
    claims: list[ClaimRequirement] = []
    for index, raw in enumerate(value):
        entry_where = f"{where}[{index}]"
        entry = _expect_table(raw, entry_where)
        _reject_unknown(entry, {"claim_type", "params"}, entry_where)
        if "claim_type" not in entry:
            raise _fail(f"{entry_where}: claim_type is required")
        claim_type = _expect_string(entry["claim_type"], f"{entry_where}.claim_type", max_length=60)
        params = validate_claim_parameters(claim_type, entry.get("params", {}))
        claims.append(ClaimRequirement(claim_type=claim_type, params=params))
    return tuple(claims)


def _parse_requirement_set(value: Any, where: str) -> RequirementSet:
    table = _expect_table(value, where)
    _reject_unknown(
        table,
        {
            "required_claims",
            "required_test_commands",
            "protected_paths",
            "required_branch",
            "remote",
            "environments",
            "health_urls",
            "release_registries",
            "max_evidence_age_seconds",
        },
        where,
    )
    required_branch = None if "required_branch" not in table else _expect_ref(
        table["required_branch"], f"{where}.required_branch"
    )
    remote = None if "remote" not in table else _expect_ref(table["remote"], f"{where}.remote")
    max_age = (
        None
        if "max_evidence_age_seconds" not in table
        else _expect_int(
            table["max_evidence_age_seconds"], f"{where}.max_evidence_age_seconds", minimum=1, maximum=604800
        )
    )
    health_urls = _expect_string_list(table.get("health_urls", []), f"{where}.health_urls")
    for index, url in enumerate(health_urls):
        if not _URL.match(url) or len(url) > 2048:
            raise _fail(f"{where}.health_urls[{index}] must be an http(s) URL without credentials")
    raw_protected = table.get("protected_paths", [])
    if not isinstance(raw_protected, list):
        raise _fail(f"{where}.protected_paths must be an array of strings")
    if len(raw_protected) > 100:
        raise _fail(f"{where}.protected_paths has too many entries (max 100)")
    protected_paths = tuple(
        _expect_relative_path(item, f"{where}.protected_paths[{index}]")
        for index, item in enumerate(raw_protected)
    )
    return RequirementSet(
        required_claims=_parse_claim_requirements(table.get("required_claims", []), f"{where}.required_claims"),
        required_test_commands=_expect_string_list(
            table.get("required_test_commands", []), f"{where}.required_test_commands"
        ),
        protected_paths=protected_paths,
        required_branch=required_branch,
        remote=remote,
        environments=_expect_string_list(table.get("environments", []), f"{where}.environments"),
        health_urls=health_urls,
        release_registries=_expect_string_list(table.get("release_registries", []), f"{where}.release_registries"),
        max_evidence_age_seconds=max_age,
    )


def parse_policy(data: dict[str, Any]) -> Policy:
    """Validate an already-parsed TOML mapping and return a :class:`Policy`."""
    if not isinstance(data, dict):
        raise _fail("policy root must be a table")
    root = {str(key): value for key, value in data.items()}
    _reject_unknown(
        root, {"schema_version", "project", "verification", "requirements", "task_requirements"}, "policy"
    )
    if "schema_version" not in root:
        raise _fail("policy: schema_version is required")
    schema_version = _expect_string(root["schema_version"], "policy.schema_version", max_length=20)
    if schema_version != POLICY_SCHEMA_VERSION:
        raise _fail(f"policy.schema_version must be {POLICY_SCHEMA_VERSION!r}")

    if "project" not in root:
        raise _fail("policy: [project] is required")
    project = _expect_table(root["project"], "policy.project")
    _reject_unknown(project, {"name", "root"}, "policy.project")
    if "name" not in project:
        raise _fail("policy.project: name is required")
    project_name = _expect_string(project["name"], "policy.project.name", max_length=200)
    project_root = (
        "."
        if "root" not in project
        else _expect_string(project["root"], "policy.project.root", max_length=512)
    )
    if "\x00" in project_root:
        raise _fail("policy.project.root must not contain NUL")

    mode = "advisory"
    if "verification" in root:
        verification = _expect_table(root["verification"], "policy.verification")
        _reject_unknown(verification, {"mode"}, "policy.verification")
        if "mode" not in verification:
            raise _fail("policy.verification: mode is required when the table is present")
        mode = _expect_string(verification["mode"], "policy.verification.mode", max_length=20)
        if mode not in MODES:
            raise _fail(f"policy.verification.mode must be one of: {', '.join(MODES)}")

    requirements = (
        RequirementSet()
        if "requirements" not in root
        else _parse_requirement_set(root["requirements"], "policy.requirements")
    )
    task_requirements = (
        RequirementSet()
        if "task_requirements" not in root
        else _parse_requirement_set(root["task_requirements"], "policy.task_requirements")
    )
    return Policy(
        schema_version=schema_version,
        project_name=project_name,
        project_root=project_root,
        mode=mode,
        requirements=requirements,
        task_requirements=task_requirements,
    )


def load_policy(path: str | os.PathLike[str]) -> Policy:
    """Read and strictly validate a ``verification-gate.toml`` file."""
    policy_path = Path(path).expanduser()
    try:
        data = policy_path.read_bytes()
    except OSError as exc:
        raise _fail(f"cannot read policy {policy_path}: {exc}") from exc
    if len(data) > MAX_POLICY_BYTES:
        raise _fail(f"policy exceeds {MAX_POLICY_BYTES} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _fail(f"policy is not valid UTF-8: {exc}") from exc
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise _fail(f"invalid TOML in {policy_path}: {exc}") from exc
    return parse_policy(parsed)


def fingerprint_is_valid(fingerprint: str) -> bool:
    """True when ``fingerprint`` has the expected 64 lowercase hex shape."""
    return isinstance(fingerprint, str) and bool(_FINGERPRINT.fullmatch(fingerprint))
