"""Deterministic command classification and test-output parsers for the Claude Code hooks.

Nothing here executes a command, touches the network or trusts agent prose:

* :func:`classify_command` only tokenises the Bash ``command`` string to decide the
  evidence ``command_kind`` (``test`` / ``git_push`` / ``git_commit`` / ``deploy`` /
  ``generic``), the test framework label and, for ``git push``, the remote/branch.
* :func:`parse_test_counts` extracts counts from captured test-runner output. Counts
  are never fabricated: when no recognised summary is present every count is ``None``
  and ``report_complete`` is ``False``. ``report_complete`` additionally requires that
  the output was not truncated and that parsed outcome counts add up to the reported
  total (when the runner prints one).
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from typing import Any

# --------------------------------------------------------------------------- commands

_CONTROL_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_GIT_GLOBAL_OPTS_WITH_VALUE = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
)
_GIT_PUSH_OPTS_WITH_VALUE = frozenset(
    {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
)


def split_command_segments(command: str) -> list[list[str]]:
    """Split a shell command into simple-command token lists (never executed)."""
    segments: list[list[str]] = []
    for raw in _CONTROL_SPLIT.split(command):
        raw = raw.strip()
        if not raw:
            continue
        try:
            tokens = shlex.split(raw, posix=True)
        except ValueError:
            tokens = raw.split()
        while tokens:
            tok = tokens[0]
            if _ENV_ASSIGN.match(tok):
                tokens = tokens[1:]
                continue
            if tok in ("sudo", "env", "time", "nohup", "command", "exec"):
                tokens = tokens[1:]
                continue
            if tok in ("npx", "bunx"):
                tokens = tokens[1:]
                while tokens and tokens[0].startswith("-"):
                    tokens = tokens[1:]
                continue
            if tok in ("npm", "pnpm", "yarn") and len(tokens) > 1 and tokens[1] in ("exec", "dlx"):
                tokens = tokens[2:]
                while tokens and tokens[0].startswith("-"):
                    tokens = tokens[1:]
                continue
            if tok in ("uv", "poetry", "pipenv") and len(tokens) > 1 and tokens[1] == "run":
                tokens = tokens[2:]
                continue
            if tok == "bundle" and len(tokens) > 1 and tokens[1] == "exec":
                tokens = tokens[2:]
                continue
            break
        if tokens:
            segments.append(tokens)
    return segments


def _exe_name(token: str) -> str:
    base = token.rsplit("/", 1)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _detect_test(tokens: list[str]) -> str | None:
    if not tokens:
        return None
    exe = _exe_name(tokens[0])
    args = [t.lower() for t in tokens[1:]]
    if exe == "pytest":
        return "pytest"
    if re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", exe) or exe == "py":
        if "-m" in args:
            idx = args.index("-m")
            if idx + 1 < len(args) and args[idx + 1] == "pytest":
                return "pytest"
        return None
    if exe in ("npm", "pnpm", "yarn", "bun"):
        if args:
            if args[0] in ("test", "t"):
                return f"{exe}-test"
            if len(args) > 1 and args[0] == "run" and args[1] == "test":
                return f"{exe}-test"
        return None
    if exe in ("jest", "vitest"):
        return exe
    if exe == "go" and args[:1] == ["test"]:
        return "go-test"
    if exe == "cargo" and args[:1] == ["test"]:
        return "cargo-test"
    if exe in ("dotnet", "dotnet.exe") and "test" in args[:2]:
        return "dotnet-test"
    if exe in ("mvn", "mvnw") and any(a == "test" or a.endswith(":test") for a in args):
        return "maven-test"
    if exe in ("gradle", "gradlew") and any(a == "test" or a.endswith(":test") for a in args):
        return "gradle-test"
    if exe == "rspec":
        return "rspec"
    if exe == "bats":
        return "bats"
    return None


def _git_subcommand(tokens: list[str]) -> tuple[str | None, list[str]]:
    if not tokens or _exe_name(tokens[0]) != "git":
        return None, []
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        if tok in _GIT_GLOBAL_OPTS_WITH_VALUE:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok.lower(), tokens[i + 1 :]
    if i < len(tokens):
        return tokens[i].lower(), tokens[i + 1 :]
    return None, []


def parse_git_push_args(args: list[str]) -> tuple[str | None, str | None]:
    """Return ``(remote, branch)`` from the arguments after ``git push``."""
    positionals: list[str] = []
    i = 0
    end_opts = False
    while i < len(args):
        tok = args[i]
        i += 1
        if not end_opts:
            if tok == "--":
                end_opts = True
                continue
            if tok in _GIT_PUSH_OPTS_WITH_VALUE:
                i += 1
                continue
            if tok.startswith("-"):
                continue
        positionals.append(tok)
    remote = positionals[0] if positionals else None
    branch: str | None = None
    if len(positionals) > 1:
        refspec = positionals[1].lstrip("+")
        if ":" in refspec:
            refspec = refspec.split(":", 1)[1]
        if refspec and refspec.upper() != "HEAD":
            branch = refspec
    if remote is not None and (not remote or remote.startswith("-")):
        remote = None
    return remote, branch


def _detect_deploy(tokens: list[str]) -> bool:
    if not tokens:
        return False
    exe = _exe_name(tokens[0])
    args = [t.lower() for t in tokens[1:]]
    positionals = [a for a in args if not a.startswith("-")]

    if exe == "vercel":
        return "deploy" in args or "--prod" in args
    if exe == "netlify":
        return "deploy" in args
    if exe in ("fly", "flyctl"):
        return "deploy" in args
    if exe == "kubectl":
        return bool(positionals) and positionals[0] in ("apply", "rollout", "set")
    if exe == "helm":
        return bool(positionals) and positionals[0] in ("upgrade", "install")
    if exe == "terraform":
        return bool(positionals) and positionals[0] == "apply"
    if exe == "pulumi":
        return bool(positionals) and positionals[0] == "up"
    if exe in ("serverless", "sls"):
        return "deploy" in args
    if exe == "wrangler":
        return bool(positionals) and positionals[0] in ("deploy", "publish")
    if exe == "firebase":
        return "deploy" in args
    if exe == "gcloud":
        return "deploy" in args and "run" in args
    if exe == "eb":
        return bool(positionals) and positionals[0] == "deploy"
    if exe == "ansible-playbook":
        return True
    if exe == "docker":
        return args[:2] == ["compose", "up"]
    if exe == "docker-compose":
        return bool(positionals) and positionals[0] == "up"
    if exe == "deploy" or exe.startswith("deploy."):
        return True
    if exe == "make":
        return any(a == "deploy" or a.startswith("deploy-") for a in args)
    if exe in ("npm", "pnpm", "yarn", "bun"):
        return args[:2] == ["run", "deploy"] or args[:1] == ["deploy"]
    return False


def parse_git_push(command: str) -> tuple[str | None, str | None]:
    """Extract ``(remote, branch)`` from the first ``git push`` in a command line."""
    if not isinstance(command, str):
        return None, None
    for tokens in split_command_segments(command):
        sub, args = _git_subcommand(tokens)
        if sub == "push":
            return parse_git_push_args(args)
    return None, None


def classify_command(command: str) -> tuple[str, str | None]:
    """Classify a Bash command.

    Returns ``(command_kind, framework)`` where ``command_kind`` is one of
    ``test``, ``git_push``, ``git_commit``, ``deploy``, ``generic``. ``framework`` is
    only set for test commands.
    """
    if not isinstance(command, str) or not command.strip():
        return "generic", None
    for tokens in split_command_segments(command):
        framework = _detect_test(tokens)
        if framework is not None:
            return "test", framework
        sub, _ = _git_subcommand(tokens)
        if sub == "push":
            return "git_push", None
        if sub == "commit":
            return "git_commit", None
        if _detect_deploy(tokens):
            return "deploy", None
    return "generic", None


# ------------------------------------------------------------------- output helpers

TRUNCATION_MARKER = re.compile(
    r"\b(?:characters?|output|stdout|stderr|response|lines?)\s+(?:were\s+|was\s+)?truncated\b"
    r"|\[truncated\b|\.\.\.\s*truncated\b|\btruncated\s+output\b",
    re.IGNORECASE,
)


def to_text(value: Any) -> str | None:
    """Best-effort conversion of a hook output field to text (never raises)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(value)


def has_truncation_marker(text: str | None) -> bool:
    return bool(text) and bool(TRUNCATION_MARKER.search(text or ""))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


# --------------------------------------------------------------------- count parsers
# Each parser returns (passed, failed, skipped, incomplete, collected) or None.


def _parse_pytest(text: str) -> tuple[int, int, int, int, int] | None:
    token = re.compile(
        r"\b(\d+)\s+(passed|failed|skipped|errors?|xfailed|xpassed|deselected)\b", re.IGNORECASE
    )
    timing = re.compile(r"\bin\s+\d+(?:\.\d+)?s\b")
    summary = None
    for line in reversed(text.splitlines()):
        if not token.search(line):
            continue
        if not timing.search(line) and not line.strip().startswith("="):
            continue
        counts: dict[str, int] = {}
        for num, kind in token.findall(line):
            key = kind.lower()
            if key in ("error", "errors"):
                key = "error"
            counts[key] = counts.get(key, 0) + int(num)
        counts.pop("deselected", None)
        if not any(k in counts for k in ("passed", "failed", "skipped", "error", "xfailed", "xpassed")):
            continue
        summary = counts
        break
    if summary is None:
        return None
    passed = summary.get("passed", 0) + summary.get("xpassed", 0)
    failed = summary.get("failed", 0)
    skipped = summary.get("skipped", 0) + summary.get("xfailed", 0)
    incomplete = summary.get("error", 0)
    collected = passed + failed + skipped + incomplete
    if collected == 0:
        return None
    return passed, failed, skipped, incomplete, collected


def _parse_jest(text: str) -> tuple[int, int, int, int, int] | None:
    lines = text.splitlines()
    token = re.compile(r"\b(\d+)\s+(failed|passed|skipped|todo|pending|total)\b", re.IGNORECASE)
    for line in reversed(lines):
        match = re.match(r"^\s*Tests:\s+(.+)$", line)
        if not match:
            continue
        counts: dict[str, int] = {}
        for num, kind in token.findall(match.group(1)):
            key = kind.lower()
            counts[key] = counts.get(key, 0) + int(num)
        if "total" not in counts or not any(
            k in counts for k in ("passed", "failed", "skipped", "todo", "pending")
        ):
            return None
        passed = counts.get("passed", 0)
        failed = counts.get("failed", 0)
        skipped = counts.get("skipped", 0) + counts.get("todo", 0) + counts.get("pending", 0)
        return passed, failed, skipped, 0, counts["total"]
    return None


def _parse_vitest(text: str) -> tuple[int, int, int, int, int] | None:
    lines = text.splitlines()
    token = re.compile(r"\b(\d+)\s+(passed|failed|skipped|todo)\b", re.IGNORECASE)
    for line in reversed(lines):
        if not re.match(r"^\s*Tests\s+", line):
            continue
        totals = re.findall(r"\((\d+)\)", line)
        if not totals:
            continue
        counts: dict[str, int] = {}
        for num, kind in token.findall(line):
            key = kind.lower()
            counts[key] = counts.get(key, 0) + int(num)
        if not any(k in counts for k in ("passed", "failed", "skipped", "todo")):
            continue
        return (
            counts.get("passed", 0),
            counts.get("failed", 0),
            counts.get("skipped", 0) + counts.get("todo", 0),
            0,
            int(totals[-1]),
        )
    return None


def _parse_mocha(text: str) -> tuple[int, int, int, int, int] | None:
    token = re.compile(r"\b(\d+)\s+(passing|failing|pending)\b")
    counts: dict[str, int] = {}
    for num, kind in token.findall(text):
        counts[kind] = counts.get(kind, 0) + int(num)
    if "passing" not in counts and "failing" not in counts:
        return None
    passed = counts.get("passing", 0)
    failed = counts.get("failing", 0)
    skipped = counts.get("pending", 0)
    collected = passed + failed + skipped
    if collected == 0:
        return None
    return passed, failed, skipped, 0, collected


def _parse_node_tap(text: str) -> tuple[int, int, int, int, int] | None:
    token = re.compile(
        r"^\s*(?:#|\u2139)\s*(tests|pass|fail|cancelled|skipped|todo)\s+(\d+)\s*$", re.MULTILINE
    )
    counts: dict[str, int] = {}
    for kind, num in token.findall(text):
        counts[kind] = int(num)
    if "tests" not in counts or "pass" not in counts or "fail" not in counts:
        return None
    failed = counts.get("fail", 0)
    incomplete = counts.get("cancelled", 0)
    skipped = counts.get("skipped", 0) + counts.get("todo", 0)
    passed = counts.get("pass", 0)
    return passed, failed, skipped, incomplete, counts["tests"]


def _parse_go(text: str) -> tuple[int, int, int, int, int] | None:
    per_test = re.findall(r"^\s*--- (PASS|FAIL|SKIP):\s+\S+", text, re.MULTILINE)
    has_pkg_summary = bool(re.search(r"^(?:ok|FAIL)\s+\S+", text, re.MULTILINE))
    if not per_test or not has_pkg_summary:
        return None
    passed = per_test.count("PASS")
    failed = per_test.count("FAIL")
    skipped = per_test.count("SKIP")
    collected = passed + failed + skipped
    return passed, failed, skipped, 0, collected


def _parse_cargo(text: str) -> tuple[int, int, int, int, int] | None:
    pattern = re.compile(
        r"test result:\s*(?:ok|FAILED)\.\s*(\d+)\s+passed;\s*(\d+)\s+failed;\s*(\d+)\s+ignored;"
    )
    matches = pattern.findall(text)
    if not matches:
        return None
    passed = sum(int(m[0]) for m in matches)
    failed = sum(int(m[1]) for m in matches)
    skipped = sum(int(m[2]) for m in matches)
    collected = passed + failed + skipped
    if collected == 0:
        return None
    return passed, failed, skipped, 0, collected


def _parse_dotnet(text: str) -> tuple[int, int, int, int, int] | None:
    summary = re.compile(
        r"Failed:\s*(\d+),\s*Passed:\s*(\d+),\s*Skipped:\s*(\d+),\s*Total:\s*(\d+)"
    )
    matches = summary.findall(text)
    if matches:
        failed = sum(int(m[0]) for m in matches)
        passed = sum(int(m[1]) for m in matches)
        skipped = sum(int(m[2]) for m in matches)
        total = sum(int(m[3]) for m in matches)
        return passed, failed, skipped, 0, total
    total_m = re.findall(r"Total tests:\s*(\d+)", text)
    passed_m = re.findall(r"^\s*Passed:\s*(\d+)\s*$", text, re.MULTILINE)
    failed_m = re.findall(r"^\s*Failed:\s*(\d+)\s*$", text, re.MULTILINE)
    skipped_m = re.findall(r"^\s*Skipped:\s*(\d+)\s*$", text, re.MULTILINE)
    if total_m and passed_m and failed_m and skipped_m:
        return (
            int(passed_m[-1]),
            int(failed_m[-1]),
            int(skipped_m[-1]),
            0,
            int(total_m[-1]),
        )
    return None


def _parse_maven(text: str) -> tuple[int, int, int, int, int] | None:
    pattern = re.compile(
        r"Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+),\s*Skipped:\s*(\d+)"
    )
    matches = pattern.findall(text)
    if not matches:
        return None
    total, failures, errors, skipped = (int(v) for v in matches[-1])
    passed = total - failures - errors - skipped
    if passed < 0:
        return None
    return passed, failures, skipped, errors, total


def _parse_gradle(text: str) -> tuple[int, int, int, int, int] | None:
    pattern = re.compile(
        r"(\d+)\s+tests?\s+completed(?:,\s*(\d+)\s+failed)?(?:,\s*(\d+)\s+skipped)?",
        re.IGNORECASE,
    )
    matches = pattern.findall(text)
    if not matches:
        return None
    total = int(matches[-1][0])
    failed = int(matches[-1][1] or 0)
    skipped = int(matches[-1][2] or 0)
    passed = total - failed - skipped
    if passed < 0:
        return None
    return passed, failed, skipped, 0, total


def _parse_rspec(text: str) -> tuple[int, int, int, int, int] | None:
    pattern = re.compile(r"(\d+)\s+examples?,\s*(\d+)\s+failures?(?:,\s*(\d+)\s+pending)?")
    matches = pattern.findall(text)
    if not matches:
        return None
    total = int(matches[-1][0])
    failed = int(matches[-1][1])
    skipped = int(matches[-1][2] or 0)
    passed = total - failed - skipped
    if passed < 0:
        return None
    return passed, failed, skipped, 0, total


def _parse_bats(text: str) -> tuple[int, int, int, int, int] | None:
    plan = re.findall(r"^1\.\.(\d+)\s*$", text, re.MULTILINE)
    if not plan:
        return None
    total = int(plan[-1])
    lines = text.splitlines()
    passed = failed = skipped = 0
    for line in lines:
        if re.match(r"^ok\s+\d+", line):
            if re.search(r"#\s*skip\b", line, re.IGNORECASE):
                skipped += 1
            else:
                passed += 1
        elif re.match(r"^not ok\s+\d+", line):
            failed += 1
    return passed, failed, skipped, 0, total


def _parse_from_text(
    framework: str, text: str
) -> tuple[int, int, int, int, int] | None:
    fw = (framework or "unknown").lower()
    if fw == "pytest":
        return _parse_pytest(text)
    if fw == "jest":
        return _parse_jest(text)
    if fw == "vitest":
        return _parse_vitest(text)
    if fw == "go-test":
        return _parse_go(text)
    if fw == "cargo-test":
        return _parse_cargo(text)
    if fw == "dotnet-test":
        return _parse_dotnet(text)
    if fw == "maven-test":
        return _parse_maven(text)
    if fw == "gradle-test":
        return _parse_gradle(text)
    if fw == "rspec":
        return _parse_rspec(text)
    if fw == "bats":
        return _parse_bats(text)
    if fw in ("npm-test", "pnpm-test", "yarn-test", "bun-test", "unknown", "test", ""):
        for parser in (
            _parse_jest,
            _parse_vitest,
            _parse_mocha,
            _parse_node_tap,
            _parse_pytest,
            _parse_cargo,
        ):
            result = parser(text)
            if result is not None:
                return result
    return None


def empty_counts(framework: str | None) -> dict[str, Any]:
    return {
        "framework": framework or "unknown",
        "collected": None,
        "passed": None,
        "failed": None,
        "skipped": None,
        "incomplete": None,
        "counts_source": None,
        "report_complete": False,
    }


def _result_from_parsed(
    framework: str | None,
    parsed: tuple[int, int, int, int, int],
    *,
    source: str,
    truncated: bool,
) -> dict[str, Any]:
    passed, failed, skipped, incomplete, collected = parsed
    result = empty_counts(framework)
    result.update(
        collected=collected,
        passed=passed,
        failed=failed,
        skipped=skipped,
        incomplete=incomplete,
        counts_source=source,
    )
    consistent = passed + failed + skipped + incomplete == collected
    result["report_complete"] = bool(not truncated and collected > 0 and consistent)
    return result


def parse_test_counts_from_text(
    framework: str | None,
    text: str | None,
    *,
    truncated: bool = False,
    source: str = "output",
) -> dict[str, Any]:
    """Parse a single captured output blob (e.g. a failure ``error`` string)."""
    if not text:
        return empty_counts(framework)
    parsed = _parse_from_text(framework or "unknown", text)
    if parsed is None:
        return empty_counts(framework)
    return _result_from_parsed(framework, parsed, source=source, truncated=truncated)


def parse_test_counts(
    framework: str | None,
    stdout: str | None = None,
    stderr: str | None = None,
    *,
    truncated: bool = False,
) -> dict[str, Any]:
    """Parse counts from captured stdout, then stderr (the combined error text of a
    failed tool call is handled separately by :func:`parse_test_counts_from_text`).

    ``report_complete`` is ``True`` only when output was not truncated, a recognised
    summary was found and its counts are consistent with its total.
    """
    for text, source in ((stdout, "stdout"), (stderr, "stderr")):
        if text:
            parsed = _parse_from_text(framework or "unknown", text)
            if parsed is not None:
                return _result_from_parsed(framework, parsed, source=source, truncated=truncated)
    return empty_counts(framework)
