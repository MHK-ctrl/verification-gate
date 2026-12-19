"""Unit tests for read-only live remote verification and repository identity.

Every repository here is temporary and every remote is a local ``file://`` bare
repository; no test contacts the network. Git runs with an isolated
configuration (``GIT_CONFIG_GLOBAL=/dev/null``, ``GIT_CONFIG_NOSYSTEM=1``) so
the user's real git configuration and repositories are never read or written.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from verification_gate.validators import ValidatorError, validate_push_state
from verification_gate.validators import git as git_validator
from verification_gate.validators.git import (
    _validate_remote,
    repository_identity,
    validate_remote_state,
)

_BASE_ENV = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "LC_ALL": "C",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "true",
}


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Unit Test",
            "-c",
            "user.email=unit@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        env={**os.environ, **_BASE_ENV},
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr}")
    return proc


def init_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    (path / "file.txt").write_text("baseline\n", encoding="utf-8")
    git(path, "add", "file.txt")
    git(path, "commit", "-q", "-m", "initial commit")
    return git(path, "rev-parse", "HEAD").stdout.strip()


def init_bare(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "--bare", "-q")
    return path


def make_synced(tmp_path: Path) -> tuple[Path, Path, str]:
    """Create a repo pushed to a local bare remote; returns (repo, bare, head)."""
    repo = tmp_path / "project"
    sha = init_repo(repo)
    bare = init_bare(tmp_path / "remote.git")
    git(repo, "remote", "add", "origin", bare.as_uri())
    git(repo, "push", "-q", "-u", "origin", "main")
    git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    return repo, bare, sha


class Recorded:
    """Capture subprocess.run calls while still executing them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []
        self._monkeypatch = monkeypatch

    def install(self) -> None:
        original = subprocess.run

        def wrapper(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            argv = args[0] if args else None
            assert isinstance(argv, list)
            self.calls.append((argv, kwargs))
            return original(*args, **kwargs)

        self._monkeypatch.setattr(git_validator.subprocess, "run", wrapper)


def _required(details: dict[str, object]) -> None:
    for key in (
        "operation",
        "remote",
        "branch",
        "local_sha",
        "remote_sha",
        "remote_exists",
        "in_sync",
        "error",
        "method",
    ):
        assert key in details, f"missing detail: {key}"


def test_remote_state_in_sync_after_push(tmp_path: Path) -> None:
    repo, bare, sha = make_synced(tmp_path)
    result = validate_remote_state(repo, remote="origin", branch="main")
    details = result["details"]

    _required(details)
    assert result["type"] == "git"
    assert details["operation"] == "remote_state"
    assert details["method"] == "ls-remote"
    assert details["remote"] == "origin"
    assert details["remote_url"] == bare.as_uri()
    assert details["branch"] == "main"
    assert details["local_sha"] == sha
    assert details["remote_sha"] == sha
    assert details["remote_exists"] is True
    assert details["in_sync"] is True
    assert details["error"] is None


def test_remote_state_in_sync_for_fresh_clone(tmp_path: Path) -> None:
    repo, bare, sha = make_synced(tmp_path)
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(bare), str(clone))
    git(clone, "remote", "set-url", "origin", bare.as_uri())

    details = validate_remote_state(clone, remote="origin", branch="main")["details"]
    assert details["local_sha"] == sha
    assert details["remote_sha"] == sha
    assert details["remote_exists"] is True
    assert details["in_sync"] is True
    assert details["error"] is None


def test_remote_state_unpushed_local_commit_is_not_in_sync(tmp_path: Path) -> None:
    repo, _, pushed_sha = make_synced(tmp_path)
    (repo / "ahead.txt").write_text("ahead\n", encoding="utf-8")
    git(repo, "add", "ahead.txt")
    git(repo, "commit", "-q", "-m", "local commit not pushed")
    local_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert local_sha != pushed_sha

    details = validate_remote_state(repo, remote="origin", branch="main")["details"]
    assert details["local_sha"] == local_sha
    assert details["remote_sha"] == pushed_sha
    assert details["remote_exists"] is True
    assert details["in_sync"] is False
    assert details["error"] is None


def test_remote_state_missing_remote_branch(tmp_path: Path) -> None:
    repo, _, sha = make_synced(tmp_path)
    git(repo, "checkout", "-q", "-b", "feature")

    details = validate_remote_state(repo, remote="origin", branch="feature")["details"]
    assert details["local_sha"] == sha
    assert details["remote_sha"] is None
    assert details["remote_exists"] is False
    assert details["in_sync"] is False
    assert details["error"] is None


def test_remote_state_unknown_local_branch_does_not_raise(tmp_path: Path) -> None:
    repo, _, _ = make_synced(tmp_path)
    details = validate_remote_state(repo, remote="origin", branch="does-not-exist")["details"]
    assert details["local_sha"] is None
    assert details["remote_exists"] is False
    assert details["remote_sha"] is None
    assert details["in_sync"] is None
    assert details["error"] == "local_branch_missing"


def test_remote_state_non_repo_and_missing_directory(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    details = validate_remote_state(plain, remote="origin", branch="main")["details"]
    assert details["error"] == "not_a_git_repository"
    assert details["remote_exists"] is None
    assert details["in_sync"] is None

    missing = tmp_path / "missing"
    missing_details = validate_remote_state(missing, remote="origin", branch="main")["details"]
    assert missing_details["error"] == "repository_directory_not_found"
    assert missing_details["remote_exists"] is None


def test_remote_state_detached_head(tmp_path: Path) -> None:
    repo, _, _ = make_synced(tmp_path)
    git(repo, "checkout", "-q", "--detach", "HEAD")
    details = validate_remote_state(repo, remote="origin")["details"]
    assert details["branch"] is None
    assert details["error"] == "detached_or_unknown_head"
    assert details["in_sync"] is None


def test_remote_state_unconfigured_remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _, _ = make_synced(tmp_path)
    recorded = Recorded(monkeypatch)
    recorded.install()

    details = validate_remote_state(repo, remote="upstream", branch="main")["details"]
    assert details["error"] == "remote_not_configured"
    assert details["remote_url"] is None
    assert details["remote_exists"] is None
    assert details["in_sync"] is None
    assert not [argv for argv, _ in recorded.calls if "ls-remote" in argv]


@pytest.mark.parametrize(
    "remote",
    [
        "-oProxyCommand=evil",
        "--upload-pack=/bin/sh",
        "origin; rm -rf /",
        "ori gin",
        "origin\nmain",
        "origin\tmain",
        "ext::sh -c id",
        "fd::7",
        "git@example.com:../repo.git",
        "file:///tmp/../etc/passwd",
        "https://user:token@example.com/r.git",
        "http://example.com/r.git",
        "git://example.com/r.git",
        "file://relative/path.git",
        "",
        "x" * 2049,
    ],
)
def test_remote_state_rejects_dangerous_remote_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: str
) -> None:
    repo, _, _ = make_synced(tmp_path)

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("git must not be invoked for rejected remote input")

    monkeypatch.setattr(git_validator, "_git", forbidden)
    monkeypatch.setattr(git_validator, "_git_remote", forbidden)
    with pytest.raises(ValidatorError):
        validate_remote_state(repo, remote=remote, branch="main")


@pytest.mark.parametrize("branch", ["--upload-pack=evil", "-o", "a..b", "a//b", "main.lock", "a b", ""])
def test_remote_state_rejects_dangerous_branch_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, branch: str
) -> None:
    repo, _, _ = make_synced(tmp_path)

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("git must not be invoked for rejected branch input")

    monkeypatch.setattr(git_validator, "_git", forbidden)
    monkeypatch.setattr(git_validator, "_git_remote", forbidden)
    with pytest.raises(ValidatorError):
        validate_remote_state(repo, remote="origin", branch=branch)


@pytest.mark.parametrize(
    ("remote", "kind"),
    [
        ("origin", "name"),
        ("upstream", "name"),
        ("my-remote_1", "name"),
        ("file:///tmp/x.git", "url"),
        ("https://github.com/o/r.git", "url"),
        ("https://example.com:8443/o/r", "url"),
        ("ssh://git@github.com/o/r.git", "url"),
        ("ssh://example.com/o/r.git", "url"),
        ("git@example.com:o/r.git", "url"),
    ],
)
def test_remote_spec_allowlist_accepts_only_expected_forms(remote: str, kind: str) -> None:
    assert _validate_remote(remote) == kind


@pytest.mark.parametrize(
    "remote",
    [
        "ext::sh -c id",
        "https://user:secret@example.com/r.git",
        "https://example.com/r.git?x=1",
        "ssh://git@example.com/../r.git",
        "git@example.com:~/../r.git",
        "-origin",
        "..",
        "a/b",
        "file://",
    ],
)
def test_remote_spec_allowlist_rejects(remote: str) -> None:
    with pytest.raises(ValidatorError):
        _validate_remote(remote)


def test_remote_state_rejects_configured_transport_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _, _ = make_synced(tmp_path)
    sentinel = tmp_path / "helper-ran"
    script = tmp_path / "helper.sh"
    script.write_text(f"#!/bin/sh\ntouch '{sentinel}'\n", encoding="utf-8")
    script.chmod(0o755)
    git(repo, "remote", "add", "evil", f"ext::{script}")
    # A repository-local config can re-enable the ext transport; prove that the
    # payload would execute when git is invoked without our allowlist.
    git(
        repo,
        "-c",
        "protocol.ext.allow=always",
        "ls-remote",
        "--heads",
        f"ext::{script}",
        "refs/heads/main",
        check=False,
    )
    assert sentinel.exists(), "test setup: ext helper payload did not execute"
    sentinel.unlink()

    recorded = Recorded(monkeypatch)
    recorded.install()
    details = validate_remote_state(repo, remote="evil", branch="main")["details"]

    assert details["error"] == "remote_url_rejected"
    assert details["remote_url"] is None
    assert details["remote_exists"] is None
    assert details["in_sync"] is None
    assert not sentinel.exists(), "remote helper payload must never execute"
    assert not [argv for argv, _ in recorded.calls if "ls-remote" in argv]


def test_remote_state_timeout_is_bounded_and_handled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, bare, _ = make_synced(tmp_path)
    original = subprocess.run
    seen_timeouts: list[object] = []

    def timing_out(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        argv = args[0]
        assert isinstance(argv, list)
        if "ls-remote" in argv:
            seen_timeouts.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(cmd=argv, timeout=0.25)
        return original(*args, **kwargs)

    monkeypatch.setattr(git_validator.subprocess, "run", timing_out)
    details = validate_remote_state(repo, remote="origin", branch="main", timeout=0.25)["details"]

    assert seen_timeouts == [0.25]
    assert details["error"] == "git_command_timed_out"
    assert details["remote_sha"] is None
    assert details["remote_exists"] is None
    assert details["in_sync"] is None
    assert bare.exists()


@pytest.mark.parametrize("timeout", [0, -1, 30.5, 10**9, "5", True, float("nan"), float("inf")])
def test_remote_state_timeout_must_be_bounded(tmp_path: Path, timeout: object) -> None:
    repo, _, _ = make_synced(tmp_path)
    with pytest.raises(ValidatorError):
        validate_remote_state(repo, remote="origin", branch="main", timeout=timeout)  # type: ignore[arg-type]


def test_remote_state_uses_fixed_argv_and_sanitized_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, bare, _ = make_synced(tmp_path)
    recorded = Recorded(monkeypatch)
    recorded.install()

    details = validate_remote_state(repo, remote="origin", branch="main")["details"]
    assert details["in_sync"] is True

    probes = [(argv, kwargs) for argv, kwargs in recorded.calls if "ls-remote" in argv]
    assert len(probes) == 1
    argv, kwargs = probes[0]
    assert argv[1:3] == ["-c", "credential.helper="]
    assert argv[3] == "-C"
    assert argv[4] == os.path.realpath(repo)
    assert argv[5:] == ["ls-remote", "--heads", bare.as_uri(), "refs/heads/main"]

    assert kwargs.get("shell", False) is False
    assert kwargs.get("timeout") == 5.0
    assert kwargs.get("stdin") == subprocess.DEVNULL
    env = kwargs.get("env")
    assert isinstance(env, dict)
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "HOME" not in env
    assert "file" in env["GIT_ALLOW_PROTOCOL"].split(":")
    assert env["GIT_SSH_COMMAND"].startswith("ssh -oBatchMode=yes")

    forbidden = {"fetch", "push", "pull", "clone", "submodule"}
    for call_argv, _ in recorded.calls:
        assert call_argv[0] == "git"
        assert not forbidden.intersection(call_argv)
        subcommand = call_argv[call_argv.index("-C") + 2]
        assert subcommand in {"remote", "ls-remote", "rev-parse", "symbolic-ref"}


def test_push_state_behavior_unchanged_and_does_not_probe_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _, sha = make_synced(tmp_path)
    recorded = Recorded(monkeypatch)
    recorded.install()

    details = validate_push_state(repo, repo=".", remote="origin", branch="main")["details"]
    assert details["operation"] == "push_state"
    assert details["local_sha"] == sha
    assert details["remote_tracking_sha"] == sha
    assert details["tracking_exists"] is True
    assert details["in_sync"] is True
    assert details["error"] is None
    assert not [argv for argv, _ in recorded.calls if "ls-remote" in argv]


def test_remote_state_rejects_symlink_and_traversal_escape(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    init_repo(repo)
    outside = tmp_path / "outside-repo"
    init_repo(outside)
    (repo / "repo-link").symlink_to(outside, target_is_directory=True)

    for bad_repo in ("../outside-repo", str(outside), "repo-link"):
        with pytest.raises(ValidatorError):
            validate_remote_state(repo, repo=bad_repo, remote="origin", branch="main")
        with pytest.raises(ValidatorError):
            repository_identity(repo, repo=bad_repo)


def test_repository_identity_plain_repo(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    init_repo(repo)
    details = repository_identity(repo, repo=".")

    assert details["is_repo"] is True
    assert details["is_bare"] is False
    assert details["is_worktree"] is False
    assert details["toplevel"] == os.path.realpath(repo)
    assert details["git_dir"] == os.path.realpath(repo / ".git")
    assert details["common_dir"] == details["git_dir"]
    assert details["worktree_root"] is None
    assert details["error"] is None


def test_repository_identity_linked_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    init_repo(repo)
    worktree = repo / "linked"
    git(repo, "worktree", "add", "-q", "-b", "linked-branch", str(worktree))

    details = repository_identity(repo, repo="linked")
    assert details["is_repo"] is True
    assert details["is_bare"] is False
    assert details["is_worktree"] is True
    assert details["toplevel"] == os.path.realpath(worktree)
    assert details["worktree_root"] == os.path.realpath(worktree)
    assert details["git_dir"] != details["common_dir"]
    assert details["common_dir"] == os.path.realpath(repo / ".git")
    assert details["error"] is None


def test_repository_identity_bare_and_non_repo(tmp_path: Path) -> None:
    bare = init_bare(tmp_path / "remote.git")
    bare_details = repository_identity(bare, repo=".")
    assert bare_details["is_repo"] is True
    assert bare_details["is_bare"] is True
    assert bare_details["is_worktree"] is False
    assert bare_details["toplevel"] is None
    assert bare_details["worktree_root"] is None
    assert bare_details["git_dir"] == os.path.realpath(bare)

    plain = tmp_path / "plain"
    plain.mkdir()
    plain_details = repository_identity(plain, repo=".")
    assert plain_details["is_repo"] is False
    assert plain_details["error"] == "not_a_git_repository"

    missing_details = repository_identity(tmp_path, repo="missing")
    assert missing_details["is_repo"] is False
    assert missing_details["error"] == "repository_directory_not_found"


def test_remote_state_works_in_linked_worktree(tmp_path: Path) -> None:
    repo, _, sha = make_synced(tmp_path)
    worktree = repo / "linked"
    git(repo, "worktree", "add", "-q", "-b", "linked-branch", str(worktree))
    git(worktree, "push", "-q", "-u", "origin", "linked-branch")

    details = validate_remote_state(worktree, remote="origin", branch="linked-branch")["details"]
    assert details["local_sha"] == sha
    assert details["remote_sha"] == sha
    assert details["remote_exists"] is True
    assert details["in_sync"] is True
    assert details["error"] is None
