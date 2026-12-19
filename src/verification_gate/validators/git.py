"""Read-only git validators using fixed argv lists, never a shell.

Local checks (commit, repository and push state) never touch the network. The
optional ``remote_state`` check performs a single ``git ls-remote`` against a
validated remote with a sanitized environment and a bounded timeout; it never
fetches, pushes, writes configuration or executes remote helpers.
"""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import socket
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..models import Provenance, isoformat_z
from .filesystem import ValidatorError, resolve_path

_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_GIT_TIMEOUT = 5.0

# Remote allowlist. A remote argument is either a configured remote name or a
# URL, and a name is only used after its configured URL passes the same check,
# so a poisoned ``.git/config`` cannot smuggle in a transport helper.
_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_FILE_URL_RE = re.compile(r"^file:///[A-Za-z0-9._~%+/@:-]{1,2047}$")
_HOST_RE = r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252})?"
_PORT_RE = r"(?::[0-9]{1,5})?"
_PATH_RE = r"(?:/[A-Za-z0-9._~%+/@-]{0,2047})?"
_HTTPS_URL_RE = re.compile(rf"^https://{_HOST_RE}{_PORT_RE}{_PATH_RE}$")
_SSH_URL_RE = re.compile(rf"^ssh://(?:[A-Za-z0-9._-]{{1,64}}@)?{_HOST_RE}{_PORT_RE}{_PATH_RE}$")
_SCP_URL_RE = re.compile(rf"^[A-Za-z0-9._-]{{1,64}}@{_HOST_RE}:[A-Za-z0-9._~%+/@-]{{1,2047}}$")
_MAX_REMOTE_TIMEOUT = 30.0


def _ref_ok(name: str) -> bool:
    return (
        bool(_REF_RE.match(name))
        and ".." not in name
        and "//" not in name
        and not name.endswith((".", "/", ".lock"))
        and "/." not in name
    )


def _git(repo: Path, args: list[str]) -> tuple[int, str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/nonexistent"),
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_PAGER": "cat",
    }
    try:
        proc = subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "-C",
                os.fspath(repo),
                *args,
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_GIT_TIMEOUT,
            env=env,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "git executable not found"
    except subprocess.TimeoutExpired:
        return 124, "", "git command timed out"
    except OSError as exc:
        return 126, "", f"git invocation failed: {exc.__class__.__name__}"


def _now() -> str:
    return isoformat_z(datetime.now(UTC))


def _item(details: dict[str, Any], origin: str) -> dict[str, Any]:
    return {
        "evidence_id": "val_" + secrets.token_hex(12),
        "type": "git",
        "provenance": Provenance.INDEPENDENT_VALIDATOR.value,
        "origin": origin,
        "observed_at": _now(),
        "expires_at": None,
        "session_id": None,
        "tool_use_id": None,
        "agent_id": None,
        "notes": None,
        "details": details,
    }


def _repo_dir(root: Path, repo: str) -> Path:
    if not isinstance(repo, str) or not repo or "\x00" in repo or len(repo) > 512:
        raise ValidatorError("invalid repo path")
    root_real, resolved = resolve_path(root, repo)
    # resolve_path intentionally does not follow the final component; for git we must
    # follow a possibly-symlinked repository directory and confirm it stays in root.
    real = os.path.realpath(os.fspath(resolved))
    try:
        inside = os.path.commonpath([os.fspath(root_real), real]) == os.fspath(root_real)
    except ValueError:
        inside = False
    if not inside:
        raise ValidatorError("repo path resolves outside the allowed root")
    return Path(real)


def _is_repo(repo: Path) -> tuple[bool, str | None]:
    if not repo.is_dir():
        return False, "repository_directory_not_found"
    code, out, _ = _git(repo, ["rev-parse", "--is-inside-work-tree"])
    if code == 0 and out.strip() == "true":
        return True, None
    return False, "not_a_git_repository"


def validate_commit_exists(root: Path, *, repo: str = ".", commit: str) -> dict[str, Any]:
    if not isinstance(commit, str) or not _COMMIT_RE.match(commit):
        raise ValidatorError("commit must be 7-64 hexadecimal characters")
    repo_path = _repo_dir(root, repo)
    details: dict[str, Any] = {
        "operation": "commit_exists",
        "commit": commit,
        "commit_sha": None,
        "exists": None,
        "error": None,
    }
    is_repo, error = _is_repo(repo_path)
    if not is_repo:
        details["error"] = error
        return _item(details, "validator:git")
    code, out, _ = _git(repo_path, ["rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"])
    sha = out.strip()
    if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", sha):
        details.update(commit_sha=sha, exists=True)
    elif code in (1, 128):
        details.update(exists=False)
    else:
        details.update(error="git_command_failed")
    return _item(details, "validator:git")


def _parse_porcelain_z(raw: str) -> tuple[int, int, int]:
    staged = unstaged = untracked = 0
    tokens = raw.split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        x, y = entry[0], entry[1]
        if x == "?" and y == "?":
            untracked += 1
            continue
        if x not in (" ", "?"):
            staged += 1
        if y not in (" ", "?"):
            unstaged += 1
        # Renames/copies in -z mode are followed by an extra NUL-separated source path.
        if x in ("R", "C") or y in ("R", "C"):
            i += 1
    return staged, unstaged, untracked


def validate_repository_state(root: Path, *, repo: str = ".", commit: str | None = None) -> dict[str, Any]:
    if commit is not None and (not isinstance(commit, str) or not _COMMIT_RE.match(commit)):
        raise ValidatorError("commit must be 7-64 hexadecimal characters")
    repo_path = _repo_dir(root, repo)
    details: dict[str, Any] = {
        "operation": "repository_state",
        "is_repo": None,
        "head_sha": None,
        "branch": None,
        "staged_count": None,
        "unstaged_count": None,
        "untracked_count": None,
        "worktree_clean": None,
        "requested_commit": commit,
        "commit_sha": None,
        "commit_exists": None,
        "commit_on_branch": None,
        "error": None,
    }
    is_repo, error = _is_repo(repo_path)
    if not is_repo:
        details.update(is_repo=False, error=error)
        return _item(details, "validator:git")
    details["is_repo"] = True

    code, out, _ = _git(repo_path, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
    head = out.strip() if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out.strip()) else None
    details["head_sha"] = head
    code, out, _ = _git(repo_path, ["symbolic-ref", "--short", "-q", "HEAD"])
    details["branch"] = out.strip() if code == 0 and out.strip() else None

    code, out, _ = _git(repo_path, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"])
    if code == 0:
        staged, unstaged, untracked = _parse_porcelain_z(out)
        details.update(
            staged_count=staged,
            unstaged_count=unstaged,
            untracked_count=untracked,
            worktree_clean=(staged == 0 and unstaged == 0 and untracked == 0),
        )
    else:
        details["error"] = "git_status_failed"

    if commit is not None:
        code, out, _ = _git(repo_path, ["rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"])
        sha = out.strip() if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out.strip()) else None
        if sha:
            details["commit_sha"] = sha
            details["commit_exists"] = True
            if head:
                code, _, _ = _git(repo_path, ["merge-base", "--is-ancestor", sha, head])
                details["commit_on_branch"] = code == 0
            else:
                details["commit_on_branch"] = False
        else:
            details["commit_exists"] = False
            details["commit_on_branch"] = None
    return _item(details, "validator:git")


def validate_push_state(root: Path, *, repo: str = ".", remote: str = "origin", branch: str | None = None) -> dict[str, Any]:
    if not _ref_ok(remote):
        raise ValidatorError("invalid remote name")
    if branch is not None and not _ref_ok(branch):
        raise ValidatorError("invalid branch name")
    repo_path = _repo_dir(root, repo)
    details: dict[str, Any] = {
        "operation": "push_state",
        "remote": remote,
        "branch": branch,
        "local_sha": None,
        "remote_tracking_sha": None,
        "tracking_exists": None,
        "in_sync": None,
        "error": None,
    }
    is_repo, error = _is_repo(repo_path)
    if not is_repo:
        details.update(error=error)
        return _item(details, "validator:git")
    if branch is None:
        code, out, _ = _git(repo_path, ["symbolic-ref", "--short", "-q", "HEAD"])
        branch = out.strip() if code == 0 and out.strip() else None
        if not branch or not _ref_ok(branch):
            details["error"] = "detached_or_unknown_head"
            return _item(details, "validator:git")
        details["branch"] = branch
    code, out, _ = _git(repo_path, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"])
    local_sha = out.strip() if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out.strip()) else None
    if not local_sha:
        details["error"] = "local_branch_missing"
        return _item(details, "validator:git")
    details["local_sha"] = local_sha
    code, out, _ = _git(repo_path, ["rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"])
    tracking = out.strip() if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out.strip()) else None
    if tracking:
        details.update(remote_tracking_sha=tracking, tracking_exists=True, in_sync=(tracking == local_sha))
    else:
        details.update(tracking_exists=False, in_sync=False)
    return _item(details, "validator:git")


def _has_control_or_space(value: str) -> bool:
    return any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _url_path_of(url: str) -> str:
    """Return the path portion of an allowed URL (empty when it has none)."""
    if url.startswith(("file://", "https://", "ssh://")):
        rest = url.split("://", 1)[1]
        return rest.split("/", 1)[1] if "/" in rest else ""
    return url.split(":", 1)[1] if ":" in url else ""


def _remote_host(url: str) -> str | None:
    """Best-effort host extraction for the allowed URL forms (no DNS lookup)."""
    if url.startswith("file://"):
        return None
    if url.startswith(("https://", "ssh://")):
        rest = url.split("://", 1)[1]
        authority = rest.split("/", 1)[0]
        if "@" in authority:
            authority = authority.rsplit("@", 1)[1]
        if authority.startswith("["):
            return authority[1 : authority.find("]")] if "]" in authority else authority
        return authority.rsplit(":", 1)[0] if ":" in authority else authority
    if "@" in url and ":" in url:
        host = url.rsplit("@", 1)[1].split(":", 1)[0]
        return host or None
    return None


def _host_is_blocked(host: str) -> bool:
    """Block literal loopback/private/reserved addresses unless explicitly allowed."""
    if os.environ.get("VERIFICATION_GATE_ALLOW_PRIVATE") == "1":
        return False
    lowered = host.strip().lower().rstrip(".")
    if lowered in {"localhost", "localhost.localdomain"}:
        return True
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        # Accept legacy numeric IPv4 spellings (127.1, 2130706433, 0x7f.0.0.1) as
        # literals without performing DNS resolution; otherwise treat as a hostname.
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(lowered))
        except OSError:
            return False  # a DNS name is not resolved here; git provides the transport
    return not address.is_global or address.is_multicast


def _remote_url_allowed(url: str) -> bool:
    """Strict allowlist for remote URLs: file://, https://, ssh:// and scp-style ssh."""
    if not (
        _FILE_URL_RE.fullmatch(url)
        or _HTTPS_URL_RE.fullmatch(url)
        or _SSH_URL_RE.fullmatch(url)
        or _SCP_URL_RE.fullmatch(url)
    ):
        return False
    if "%2e" in url.lower():
        # Percent-encoded dots could bypass the parent-segment check below.
        return False
    host = _remote_host(url)
    if host and _host_is_blocked(host):
        return False
    return not any(segment == ".." for segment in _url_path_of(url).split("/"))


def _validate_remote(remote: object) -> str:
    """Classify a remote argument as ``"name"`` or ``"url"``, or raise.

    Rejects option-like values, whitespace/control characters and transport
    helper syntax (``ext::``, ``fd::``, ``::``) before git is ever invoked.
    """
    if not isinstance(remote, str) or not remote or len(remote) > 2048:
        raise ValidatorError("invalid remote")
    if _has_control_or_space(remote):
        raise ValidatorError("invalid remote: whitespace and control characters are not allowed")
    if remote.startswith("-"):
        raise ValidatorError("invalid remote: option-like values are not allowed")
    if "::" in remote:
        raise ValidatorError("invalid remote: transport helpers are not allowed")
    if _REMOTE_NAME_RE.fullmatch(remote):
        return "name"
    if _remote_url_allowed(remote):
        return "url"
    raise ValidatorError(
        "invalid remote: expected a configured remote name or an allowed file://, https:// or ssh:// URL"
    )


def _bounded_timeout(timeout: object, *, maximum: float = _MAX_REMOTE_TIMEOUT) -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValidatorError("timeout must be a number of seconds")
    value = float(timeout)
    if not 0 < value <= maximum:
        raise ValidatorError(f"timeout must be greater than 0 and at most {maximum:g} seconds")
    return value


def _remote_env() -> dict[str, str]:
    """Environment for the live probe: no HOME, no user/system git config.

    ``GIT_ALLOW_PROTOCOL`` overrides any repository-local ``protocol.*.allow``
    configuration, and ``GIT_SSH_COMMAND`` overrides repository-local
    ``core.sshCommand`` so a crafted remote cannot spawn a shell through ssh.
    """
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LC_ALL": "C",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        "GIT_ALLOW_PROTOCOL": "file:https:ssh",
        "GIT_SSH_COMMAND": "ssh -oBatchMode=yes",
    }


def _git_remote(repo: Path, args: list[str], *, timeout: float) -> tuple[int, str, str]:
    """Run a fixed argv git command with the sanitized remote environment."""
    try:
        proc = subprocess.run(
            ["git", "-c", "credential.helper=", "-C", os.fspath(repo), *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=_remote_env(),
            stdin=subprocess.DEVNULL,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "git executable not found"
    except subprocess.TimeoutExpired:
        return 124, "", "git command timed out"
    except OSError as exc:
        return 126, "", f"git invocation failed: {exc.__class__.__name__}"


def _resolve_remote_target(repo_path: Path, remote: str, *, timeout: float) -> tuple[str | None, str | None]:
    """Return the validated URL to probe, or an error code.

    A configured name is never passed to git directly: its configured URL is
    read with ``git remote get-url`` and must pass the URL allowlist, so an
    ``ext::`` helper hidden in ``.git/config`` is rejected before any probe.
    """
    if _validate_remote(remote) == "url":
        return remote, None
    code, out, _ = _git_remote(repo_path, ["remote", "get-url", remote], timeout=timeout)
    lines = out.splitlines()
    url = lines[0].strip() if lines else ""
    if code != 0 or not url:
        return None, "remote_not_configured"
    if not _remote_url_allowed(url):
        return None, "remote_url_rejected"
    return url, None


def _parse_ls_remote(raw: str, ref: str) -> str | None:
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].strip() == ref:
            sha = parts[0].strip()
            if re.fullmatch(r"[0-9a-f]{40,64}", sha):
                return sha
    return None


_LS_REMOTE_ERRORS = {
    124: "git_command_timed_out",
    126: "git_invocation_failed",
    127: "git_not_found",
}


def repository_identity(root: Path, *, repo: str = ".") -> dict[str, Any]:
    """Read-only repository identity: toplevel, git dir, common dir and worktree layout.

    The requested path is confined to ``root`` (``..``, absolute and symlinked
    escapes raise :class:`ValidatorError`). Returns a plain details dict with
    ``is_repo``, ``is_bare``, ``is_worktree``, ``toplevel``, ``worktree_root``,
    ``git_dir``, ``common_dir`` and ``error``. ``toplevel``/``worktree_root`` are
    ``None`` for bare repositories; ``is_worktree`` is ``False`` for the main
    worktree. This helper does not contact the network.
    """
    repo_path = _repo_dir(root, repo)
    details: dict[str, Any] = {
        "repo_path": os.fspath(repo_path),
        "is_repo": False,
        "is_bare": None,
        "is_worktree": None,
        "toplevel": None,
        "worktree_root": None,
        "git_dir": None,
        "common_dir": None,
        "error": None,
    }
    if not repo_path.is_dir():
        details["error"] = "repository_directory_not_found"
        return details
    code, out, _ = _git(repo_path, ["rev-parse", "--is-bare-repository"])
    if code != 0:
        details["error"] = "not_a_git_repository"
        return details
    details["is_repo"] = True
    details["is_bare"] = out.strip() == "true"

    code, out, _ = _git(repo_path, ["rev-parse", "--absolute-git-dir"])
    git_dir = os.path.realpath(out.strip()) if code == 0 and out.strip() else None
    code, out, _ = _git(repo_path, ["rev-parse", "--git-common-dir"])
    common_dir = None
    if code == 0 and out.strip():
        raw = out.strip()
        if not os.path.isabs(raw):
            raw = os.path.join(os.fspath(repo_path), raw)
        common_dir = os.path.realpath(raw)
    details["git_dir"] = git_dir
    details["common_dir"] = common_dir

    code, out, _ = _git(repo_path, ["rev-parse", "--show-toplevel"])
    toplevel = os.path.realpath(out.strip()) if code == 0 and out.strip() else None
    details["toplevel"] = toplevel
    if git_dir is not None and common_dir is not None:
        is_worktree = git_dir != common_dir
        details["is_worktree"] = is_worktree
        details["worktree_root"] = toplevel if is_worktree else None
    return details


def validate_remote_state(
    root: Path,
    *,
    repo: str = ".",
    remote: str = "origin",
    branch: str | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Compare a local branch with the live remote ref using one ``git ls-remote``.

    This is evidence only: a successful push process is still not proof, and a
    result of ``in_sync=True`` only means the remote advertised the same SHA at
    the moment of the probe. The call is read-only (no fetch, push or config
    write), uses a fixed argv with no shell, a sanitized environment without
    HOME and a bounded timeout. ``remote`` must be a configured remote name or a
    ``file://``, ``https://`` or ``ssh://`` URL from a strict allowlist; the
    configured URL behind a name is validated the same way, so transport
    helpers such as ``ext::`` are rejected before git runs.

    Returns a details dict with ``operation``, ``remote``, ``remote_url``,
    ``branch``, ``local_sha``, ``remote_sha``, ``remote_exists``, ``in_sync``,
    ``error`` and ``method``. ``remote_exists``/``in_sync`` are ``None`` when
    the probe could not run or the local branch is missing.
    """
    _validate_remote(remote)
    if branch is not None and (not isinstance(branch, str) or not _ref_ok(branch)):
        raise ValidatorError("invalid branch name")
    probe_timeout = _bounded_timeout(timeout)
    repo_path = _repo_dir(root, repo)
    details: dict[str, Any] = {
        "operation": "remote_state",
        "remote": remote,
        "remote_url": None,
        "branch": branch,
        "local_sha": None,
        "remote_sha": None,
        "remote_exists": None,
        "in_sync": None,
        "error": None,
        "method": "ls-remote",
    }
    identity = repository_identity(root, repo=repo)
    if not identity["is_repo"]:
        details["error"] = identity["error"]
        return _item(details, "validator:git")

    if branch is None:
        code, out, _ = _git(repo_path, ["symbolic-ref", "--short", "-q", "HEAD"])
        resolved = out.strip() if code == 0 else ""
        if not resolved or not _ref_ok(resolved):
            details["error"] = "detached_or_unknown_head"
            return _item(details, "validator:git")
        branch = resolved
        details["branch"] = branch

    target, target_error = _resolve_remote_target(repo_path, remote, timeout=probe_timeout)
    if target_error is not None:
        details["error"] = target_error
        return _item(details, "validator:git")
    if target is None:  # defensive: _resolve_remote_target pairs None with an error
        details["error"] = "remote_url_rejected"
        return _item(details, "validator:git")
    details["remote_url"] = target

    ref = f"refs/heads/{branch}"
    code, out, _ = _git(repo_path, ["rev-parse", "--verify", "--quiet", ref])
    local_sha = out.strip() if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out.strip()) else None
    details["local_sha"] = local_sha

    code, out, _ = _git_remote(repo_path, ["ls-remote", "--heads", target, ref], timeout=probe_timeout)
    if code != 0:
        details["error"] = _LS_REMOTE_ERRORS.get(code, "remote_unreachable")
        return _item(details, "validator:git")

    remote_sha = _parse_ls_remote(out, ref)
    details["remote_sha"] = remote_sha
    details["remote_exists"] = remote_sha is not None
    if local_sha is None:
        details["error"] = "local_branch_missing"
        return _item(details, "validator:git")
    details["in_sync"] = remote_sha == local_sha
    return _item(details, "validator:git")
