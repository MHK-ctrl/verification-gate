"""Read-only git validators. Uses fixed argv lists, never a shell, never the network."""

from __future__ import annotations

import os
import re
import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..models import Provenance, isoformat_z
from .filesystem import ValidatorError, resolve_path

_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_GIT_TIMEOUT = 5.0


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
