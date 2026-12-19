"""Adversarial tests for read-only git validators and push/repo state claims."""

from __future__ import annotations

import json
import subprocess

import pytest
from conftest import Env, git, init_repo, proc_details

from verification_gate.engine import ClaimInputError
from verification_gate.schema import SchemaValidationError
from verification_gate.validators import (
    ValidatorError,
    validate_commit_exists,
    validate_push_state,
    validate_repository_state,
)
from verification_gate.validators import git as git_validator


def test_git_commit_exists_missing_and_non_repo(env: Env) -> None:
    sha = init_repo(env.root)
    full = env.claim("git_commit_exists", parameters={"commit": sha})
    assert full["status"] == "VERIFIED"

    short = env.claim("git_commit_exists", parameters={"commit": sha[:12]})
    assert short["status"] == "VERIFIED"

    missing = env.claim("git_commit_exists", parameters={"commit": "deadbeef" * 5})
    assert missing["status"] == "CONTRADICTED"

    plain_env = Env(env.tmp / "non-repo")
    plain = plain_env.claim("git_commit_exists", parameters={"commit": "deadbeef"})
    assert plain["status"] == "UNVERIFIED"


def test_git_changes_committed_requires_clean_worktree(env: Env) -> None:
    init_repo(env.root)
    assert env.claim("git_changes_committed")["status"] == "VERIFIED"

    # Staged-but-uncommitted change must contradict a "changes committed" claim.
    (env.root / "staged.txt").write_text("staged\n", encoding="utf-8")
    git(env.root, "add", "staged.txt")
    staged = env.claim("git_changes_committed")
    assert staged["status"] == "CONTRADICTED"
    assert "staged=1" in staged["reason"]

    git(env.root, "commit", "-q", "-m", "add staged file")
    assert env.claim("git_changes_committed")["status"] == "VERIFIED"

    # Unstaged modification.
    (env.root / "file.txt").write_text("modified\n", encoding="utf-8")
    unstaged = env.claim("git_changes_committed")
    assert unstaged["status"] == "CONTRADICTED"
    git(env.root, "checkout", "--", "file.txt")

    # Untracked file.
    (env.root / "untracked.txt").write_text("untracked\n", encoding="utf-8")
    untracked = env.claim("git_changes_committed")
    assert untracked["status"] == "CONTRADICTED"
    (env.root / "untracked.txt").unlink()
    assert env.claim("git_changes_committed")["status"] == "VERIFIED"


def test_git_changes_committed_commit_must_be_on_current_branch(env: Env) -> None:
    sha = init_repo(env.root)
    git(env.root, "checkout", "-q", "-b", "other")
    (env.root / "other.txt").write_text("other\n", encoding="utf-8")
    git(env.root, "add", "other.txt")
    git(env.root, "commit", "-q", "-m", "other branch commit")
    other_sha = git(env.root, "rev-parse", "HEAD").stdout.strip()
    git(env.root, "checkout", "-q", "main")

    on_main = env.claim("git_changes_committed", parameters={"commit": sha})
    assert on_main["status"] == "VERIFIED"

    not_on_main = env.claim("git_changes_committed", parameters={"commit": other_sha})
    assert not_on_main["status"] == "CONTRADICTED"
    assert "not contained" in not_on_main["reason"] or "not on" in not_on_main["reason"].lower()

    nonexistent = env.claim("git_changes_committed", parameters={"commit": "cafe" * 10})
    assert nonexistent["status"] == "CONTRADICTED"


def test_git_changes_committed_non_repo_is_unverified(env: Env) -> None:
    plain_env = Env(env.tmp / "non-repo")
    assessment = plain_env.claim("git_changes_committed")
    assert assessment["status"] == "UNVERIFIED"
    assert "repositor" in assessment["reason"].lower()

    state = validate_repository_state(plain_env.root, repo=".")
    assert state["details"]["is_repo"] is False
    assert state["details"]["error"] == "not_a_git_repository"


def test_git_changes_pushed_verified_with_observed_push_and_tracking_state(env: Env) -> None:
    sha = init_repo(env.root)
    bare = env.tmp / "remote.git"
    git(env.tmp, "init", "--bare", "-q", str(bare))
    git(env.root, "remote", "add", "origin", str(bare))
    push = git(env.root, "-c", "protocol.file.allow=always", "push", "-q", "-u", "origin", "main")
    assert push.returncode == 0

    state = validate_push_state(env.root, repo=".", remote="origin", branch="main")
    assert state["details"]["tracking_exists"] is True
    assert state["details"]["in_sync"] is True
    assert state["details"]["local_sha"] == sha

    no_push_obs = env.claim(
        "git_changes_pushed", parameters={"remote": "origin", "branch": "main"}
    )
    assert no_push_obs["status"] == "PARTIAL"
    assert no_push_obs["missing_evidence"] == ["push_confirmed"]

    observed = env.record(
        "process",
        proc_details(
            command="git push origin main",
            command_kind="git_push",
            git_remote="origin",
            git_branch="main",
        ),
    )
    verified = env.claim(
        "git_changes_pushed",
        parameters={"remote": "origin", "branch": "main"},
        evidence=[env.ref(observed)],
    )
    assert verified["status"] == "VERIFIED"


def test_git_changes_pushed_remote_tracking_mismatch_is_contradicted(env: Env) -> None:
    sha = init_repo(env.root)
    git(env.root, "update-ref", "refs/remotes/origin/main", sha)
    (env.root / "ahead.txt").write_text("ahead\n", encoding="utf-8")
    git(env.root, "add", "ahead.txt")
    git(env.root, "commit", "-q", "-m", "local ahead commit")

    observed = env.record(
        "process",
        proc_details(
            command="git push origin main",
            command_kind="git_push",
            git_remote="origin",
            git_branch="main",
        ),
    )
    assessment = env.claim(
        "git_changes_pushed",
        parameters={"remote": "origin", "branch": "main"},
        evidence=[env.ref(observed)],
    )
    assert assessment["status"] == "CONTRADICTED"


def test_git_changes_pushed_rejected_or_pending_push_process(env: Env) -> None:
    sha = init_repo(env.root)
    git(env.root, "update-ref", "refs/remotes/origin/main", sha)

    failed = env.record(
        "process",
        proc_details(
            command="git push origin main",
            command_kind="git_push",
            git_remote="origin",
            git_branch="main",
            exit_code=1,
        ),
        age=20,
    )
    contradicted = env.claim(
        "git_changes_pushed",
        parameters={"remote": "origin", "branch": "main"},
        evidence=[env.ref(failed)],
    )
    assert contradicted["status"] == "CONTRADICTED"

    pending = env.record(
        "process",
        proc_details(
            command="git push origin main",
            command_kind="git_push",
            git_remote="origin",
            git_branch="main",
            completion="started",
            exit_code=None,
        ),
        age=5,
    )
    partial = env.claim(
        "git_changes_pushed",
        parameters={"remote": "origin", "branch": "main"},
        evidence=[env.ref(pending)],
    )
    assert partial["status"] == "PARTIAL"
    assert partial["supported"] is False


def test_git_repo_symlink_escape_and_traversal_rejected(env: Env) -> None:
    init_repo(env.root)
    outside = env.tmp / "outside-repo"
    outside_sha = init_repo(outside)
    (env.root / "repo-link").symlink_to(outside, target_is_directory=True)

    for repo in ("../outside-repo", str(outside), "repo-link"):
        with pytest.raises((ClaimInputError, SchemaValidationError)):
            env.claim(
                "git_commit_exists",
                parameters={"commit": outside_sha, "repo": repo},
            )
        with pytest.raises(ValidatorError):
            validate_commit_exists(env.root, repo=repo, commit=outside_sha)


def test_git_schema_and_validator_injection_strings_never_reach_git(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    init_repo(env.root)

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("git must not be invoked for rejected input")

    monkeypatch.setattr(git_validator, "_git", forbidden)

    for commit in ("--upload-pack=evil", "HEAD; rm -rf /", "not-hex"):
        with pytest.raises(SchemaValidationError):
            env.claim("git_commit_exists", parameters={"commit": commit})

    for repo in ("repo;rm", "repo name", "repo=evil"):
        with pytest.raises(SchemaValidationError):
            env.claim("git_commit_exists", parameters={"commit": "deadbeef", "repo": repo})

    with pytest.raises((ClaimInputError, SchemaValidationError)):
        env.claim("git_commit_exists", parameters={"commit": "deadbeef", "repo": "../escape"})

    for bad_ref in ("--upload-pack=evil", "-o", "a=b", "a b"):
        for parameters in ({"remote": bad_ref, "branch": "main"}, {"remote": "origin", "branch": bad_ref}):
            with pytest.raises(SchemaValidationError):
                env.claim("git_changes_pushed", parameters=parameters)

    # Rejected either by the JSON schema pattern (a..b, a//b) or by the validator's
    # own ref rules (main.lock); either way, git must never be invoked.
    for bad_ref in ("a..b", "a//b", "main.lock"):
        for parameters in ({"remote": bad_ref, "branch": "main"}, {"remote": "origin", "branch": bad_ref}):
            with pytest.raises((SchemaValidationError, ClaimInputError)):
                env.claim("git_changes_pushed", parameters=parameters)


def test_git_validators_use_fixed_read_only_argv_without_shell(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha = init_repo(env.root)
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    original = subprocess.run

    def recording_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        argv = args[0] if args else None
        if isinstance(argv, list) and argv and argv[0] == "git":
            calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(git_validator.subprocess, "run", recording_run)

    repo_path = env.root
    assert validate_commit_exists(repo_path, commit=sha)["details"]["exists"] is True
    assert validate_repository_state(repo_path, commit=sha)["details"]["is_repo"] is True
    assert validate_push_state(repo_path, remote="origin", branch="main")["details"]["operation"] == "push_state"
    assert calls

    allowed = {"rev-parse", "symbolic-ref", "status", "merge-base"}
    forbidden_verbs = {"fetch", "push", "pull", "clone", "ls-remote", "remote", "submodule", "config"}
    for args, kwargs in calls:
        argv = args[0]
        assert isinstance(argv, list) and argv[0] == "git"
        assert kwargs.get("shell", False) is False
        assert kwargs.get("timeout") is not None and float(kwargs["timeout"]) <= 10.0
        env_used = kwargs.get("env")
        assert isinstance(env_used, dict)
        assert env_used["GIT_TERMINAL_PROMPT"] == "0"
        assert env_used["GIT_CONFIG_NOSYSTEM"] == "1"
        assert env_used["GIT_OPTIONAL_LOCKS"] == "0"
        index = argv.index("-C")
        subcommand = argv[index + 2]
        assert subcommand in allowed, f"unexpected git subcommand: {subcommand}"
        assert not any(str(token) in forbidden_verbs for token in argv[index + 2 :])


def test_git_assessment_does_not_leak_file_contents(env: Env) -> None:
    marker = "GIT_CONTENT_MARKER_5c1f"
    init_repo(env.root)
    (env.root / "file.txt").write_text(marker, encoding="utf-8")
    assessment = env.claim("git_changes_committed")
    assert assessment["status"] == "CONTRADICTED"
    assert marker not in json.dumps(assessment)
