"""Command-line interface for verification-gate.

Exit codes: 0 success / VERIFIED, 1 valid-but-negative or not found, 2 invalid
input or usage, 3 internal or store error. Machine-readable results go to stdout;
diagnostics go to stderr. Tracebacks are only shown when
``VERIFICATION_GATE_DEBUG=1``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .engine import ClaimInputError, VerificationEngine
from .evidence import EvidenceStore
from .models import ENGINE_VERSION, PACKAGE_NAME, SCHEMA_VERSION
from .probe import ProbeInputError, probe_http
from .schema import (
    MAX_PAYLOAD_BYTES,
    SCHEMAS,
    PayloadTooLarge,
    SchemaValidationError,
    dumps_schema,
    parse_json_bounded,
    validate_instance,
    write_schemas,
)

EXIT_OK = 0
EXIT_NEGATIVE = 1
EXIT_INPUT = 2
EXIT_INTERNAL = 3

_CLAIM_ID_RE = re.compile(r"^claim_[0-9a-f]{16,32}$")


class _CliInputError(Exception):
    """Invalid CLI input detected outside argparse."""


# --------------------------------------------------------------------- output


def _eprint(message: str) -> None:
    try:
        print(message, file=sys.stderr)
        sys.stderr.flush()
    except (BrokenPipeError, OSError):
        pass


def _emit_line(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _emit_json(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _safe_text(value: str, limit: int = 300) -> str:
    return " ".join(str(value).split())[:limit]


def _format_errors(errors: list[str]) -> str:
    return _safe_text("; ".join(errors[:5]), 600)


def _silence_stdout() -> None:
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())
        finally:
            os.close(devnull)
    except (OSError, ValueError):
        pass


def _report_internal(exc: BaseException) -> None:
    if os.environ.get("VERIFICATION_GATE_DEBUG") == "1":
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    detail = _safe_text(str(exc)) or type(exc).__name__
    _eprint(f"internal error: {detail}")


def _version_line() -> str:
    return f"{PACKAGE_NAME} {ENGINE_VERSION} (engine {ENGINE_VERSION}, schema {SCHEMA_VERSION})"


# ------------------------------------------------------------------ input helpers


def _read_payload(file_arg: str | None) -> bytes:
    """Read at most MAX_PAYLOAD_BYTES from a file or stdin, raising if larger."""
    if file_arg is None or file_arg == "-":
        buffer = getattr(sys.stdin, "buffer", None)
        if buffer is not None:
            data: bytes = buffer.read(MAX_PAYLOAD_BYTES + 1)
        else:  # pragma: no cover - text-only stdin
            data = sys.stdin.read(MAX_PAYLOAD_BYTES + 1).encode("utf-8", errors="replace")
    else:
        if file_arg == "":
            raise _CliInputError("input file path must not be empty")
        try:
            with open(file_arg, "rb") as handle:
                data = handle.read(MAX_PAYLOAD_BYTES + 1)
        except OSError as exc:
            reason = _safe_text(exc.strerror or str(exc), 200) or type(exc).__name__
            raise _CliInputError(f"cannot read input file: {reason}") from exc
    if len(data) > MAX_PAYLOAD_BYTES:
        raise PayloadTooLarge(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    return data


def _resolve_root(raw: str | None) -> Path:
    candidate = Path(raw).expanduser() if raw else Path.cwd()
    if not candidate.exists():
        raise _CliInputError("project root does not exist")
    if not candidate.is_dir():
        raise _CliInputError("project root is not a directory")
    return Path(os.path.realpath(os.fspath(candidate)))


def _resolve_state_dir(raw: str | None) -> Path | None:
    if raw is None:
        return None
    if raw == "":
        raise _CliInputError("state directory must not be empty")
    return Path(raw).expanduser()


def _check_session_id(session_id: str | None) -> str | None:
    if session_id is None:
        return None
    if not session_id or len(session_id) > 200:
        raise _CliInputError("--session-id must be 1-200 characters")
    return session_id


def _build_engine(args: argparse.Namespace) -> VerificationEngine:
    root = _resolve_root(getattr(args, "root", None))
    state_dir = _resolve_state_dir(getattr(args, "state_dir", None))
    store = EvidenceStore(state_dir=state_dir, project_root=root)
    return VerificationEngine(store, root=root)


# ---------------------------------------------------------------- command handlers


def _cmd_version(args: argparse.Namespace) -> int:
    _emit_line(_version_line())
    return EXIT_OK


def _cmd_schema(args: argparse.Namespace) -> int:
    names = ", ".join(SCHEMAS)
    if args.check is not None:
        if args.name is not None or args.list or args.output is not None:
            raise _CliInputError("--check cannot be combined with a schema name, --list or --output")
        if args.check == "":
            raise _CliInputError("--check DIR must not be empty")
        target = Path(args.check).expanduser()
        stale: list[str] = []
        missing: list[str] = []
        for name in SCHEMAS:
            path = target / f"{name}.schema.json"
            if not path.is_file():
                missing.append(os.fspath(path))
            elif path.read_text(encoding="utf-8") != dumps_schema(name):
                stale.append(os.fspath(path))
        if stale or missing:
            _emit_json({"ok": False, "stale": stale, "missing": missing})
            return EXIT_NEGATIVE
        _emit_json({"ok": True, "schemas": list(SCHEMAS)})
        return EXIT_OK
    if args.output is not None:
        if args.name is not None or args.list:
            raise _CliInputError("--output cannot be combined with a schema name or --list")
        if args.output == "":
            raise _CliInputError("--output DIR must not be empty")
        target = Path(args.output).expanduser()
        try:
            written = write_schemas(target)
        except OSError as exc:
            _eprint(f"failed to write schemas: {type(exc).__name__}: {_safe_text(exc.strerror or str(exc), 200)}")
            return EXIT_INTERNAL
        _emit_json({"written": [os.fspath(path) for path in written]})
        return EXIT_OK
    if args.list:
        if args.name is not None:
            raise _CliInputError("--list cannot be combined with a schema name")
        for name in SCHEMAS:
            _emit_line(name)
        return EXIT_OK
    if args.name is None:
        raise _CliInputError(f"schema name is required (choose from: {names})")
    if args.name not in SCHEMAS:
        raise _CliInputError(f"unknown schema: {_safe_text(args.name, 80)} (choose from: {names})")
    sys.stdout.write(dumps_schema(args.name))
    sys.stdout.flush()
    return EXIT_OK


def _cmd_validate(args: argparse.Namespace) -> int:
    name = args.schema

    def emit(result: dict[str, Any]) -> None:
        if not args.quiet:
            _emit_json(result)

    try:
        data = _read_payload(args.file)
        instance = parse_json_bounded(data)
        validate_instance(name, instance)
    except PayloadTooLarge as exc:
        emit({"valid": False, "schema": name, "errors": [str(exc)]})
        return EXIT_INPUT
    except SchemaValidationError as exc:
        emit({"valid": False, "schema": name, "errors": list(exc.errors)})
        return EXIT_INPUT
    emit({"valid": True, "schema": name})
    return EXIT_OK


def _cmd_claim(args: argparse.Namespace) -> int:
    try:
        data = _read_payload(args.file)
        payload = parse_json_bounded(data)
    except PayloadTooLarge as exc:
        _eprint(f"invalid claim submission: {_safe_text(str(exc))}")
        return EXIT_INPUT
    except SchemaValidationError as exc:
        _eprint(f"invalid claim submission: {_format_errors(list(exc.errors))}")
        return EXIT_INPUT
    engine = _build_engine(args)
    try:
        assessment = engine.submit_claim(payload)
    except SchemaValidationError as exc:
        _eprint(f"invalid claim submission: {_format_errors(list(exc.errors))}")
        return EXIT_INPUT
    except ClaimInputError as exc:
        _eprint(f"invalid claim submission: {_safe_text(str(exc))}")
        return EXIT_INPUT
    except PayloadTooLarge as exc:
        _eprint(f"invalid claim submission: {_safe_text(str(exc))}")
        return EXIT_INPUT
    _emit_json(assessment)
    return EXIT_OK if assessment.get("status") == "VERIFIED" else EXIT_NEGATIVE


def _cmd_inspect(args: argparse.Namespace) -> int:
    if not _CLAIM_ID_RE.fullmatch(args.claim_id):
        _eprint("invalid claim id: expected claim_ followed by 16-32 lowercase hex characters")
        return EXIT_INPUT
    engine = _build_engine(args)
    assessment = engine.get_claim(args.claim_id)
    if assessment is None:
        _eprint(f"claim not found: {args.claim_id}")
        return EXIT_NEGATIVE
    _emit_json(assessment)
    return EXIT_OK


def _cmd_evidence(args: argparse.Namespace) -> int:
    engine = _build_engine(args)
    if args.verify:
        if args.session_id is not None or args.limit != 20:
            raise _CliInputError("--verify cannot be combined with --limit or --session-id")
        errors = engine.store.integrity_errors()
        loaded = engine.store.load()
        _emit_json(
            {
                "ok": not errors,
                "project_id": engine.store.project_id,
                "records": len(loaded.records),
                "errors": errors,
            }
        )
        return EXIT_OK if not errors else EXIT_NEGATIVE
    session_id = _check_session_id(args.session_id)
    limit = max(1, min(int(args.limit), 100))
    evidence = engine.list_evidence(limit=limit, session_id=session_id)
    _emit_json({"project_id": engine.store.project_id, "evidence": evidence})
    return EXIT_OK


def _cmd_probe_http(args: argparse.Namespace) -> int:
    session_id = _check_session_id(args.session_id)
    root = _resolve_root(args.root)
    state_dir = _resolve_state_dir(args.state_dir)
    try:
        record = probe_http(
            args.url,
            timeout=args.timeout,
            root=root,
            state_dir=state_dir,
            session_id=session_id,
        )
    except ProbeInputError as exc:
        _eprint(f"invalid probe request: {_safe_text(str(exc))}")
        return EXIT_INPUT
    _emit_json(record)
    return EXIT_OK


def _cmd_hook_claude_code(args: argparse.Namespace) -> int:
    try:
        from .integrations.claude_code.adapter import run_hook
    except ImportError:
        _eprint("claude-code integration is not available in this installation")
        return EXIT_INPUT
    # Map CLI event names to official hook event names
    event_map = {
        "post-tool-use": "PostToolUse",
        "post-tool-use-failure": "PostToolUseFailure",
        "post-tool-batch": "PostToolBatch",
        "session-start": "SessionStart",
        "user-prompt-submit": "UserPromptSubmit",
        "task-completed": "TaskCompleted",
        "stop": "Stop",
        "subagent-stop": "SubagentStop",
        "pre-compact": "PreCompact",
        "post-compact": "PostCompact",
        "interrupt": "Interrupt",
        "stop-failure": "StopFailure",
        "cwd-changed": "CwdChanged",
        "directory-added": "DirectoryAdded",
        "worktree-create": "WorktreeCreate",
        "worktree-remove": "WorktreeRemove",
    }
    event = event_map.get(args.event, args.event)
    code = run_hook(args.mode, event=event)
    return code if isinstance(code, int) else EXIT_OK


def _bundled_plugin_dir() -> Path:
    from . import __file__ as pkg_file

    package_dir = Path(pkg_file).resolve().parent
    candidates = [package_dir / "plugin"] + [
        (parent / ".claude-plugin" / "..").resolve() for parent in package_dir.parents[:5]
    ]
    return next(
        (
            candidate
            for candidate in candidates
            if (candidate / ".claude-plugin" / "plugin.json").is_file()
        ),
        package_dir / "plugin",
    )


_POLICY_TEMPLATE = """# verification-gate project policy.
# Requirements in this file are *not* evidence: the engine still needs trusted
# evidence to satisfy them.

schema_version = "1.0"

[project]
name = "{name}"

[verification]
mode = "advisory"

[requirements]
max_evidence_age_seconds = 600
# Only required_claims and required_test_commands are materialized into task
# requirements in 0.3; other policy fields are validated metadata (see docs).
required_claims = [
  {{ claim_type = "tests_passed", params = {{ command = "pytest -q" }} }},
  {{ claim_type = "git_changes_committed", params = {{ repo = "." }} }},
]
"""


def _cmd_policy(args: argparse.Namespace) -> int:
    from .policy import PolicyError, load_policy, policy_fingerprint

    if args.policy_command == "init":
        target = Path(args.path).expanduser()
        if target.exists() and not args.force:
            _eprint(f"refusing to overwrite existing policy: {target}")
            return EXIT_INPUT
        target.parent.mkdir(parents=True, exist_ok=True)
        name = target.resolve().parent.name or "project"
        target.write_text(_POLICY_TEMPLATE.format(name=name), encoding="utf-8")
        _emit_json({"written": os.fspath(target)})
        return EXIT_OK
    if args.policy_command == "check":
        try:
            policy = load_policy(Path(args.path).expanduser())
        except (PolicyError, OSError) as exc:
            _eprint(f"invalid policy: {_safe_text(str(exc), 300)}")
            return EXIT_INPUT
        requirements_dict = policy.requirements.to_dict()
        materialized = ["required_claims", "required_test_commands", "max_evidence_age_seconds"]
        not_materialized = [
            field
            for field in (
                "protected_paths",
                "required_branch",
                "remote",
                "environments",
                "health_urls",
                "release_registries",
            )
            if requirements_dict.get(field) not in ([], None, "")
        ]
        _emit_json(
            {
                "ok": True,
                "fingerprint": policy_fingerprint(policy),
                "project": policy.project_name,
                "mode": policy.mode,
                "requirements": requirements_dict,
                "materialized_task_fields": materialized,
                "not_materialized_in_0_3": not_materialized,
                "note": (
                    "Task requirements materialize only required_claims and "
                    "required_test_commands (plus max_evidence_age_seconds); the listed "
                    "not_materialized_in_0_3 policy fields are validated but not enforced "
                    "by task evaluation in v0.3."
                ),
            }
        )
        return EXIT_OK
    _eprint("unknown policy command")
    return EXIT_INPUT


def _effective_task_policy(root: Path, policy_path: str | None) -> tuple[Any, str, str]:
    """Load --policy, else project verification-gate.toml, else an empty default."""
    from .policy import PolicyError, default_policy, load_policy, policy_fingerprint

    if policy_path:
        try:
            policy = load_policy(Path(policy_path).expanduser())
        except (PolicyError, OSError) as exc:
            raise _CliInputError(f"invalid policy: {_safe_text(str(exc), 300)}") from exc
        return policy, os.path.realpath(Path(policy_path).expanduser()), policy_fingerprint(policy)
    project_policy = root / "verification-gate.toml"
    if project_policy.is_file():
        try:
            policy = load_policy(project_policy)
        except (PolicyError, OSError) as exc:
            raise _CliInputError(f"project policy is invalid: {_safe_text(str(exc), 300)}") from exc
        return policy, os.fspath(project_policy), policy_fingerprint(policy)
    policy = default_policy()
    return policy, "default", policy_fingerprint(policy)


def _load_requirements_arg(args: argparse.Namespace) -> Any:
    inline = getattr(args, "requirements_json", None)
    file_arg = getattr(args, "requirements_file", None)
    if inline is not None and file_arg is not None:
        raise _CliInputError("use either --requirements-json or --requirements-file, not both")
    source: str | None = None
    raw: str | None = None
    if inline is not None:
        raw, source = inline, "--requirements-json"
    elif file_arg is not None:
        try:
            data = Path(file_arg).expanduser().read_bytes()
        except OSError as exc:
            raise _CliInputError(
                f"cannot read requirements file: {_safe_text(exc.strerror or str(exc), 200)}"
            ) from exc
        if len(data) > MAX_PAYLOAD_BYTES:
            raise _CliInputError(f"requirements file exceeds {MAX_PAYLOAD_BYTES} bytes")
        raw, source = data.decode("utf-8", errors="strict"), "--requirements-file"
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise _CliInputError(f"{source} is not valid JSON: {_safe_text(str(exc), 200)}") from exc


def _project_policy_for_evaluation(root: Path, policy_arg: str | None) -> tuple[Any, str]:
    """Load --policy when given, else the project verification-gate.toml if present.

    Returns (policy, source) where policy is None only when neither exists. Using the
    project file by default ensures a later policy edit is detected as policy_mismatch.
    """
    from .policy import PolicyError, default_policy, load_policy

    if policy_arg:
        target = Path(policy_arg).expanduser()
        try:
            return load_policy(target), os.path.realpath(target)
        except (PolicyError, OSError) as exc:
            raise _CliInputError(f"invalid policy: {_safe_text(str(exc), 300)}") from exc
    candidate = root / "verification-gate.toml"
    if candidate.is_file():
        try:
            return load_policy(candidate), os.fspath(candidate)
        except (PolicyError, OSError) as exc:
            raise _CliInputError(f"project policy is invalid: {_safe_text(str(exc), 300)}") from exc
    # Match MCP: no project policy means the shared default policy, so deleting a
    # previously-used policy file (or omitting an external --policy) is detected as
    # policy_mismatch instead of silently skipping the fingerprint check.
    return default_policy(), "default"


def _task_report_text(task: dict[str, Any], evaluation: dict[str, Any], policy_source: str) -> str:
    lines = [
        f"task: {task.get('task_id')}",
        f"task_status: {task.get('status')}",
        f"evaluation: {evaluation.get('status')}",
        f"policy_fingerprint: {evaluation.get('policy_fingerprint') or task.get('policy_fingerprint')}",
        f"policy_source: {policy_source}",
        f"created_at: {task.get('created_at')}",
        f"evaluated_at: {evaluation.get('evaluated_at')}",
        f"requirements: {evaluation.get('satisfied', 0)}/{evaluation.get('total', 0)} satisfied",
    ]
    for item in evaluation.get("requirements", []):
        lines.append(
            f"  - [{item.get('status')}] {item.get('requirement_id')} ({item.get('claim_type')}): "
            f"{item.get('reason', '')}"
        )
    refs = task.get("evidence_refs") or []
    lines.append(f"evidence_refs: {len(refs)}")
    for entry in refs:
        rid = entry.get("requirement_id") if isinstance(entry, dict) else None
        lines.append(f"  - {entry.get('evidence_ref')} (requirement={rid or 'task-wide'})")
    missing = evaluation.get("missing") or []
    lines.append(f"missing: {', '.join(str(m) for m in missing) if missing else 'none'}")
    return "\n".join(lines)


def _cmd_task(args: argparse.Namespace) -> int:
    from .tasks import TaskError, TaskStore

    root = _resolve_root(args.root)
    store = TaskStore(state_dir=_resolve_state_dir(args.state_dir), project_root=root)
    if args.task_command == "begin":
        policy, source, fingerprint = _effective_task_policy(root, args.policy)
        requirements = _load_requirements_arg(args)
        if requirements is None:
            source_set = policy.task_requirements
            if source_set.as_claim_requirements():
                requirements = source_set
            elif policy.requirements.as_claim_requirements():
                requirements = policy.requirements
            else:
                requirements = []
        try:
            created_task = store.begin_task(args.task_id, requirements, fingerprint)
        except TaskError as exc:
            _eprint(f"invalid task: {_safe_text(str(exc), 300)}")
            return EXIT_INPUT
        _emit_json(
            {
                "task": created_task,
                "policy_source": source,
                "policy_fingerprint": fingerprint,
                "requirement_count": len(created_task["requirements"]),
            }
        )
        return EXIT_OK
    if args.task_command == "add-evidence":
        engine = _build_engine(args)
        if engine.store.get(args.evidence_ref) is None:
            _eprint(f"evidence not found: {_safe_text(args.evidence_ref, 80)}")
            return EXIT_INPUT
        try:
            updated = store.add_evidence_ref(args.task_id, args.evidence_ref, args.requirement_id)
        except TaskError as exc:
            _eprint(f"invalid task evidence: {_safe_text(str(exc), 300)}")
            return EXIT_INPUT
        _emit_json({"task": updated, "evidence_ref": args.evidence_ref})
        return EXIT_OK
    if args.task_command == "complete":
        from .engine import VerificationEngine

        engine = VerificationEngine(
            store=EvidenceStore(state_dir=store.state_dir, project_root=root), root=root
        )
        policy, _source = _project_policy_for_evaluation(root, args.policy)
        try:
            evaluation = store.complete_task(args.task_id, engine, policy=policy)
        except Exception as exc:  # TaskNotCompleteError carries evaluation; TaskError is input
            from .tasks import TaskNotCompleteError

            if isinstance(exc, TaskNotCompleteError):
                _emit_json(exc.evaluation)
                _eprint(f"task not complete: {_safe_text(str(exc), 300)}")
                return EXIT_NEGATIVE
            if isinstance(exc, TaskError):
                _eprint(f"invalid task completion: {_safe_text(str(exc), 300)}")
                return EXIT_INPUT
            raise
        _emit_json(evaluation)
        return EXIT_OK
    if args.task_command == "report":
        from .engine import VerificationEngine

        try:
            report_task = store.get_task(args.task_id)
        except TaskError as exc:
            _eprint(f"invalid task: {_safe_text(str(exc), 300)}")
            return EXIT_INPUT
        if report_task is None:
            _eprint(f"task not found: {_safe_text(args.task_id, 80)}")
            return EXIT_NEGATIVE
        engine = VerificationEngine(
            store=EvidenceStore(state_dir=store.state_dir, project_root=root), root=root
        )
        policy, source = _project_policy_for_evaluation(root, args.policy)
        try:
            evaluation = store.evaluate_task(args.task_id, engine, policy=policy)
        except TaskError as exc:
            _eprint(_safe_text(str(exc), 300))
            return EXIT_INPUT
        if args.format == "json":
            _emit_json({"task": report_task, "evaluation": evaluation, "policy_source": source})
        else:
            _emit_line(_task_report_text(report_task, evaluation, source))
        return EXIT_OK if evaluation.get("status") == "complete" else EXIT_NEGATIVE
    if args.task_command == "list":
        _emit_json(
            {
                "tasks": [
                    {
                        "task_id": t.get("task_id"),
                        "status": t.get("status"),
                        "requirements": len(t.get("requirements", [])),
                        "updated_at": t.get("updated_at"),
                    }
                    for t in store.list_tasks()
                ],
                "summary": store.summary(),
            }
        )
        return EXIT_OK
    if args.task_command == "status":
        try:
            status_task = store.get_task(args.task_id)
        except TaskError as exc:
            _eprint(f"invalid task: {_safe_text(str(exc), 300)}")
            return EXIT_INPUT
        if status_task is None:
            _eprint(f"task not found: {_safe_text(args.task_id, 80)}")
            return EXIT_NEGATIVE
        _emit_json(status_task)
        return EXIT_OK
    if args.task_command == "evaluate":
        from .engine import VerificationEngine

        engine = VerificationEngine(
            store=EvidenceStore(state_dir=store.state_dir, project_root=root), root=root
        )
        policy, _source = _project_policy_for_evaluation(root, args.policy)
        try:
            evaluation = store.evaluate_task(args.task_id, engine, policy=policy)
        except TaskError as exc:
            _eprint(_safe_text(str(exc), 300))
            return EXIT_INPUT
        _emit_json(evaluation)
        return EXIT_OK if evaluation.get("status") == "complete" else EXIT_NEGATIVE
    _eprint("unknown task command")
    return EXIT_INPUT


def _cmd_health(args: argparse.Namespace) -> int:
    """Report verification/enforcement health without changing state."""
    from .locking import lock_backend

    mcp_importable = True
    try:
        from .mcp import server as _mcp_server  # noqa: F401  (import check only)
    except ModuleNotFoundError as exc:
        if exc.name == "mcp" or (exc.name or "").startswith("mcp."):
            mcp_importable = False
        else:
            raise

    root = _resolve_root(args.root)
    state_dir = _resolve_state_dir(args.state_dir)
    store = EvidenceStore(state_dir=state_dir, project_root=root)
    loaded = store.load()
    mode = os.environ.get("VERIFICATION_GATE_MODE", "advisory")
    if mode not in ("advisory", "strict", "disabled"):
        enforcement = "MISCONFIGURED"
    elif mode == "disabled":
        enforcement = "DISABLED"
    elif loaded.errors:
        enforcement = "DEGRADED"
    else:
        enforcement = "ACTIVE"
    plugin_dir = _bundled_plugin_dir()
    report = {
        "engine_version": ENGINE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "project_root": str(root),
        "state_dir": str(state_dir or store.state_dir),
        "project_id": store.project_id,
        "mode": mode,
        "enforcement": enforcement,
        "store": {
            "records": len(loaded.records),
            "integrity_errors": loaded.errors,
        },
        "lock_backend": lock_backend(),
        "plugin": {
            "bundled": plugin_dir.is_dir(),
            "manifest": (plugin_dir / ".claude-plugin" / "plugin.json").is_file(),
        },
        "mcp": {"importable": mcp_importable},
    }
    _emit_json(report)
    return EXIT_OK if enforcement in ("ACTIVE", "DISABLED") else EXIT_NEGATIVE


def _cmd_plugin(args: argparse.Namespace) -> int:
    """Print or inspect the bundled Claude Code plugin directory."""
    plugin_dir = _bundled_plugin_dir()
    if args.plugin_command == "path":
        if not (plugin_dir / ".claude-plugin" / "plugin.json").is_file():
            _eprint("bundled plugin directory is missing from this installation")
            return EXIT_INTERNAL
        _emit_line(str(plugin_dir))
        return EXIT_OK
    if args.plugin_command == "show":
        manifest = plugin_dir / ".claude-plugin" / "plugin.json"
        if not manifest.is_file():
            _eprint("bundled plugin manifest is missing from this installation")
            return EXIT_INTERNAL
        _emit_json(json.loads(manifest.read_text(encoding="utf-8")))
        return EXIT_OK
    _eprint("unknown plugin command")
    return EXIT_INPUT


def _cmd_mcp(args: argparse.Namespace) -> int:
    try:
        from .mcp.server import main as mcp_main
    except ModuleNotFoundError as exc:
        if exc.name == "mcp" or (exc.name or "").startswith("mcp."):
            _eprint(
                'the MCP server requires the optional "mcp" dependency; '
                'install it with: pip install "verification-gate[mcp]"'
            )
            return EXIT_INPUT
        raise
    mcp_main()
    return EXIT_OK


def _find_benchmark_runner() -> Path | None:
    env = os.environ.get("VERIFICATION_GATE_BENCHMARKS")
    if env:
        base = Path(env).expanduser()
        if base.is_file() and base.name == "runner.py":
            return base
        candidate = base / "runner.py"
        return candidate if candidate.is_file() else None
    starts = [Path.cwd(), Path(__file__).resolve().parent]
    seen: set[str] = set()
    for start in starts:
        current = start if start.is_dir() else start.parent
        while True:
            candidate = current / "benchmarks" / "runner.py"
            key = os.fspath(candidate)
            if key not in seen:
                seen.add(key)
                if candidate.is_file():
                    return candidate
            parent = current.parent
            if parent == current:
                break
            current = parent
    return None


def _cmd_benchmark(args: argparse.Namespace) -> int:
    runner = _find_benchmark_runner()
    if runner is None:
        _eprint(
            "benchmark runner not found (looked for benchmarks/runner.py; "
            "set VERIFICATION_GATE_BENCHMARKS to the benchmarks directory)"
        )
        return EXIT_INPUT
    command = [sys.executable, os.fspath(runner)]
    if args.format is not None:
        command += ["--format", args.format]
    if args.cases_dir is not None:
        command += ["--cases-dir", args.cases_dir]
    if args.output is not None:
        command += ["--output", args.output]
    if args.quiet:
        command.append("--quiet")
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        _eprint(f"failed to start benchmark runner: {type(exc).__name__}")
        return EXIT_INTERNAL
    return result.returncode if result.returncode >= 0 else EXIT_INTERNAL


# ------------------------------------------------------------------ parser


def _add_store_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--state-dir",
        metavar="PATH",
        help="Evidence store directory (default: $VERIFICATION_GATE_STATE_DIR or user state dir)",
    )
    parser.add_argument(
        "--root",
        metavar="PATH",
        help="Allowed project root (default: current directory)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verification-gate",
        description=(
            "Evidence-first verification for AI agent completion claims. The engine, not the "
            "caller, computes claim status from gate-recorded evidence."
        ),
        epilog=(
            "Exit codes: 0 success/VERIFIED, 1 valid-but-negative or not found, "
            "2 invalid input/usage, 3 internal/store error."
        ),
    )
    parser.add_argument("--version", action="version", version=_version_line())
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    p = subparsers.add_parser("version", help="Print version information")
    p.set_defaults(func=_cmd_version)

    p = subparsers.add_parser("schema", help="Print or export JSON Schemas")
    p.add_argument("name", nargs="?", help="Schema name (choose from: " + ", ".join(SCHEMAS) + ")")
    p.add_argument("--list", action="store_true", help="List available schema names, one per line")
    p.add_argument("--output", metavar="DIR", help="Write all schemas to DIR as <name>.schema.json")
    p.add_argument("--check", metavar="DIR", help="Verify DIR schemas match the engine (exit 1 if stale)")
    p.set_defaults(func=_cmd_schema)

    p = subparsers.add_parser(
        "validate",
        help="Validate JSON structure against a schema (does not evaluate claim status)",
    )
    p.add_argument(
        "file",
        nargs="?",
        help="JSON file to validate; omit or use '-' to read stdin (256 KiB limit)",
    )
    p.add_argument(
        "--schema",
        default="claim-submission",
        choices=list(SCHEMAS),
        help="Schema name (default: claim-submission)",
    )
    p.add_argument("--quiet", action="store_true", help="Suppress the stdout JSON result")
    p.set_defaults(func=_cmd_validate)

    p = subparsers.add_parser("claim", help="Submit a claim for engine verification")
    p.add_argument(
        "file",
        nargs="?",
        help="Claim submission JSON file; omit or use '-' to read stdin (256 KiB limit)",
    )
    _add_store_args(p)
    p.set_defaults(func=_cmd_claim)

    p = subparsers.add_parser("inspect", help="Show a stored claim assessment")
    p.add_argument("claim_id", help="Claim id (claim_ followed by 16-32 lowercase hex characters)")
    _add_store_args(p)
    p.set_defaults(func=_cmd_inspect)

    p = subparsers.add_parser("evidence", help="List recent recorded evidence summaries")
    p.add_argument("--limit", type=int, default=20, help="Maximum records, clamped to 1-100 (default: 20)")
    p.add_argument("--session-id", metavar="ID", help="Only show evidence recorded for this session")
    p.add_argument("--verify", action="store_true", help="Verify store integrity instead of listing")
    _add_store_args(p)
    p.set_defaults(func=_cmd_evidence)

    p = subparsers.add_parser("probe", help="Observe external state and record it as evidence")
    probe_sub = p.add_subparsers(dest="probe_target", metavar="TARGET", required=True)
    http_p = probe_sub.add_parser(
        "http",
        help="Perform a single HTTP GET and record the observation (redirects are not followed)",
    )
    http_p.add_argument("url", help="http:// or https:// URL (credentials in URLs are rejected)")
    http_p.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="Request timeout in seconds, 1-60 (default: 10)",
    )
    http_p.add_argument("--session-id", metavar="ID", help="Tag the evidence record with a session id")
    _add_store_args(http_p)
    http_p.set_defaults(func=_cmd_probe_http)

    p = subparsers.add_parser("hook", help="Run an agent integration hook")
    hook_sub = p.add_subparsers(dest="hook_target", metavar="TARGET", required=True)
    cc = hook_sub.add_parser("claude-code", help="Claude Code hook adapter")
    cc.add_argument(
        "--event",
        choices=(
            "post-tool-use",
            "post-tool-use-failure",
            "post-tool-batch",
            "session-start",
            "user-prompt-submit",
            "task-completed",
            "stop",
            "subagent-stop",
            "pre-compact",
            "post-compact",
            "interrupt",
            "stop-failure",
            "cwd-changed",
            "directory-added",
            "worktree-create",
            "worktree-remove",
        ),
        default="post-tool-use",
        help="Hook event to handle (default: post-tool-use)",
    )
    cc.add_argument(
        "--mode",
        choices=("advisory", "strict", "disabled"),
        default=os.environ.get("VERIFICATION_GATE_MODE", "advisory"),
        help="Hook mode (default: $VERIFICATION_GATE_MODE or advisory)",
    )
    cc.set_defaults(func=_cmd_hook_claude_code)

    p = subparsers.add_parser("policy", help="Initialize or validate a verification policy")
    policy_sub = p.add_subparsers(dest="policy_command", metavar="COMMAND", required=True)
    policy_init = policy_sub.add_parser("init", help="Write a starter verification-gate.toml")
    policy_init.add_argument("--path", default="verification-gate.toml", metavar="PATH")
    policy_init.add_argument("--force", action="store_true", help="Overwrite an existing file")
    policy_init.set_defaults(func=_cmd_policy)
    policy_check = policy_sub.add_parser("check", help="Validate a policy and print its fingerprint")
    policy_check.add_argument("--path", default="verification-gate.toml", metavar="PATH")
    policy_check.set_defaults(func=_cmd_policy)

    p = subparsers.add_parser("task", help="Manage and evaluate task-scoped verification requirements")
    task_sub = p.add_subparsers(dest="task_command", metavar="COMMAND", required=True)
    _add_store_args(task_sub.add_parser("list", help="List tasks in this project"))
    task_status = task_sub.add_parser("status", help="Show one task")
    task_status.add_argument("task_id")
    _add_store_args(task_status)
    task_begin = task_sub.add_parser("begin", help="Register a task with verification requirements")
    task_begin.add_argument("task_id")
    task_begin.add_argument("--requirements-json", metavar="JSON", help="Requirements as a JSON array/object")
    task_begin.add_argument("--requirements-file", metavar="PATH", help="JSON file of requirements")
    task_begin.add_argument("--policy", metavar="PATH", help="Policy file whose task/requirements to use")
    _add_store_args(task_begin)
    task_add = task_sub.add_parser("add-evidence", help="Attach recorded evidence to a task")
    task_add.add_argument("task_id")
    task_add.add_argument("evidence_ref", help="Recorded evidence id (ev_...)")
    task_add.add_argument("--requirement-id", metavar="ID", help="Requirement this evidence targets")
    _add_store_args(task_add)
    task_complete = task_sub.add_parser("complete", help="Complete a task only if all requirements are verified")
    task_complete.add_argument("task_id")
    task_complete.add_argument("--policy", metavar="PATH", help="Policy file to check fingerprint against")
    _add_store_args(task_complete)
    task_report = task_sub.add_parser("report", help="Evaluate a task and print a human or JSON report")
    task_report.add_argument("task_id")
    task_report.add_argument("--format", choices=("text", "json"), default="text")
    task_report.add_argument("--policy", metavar="PATH", help="Policy file to check fingerprint against")
    _add_store_args(task_report)
    task_eval = task_sub.add_parser("evaluate", help="Evaluate a task against its requirements")
    task_eval.add_argument("task_id")
    task_eval.add_argument("--policy", metavar="PATH", help="Policy file to check requirements against")
    _add_store_args(task_eval)
    for task_parser in task_sub.choices.values():
        task_parser.set_defaults(func=_cmd_task)

    p = subparsers.add_parser("health", help="Report verification/enforcement health")
    _add_store_args(p)
    p.set_defaults(func=_cmd_health)

    p = subparsers.add_parser("plugin", help="Inspect the bundled Claude Code plugin")
    plugin_sub = p.add_subparsers(dest="plugin_command", metavar="COMMAND", required=True)
    plugin_path = plugin_sub.add_parser("path", help="Print the bundled plugin directory")
    plugin_path.set_defaults(func=_cmd_plugin)
    plugin_show = plugin_sub.add_parser("show", help="Print the bundled plugin manifest")
    plugin_show.set_defaults(func=_cmd_plugin)

    p = subparsers.add_parser("mcp", help="Run the MCP stdio server (requires the optional 'mcp' extra)")
    p.set_defaults(func=_cmd_mcp)

    p = subparsers.add_parser("benchmark", help="Run the benchmark suite (delegates to benchmarks/runner.py)")
    p.add_argument("--format", choices=("text", "json"), help="Output format passed to the benchmark runner")
    p.add_argument("--cases-dir", metavar="PATH", help="Benchmark cases directory passed to the runner")
    p.add_argument("--output", metavar="PATH", help="Output file passed to the runner")
    p.add_argument("--quiet", action="store_true", help="Pass --quiet to the benchmark runner")
    p.set_defaults(func=_cmd_benchmark)

    return parser


def _dispatch(args: argparse.Namespace) -> int:
    handler = getattr(args, "func", None)
    if handler is None:
        raise _CliInputError("no command given")
    return int(handler(args))


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(ValueError, OSError):
                reconfigure(newline="\n")
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
        return _dispatch(args)
    except _CliInputError as exc:
        _eprint(f"error: {exc}")
        return EXIT_INPUT
    except BrokenPipeError:
        _silence_stdout()
        return EXIT_OK
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return EXIT_OK
        if isinstance(code, int):
            return code
        _eprint(str(code))
        return EXIT_INPUT
    except KeyboardInterrupt:
        _eprint("interrupted")
        return 130
    except Exception as exc:
        _report_internal(exc)
        return EXIT_INTERNAL


if __name__ == "__main__":
    raise SystemExit(main())
