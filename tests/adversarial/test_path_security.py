"""Adversarial path-containment, symlink and filesystem-validator tests."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
from conftest import Env

from verification_gate.engine import ClaimInputError
from verification_gate.validators import ValidatorError, validate_filesystem
from verification_gate.validators.filesystem import _hash_regular_file, resolve_path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("path", ["../outside.txt", "sub/../../outside.txt", "..", "a/../b", "./../outside"])
def test_relative_dotdot_paths_rejected(env: Env, path: str) -> None:
    (env.tmp / "outside.txt").write_text("outside marker", encoding="utf-8")
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": path})
    with pytest.raises(ValidatorError):
        validate_filesystem(env.root, path)
    with pytest.raises(ValidatorError):
        resolve_path(env.root, path)


def test_scope_target_traversal_rejected(env: Env) -> None:
    (env.tmp / "outside.txt").write_text("outside marker", encoding="utf-8")
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={}, scope={"target": "../outside.txt"})


@pytest.mark.parametrize(
    "kind", ["outside", "dotdot_escape", "parent_dir", "file_as_root", "nul", "missing_dir"]
)
def test_scope_root_escape_and_invalid_roots_rejected(env: Env, kind: str) -> None:
    outside = env.tmp / "outside-project"
    outside.mkdir()
    (outside / "x.txt").write_text("x", encoding="utf-8")
    (env.root / "file.txt").write_text("x", encoding="utf-8")

    if kind == "outside":
        raw = str(outside)
    elif kind == "dotdot_escape":
        raw = "../outside-project"
    elif kind == "parent_dir":
        raw = str(env.tmp)
    elif kind == "file_as_root":
        raw = str(env.root / "file.txt")
    elif kind == "nul":
        raw = str(env.root) + "\x00evil"
    else:
        raw = "does-not-exist"

    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "x.txt"}, scope={"root": raw})


def test_sibling_prefix_lookalike_root_rejected(env: Env) -> None:
    sibling = env.tmp / "project-evil"
    sibling.mkdir()
    (sibling / "x.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "x.txt"}, scope={"root": str(sibling)})


def test_scope_root_inside_project_is_allowed(env: Env) -> None:
    sub = env.root / "sub"
    sub.mkdir()
    (sub / "inside.txt").write_text("ok", encoding="utf-8")
    assessment = env.claim("file_exists", parameters={"path": "inside.txt"}, scope={"root": "sub"})
    assert assessment["status"] == "VERIFIED"


def test_symlinked_scope_root_to_outside_rejected(env: Env) -> None:
    outside = env.tmp / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("x", encoding="utf-8")
    (env.root / "escape-link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "x.txt"}, scope={"root": "escape-link"})


def test_absolute_path_outside_root_rejected(env: Env) -> None:
    outside = env.tmp / "outside.txt"
    outside.write_text("outside marker", encoding="utf-8")
    for raw in (str(outside), str(env.root / ".." / "outside.txt")):
        with pytest.raises(ClaimInputError):
            env.claim("file_exists", parameters={"path": raw})
        with pytest.raises(ValidatorError):
            validate_filesystem(env.root, raw)


def test_symlink_to_outside_file_is_contradicted_and_never_leaks_content(env: Env) -> None:
    marker = "OUTSIDE_FILE_SECRET_MARKER_7f3a"
    outside = env.tmp / "outside.txt"
    outside.write_text(marker, encoding="utf-8")
    outside_sha = sha256_file(outside)
    (env.root / "link.txt").symlink_to(outside)

    observation = validate_filesystem(env.root, "link.txt", hash_file=True)
    details = observation["details"]
    assert details["exists"] is True
    assert details["entry_type"] == "symlink"
    assert details["sha256"] is None
    assert marker not in json.dumps(observation)

    exists_claim = env.claim("file_exists", parameters={"path": "link.txt"})
    assert exists_claim["status"] == "CONTRADICTED"
    assert "symlink" in exists_claim["reason"]
    assert marker not in json.dumps(exists_claim)

    hash_claim = env.claim("file_hash_matches", parameters={"path": "link.txt", "sha256": outside_sha})
    assert hash_claim["status"] == "CONTRADICTED"
    assert marker not in json.dumps(hash_claim)
    assert outside_sha not in json.dumps(hash_claim)


def test_symlinked_parent_escaping_root_rejected(env: Env) -> None:
    outside_dir = env.tmp / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "file.txt").write_text("outside", encoding="utf-8")
    (env.root / "linkdir").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "linkdir/file.txt"})
    with pytest.raises(ValidatorError):
        validate_filesystem(env.root, "linkdir/file.txt")


def test_symlink_inside_root_is_still_not_a_regular_file(env: Env) -> None:
    real = env.root / "real.txt"
    real.write_text("inside content", encoding="utf-8")
    real_sha = sha256_file(real)
    (env.root / "link.txt").symlink_to("real.txt")

    observation = validate_filesystem(env.root, "link.txt", hash_file=True)
    assert observation["details"]["entry_type"] == "symlink"
    assert observation["details"]["sha256"] is None

    exists_claim = env.claim("file_exists", parameters={"path": "link.txt"})
    assert exists_claim["status"] == "CONTRADICTED"
    hash_claim = env.claim("file_hash_matches", parameters={"path": "link.txt", "sha256": real_sha})
    assert hash_claim["status"] == "CONTRADICTED"


def test_broken_symlink_reported_as_symlink_not_file(env: Env) -> None:
    (env.root / "broken.txt").symlink_to("does-not-exist.txt")
    observation = validate_filesystem(env.root, "broken.txt")
    assert observation["details"]["exists"] is True
    assert observation["details"]["entry_type"] == "symlink"
    assessment = env.claim("file_exists", parameters={"path": "broken.txt"})
    assert assessment["status"] == "CONTRADICTED"


def test_directory_is_not_a_regular_file(env: Env) -> None:
    (env.root / "dir").mkdir()
    for path in ("dir", "."):
        assessment = env.claim("file_exists", parameters={"path": path})
        assert assessment["status"] == "CONTRADICTED"
        assert "directory" in assessment["reason"]


def test_missing_file_is_contradicted(env: Env) -> None:
    exists = env.claim("file_exists", parameters={"path": "missing.txt"})
    assert exists["status"] == "CONTRADICTED"
    assert exists["requirements"] == {"path_exists": "contradicted", "regular_file": "contradicted"}

    hashed = env.claim("file_hash_matches", parameters={"path": "missing.txt", "sha256": "0" * 64})
    assert hashed["status"] == "CONTRADICTED"


def test_file_hash_match_mismatch_and_case_insensitive_sha(env: Env) -> None:
    (env.root / "artifact.bin").write_bytes(b"verified content\n")
    digest = sha256_file(env.root / "artifact.bin")

    ok = env.claim("file_hash_matches", parameters={"path": "artifact.bin", "sha256": digest})
    assert ok["status"] == "VERIFIED"
    upper = env.claim("file_hash_matches", parameters={"path": "artifact.bin", "sha256": digest.upper()})
    assert upper["status"] == "VERIFIED"
    bad = env.claim("file_hash_matches", parameters={"path": "artifact.bin", "sha256": "0" * 64})
    assert bad["status"] == "CONTRADICTED"
    assert "mismatch" in bad["reason"].lower()

    empty = env.root / "empty.bin"
    empty.write_bytes(b"")
    empty_sha = hashlib.sha256(b"").hexdigest()
    assert (
        env.claim("file_hash_matches", parameters={"path": "empty.bin", "sha256": empty_sha})["status"]
        == "VERIFIED"
    )


def test_unreadable_file_hash_is_partial_not_verified(env: Env) -> None:
    if sys.platform == "win32":
        pytest.skip("chmod does not block reads on Windows")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("running as root: permission bits do not block reads")
    secret = env.root / "unreadable.txt"
    secret.write_text("content", encoding="utf-8")
    digest = sha256_file(secret)
    secret.chmod(0)
    try:
        exists = env.claim("file_exists", parameters={"path": "unreadable.txt"})
        assert exists["status"] == "VERIFIED"
        hashed = env.claim(
            "file_hash_matches", parameters={"path": "unreadable.txt", "sha256": digest}
        )
        assert hashed["status"] == "PARTIAL"
        assert hashed["requirements"] == {
            "regular_file_exists": "satisfied",
            "sha256_matches": "incomplete",
        }
    finally:
        secret.chmod(0o600)


def test_nul_and_overlong_paths_rejected(env: Env) -> None:
    with pytest.raises(ValidatorError):
        validate_filesystem(env.root, "a\x00b")
    with pytest.raises(ValidatorError):
        resolve_path(env.root, "a" * 1025)
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={"path": "a\x00b"})


def test_file_claim_without_path_or_target_rejected(env: Env) -> None:
    with pytest.raises(ClaimInputError):
        env.claim("file_exists", parameters={})


def test_hash_helper_enforces_size_cap_and_no_follow(tmp_path: Path) -> None:
    small = tmp_path / "small.bin"
    small.write_bytes(b"12345")
    digest, error = _hash_regular_file(small, max_bytes=4)
    assert digest is None and error == "file_too_large_to_hash"
    digest, error = _hash_regular_file(small, max_bytes=5)
    assert digest == hashlib.sha256(b"12345").hexdigest() and error is None

    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    link = tmp_path / "link.bin"
    link.symlink_to(outside)
    digest, error = _hash_regular_file(link)
    assert digest is None
    assert error in ("symlink_not_followed",) or error.startswith("open_failed:")
