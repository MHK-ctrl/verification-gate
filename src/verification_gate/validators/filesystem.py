"""Filesystem validators: existence, entry type, size and SHA-256 within an allowed root."""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..models import Provenance, isoformat_z

MAX_HASH_BYTES = 512 * 1024 * 1024
_CHUNK = 1024 * 1024


class ValidatorError(ValueError):
    """Invalid validator input (path traversal, malformed argument, etc.)."""


def _now() -> str:
    return isoformat_z(datetime.now(UTC))


def _item(details: dict[str, Any], origin: str) -> dict[str, Any]:
    return {
        "evidence_id": "val_" + secrets.token_hex(12),
        "type": "filesystem",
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


def _within(root_real: str, target: str) -> bool:
    try:
        return os.path.commonpath([root_real, target]) == root_real
    except ValueError:
        return False


def resolve_path(root: Path, path: str) -> tuple[Path, Path]:
    """Resolve ``path`` relative to ``root`` without allowing escape via ``..`` or symlinks.

    Returns ``(root_real, resolved_lexical_path)``. The final component is intentionally not
    resolved so a symlink can be reported as such instead of silently followed.
    """
    if not isinstance(path, str) or not path or "\x00" in path or len(path) > 1024:
        raise ValidatorError("invalid path")
    root_real = os.path.realpath(os.fspath(root))
    candidate = Path(path)
    if candidate.is_absolute():
        joined = os.fspath(candidate)
    else:
        parts = candidate.parts
        if any(part == ".." for part in parts):
            raise ValidatorError("path traversal ('..') is not allowed")
        joined = os.path.join(root_real, *parts)
    parent = os.path.dirname(os.path.normpath(joined))
    leaf = os.path.basename(os.path.normpath(joined))
    if leaf in ("", ".", ".."):
        raise ValidatorError("path must identify an entry inside the allowed root")
    parent_real = os.path.realpath(parent)
    resolved = os.path.join(parent_real, leaf)
    if not _within(root_real, resolved):
        raise ValidatorError("path resolves outside the allowed root")
    return Path(root_real), Path(resolved)


def _hash_regular_file(path: Path, *, max_bytes: int = MAX_HASH_BYTES) -> tuple[str | None, str | None]:
    """Hash a regular file without following a final symlink. Returns (sha256, error)."""
    try:
        pre = os.lstat(path)
    except OSError as exc:
        return None, f"open_failed:{exc.__class__.__name__}"
    if stat.S_ISLNK(pre.st_mode):
        return None, "symlink_not_followed"
    if not stat.S_ISREG(pre.st_mode):
        return None, "not_a_regular_file"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        return None, f"open_failed:{exc.__class__.__name__}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not_a_regular_file"
        if st.st_size > max_bytes:
            return None, "file_too_large_to_hash"
        digest = hashlib.sha256()
        remaining = max_bytes + 1
        with os.fdopen(fd, "rb", closefd=False) as handle:
            while True:
                chunk = handle.read(_CHUNK)
                if not chunk:
                    break
                remaining -= len(chunk)
                if remaining <= 0:
                    return None, "file_too_large_to_hash"
                digest.update(chunk)
        return digest.hexdigest(), None
    except OSError as exc:
        return None, f"read_failed:{exc.__class__.__name__}"
    finally:
        os.close(fd)


def validate_filesystem(root: Path, path: str, *, hash_file: bool = False, origin: str = "validator:filesystem") -> dict[str, Any]:
    """Observe filesystem state for a path contained in ``root``."""
    _, resolved = resolve_path(root, path)
    details: dict[str, Any] = {
        "path": path,
        "exists": None,
        "entry_type": "unknown",
        "size_bytes": None,
        "sha256": None,
        "error": None,
    }
    try:
        st = os.lstat(resolved)
    except FileNotFoundError:
        details.update(exists=False, entry_type="missing")
        return _item(details, origin)
    except PermissionError:
        details.update(exists=None, entry_type="unknown", error="permission_denied")
        return _item(details, origin)
    except OSError as exc:
        details.update(exists=None, entry_type="unknown", error=f"lstat_failed:{exc.__class__.__name__}")
        return _item(details, origin)

    details["exists"] = True
    if stat.S_ISLNK(st.st_mode):
        details["entry_type"] = "symlink"
        details["size_bytes"] = st.st_size
    elif stat.S_ISDIR(st.st_mode):
        details["entry_type"] = "directory"
    elif stat.S_ISREG(st.st_mode):
        details["entry_type"] = "file"
        details["size_bytes"] = st.st_size
        if hash_file:
            sha, error = _hash_regular_file(resolved)
            details["sha256"] = sha
            details["error"] = error
    else:
        details["entry_type"] = "other"
    return _item(details, origin)
