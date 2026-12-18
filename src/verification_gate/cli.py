"""Command-line interface for verification-gate.

Exit codes: 0 success / VERIFIED, 1 valid-but-negative or not found, 2 invalid
input or usage, 3 internal or store error. Machine-readable results go to stdout;
diagnostics go to stderr. Tracebacks are only shown when
``VERIFICATION_GATE_DEBUG=1``.
"""

from __future__ import annotations

import argparse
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
    session_id = _check_session_id(args.session_id)
    engine = _build_engine(args)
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
    code = run_hook(args.mode)
    return code if isinstance(code, int) else EXIT_OK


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
        "--mode",
        choices=("advisory", "strict", "disabled"),
        default="advisory",
        help="Hook mode (default: advisory)",
    )
    cc.set_defaults(func=_cmd_hook_claude_code)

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
