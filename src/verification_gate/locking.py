"""Portable advisory file locking for the evidence store and hook state.

POSIX uses :func:`fcntl.flock`; Windows uses :mod:`msvcrt`. The lock is
advisory and process-scoped; it is not a security boundary. A platform without
either primitive falls back to a no-op so the gate degrades rather than
crashing, but that fallback is reported by :func:`lock_backend`.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from typing import Any, BinaryIO

_fcntl: Any = None
try:  # POSIX
    import fcntl as _fcntl_impl

    _fcntl = _fcntl_impl
except ImportError:  # pragma: no cover - Windows
    pass

_msvcrt: Any = None
try:  # Windows
    import msvcrt as _msvcrt_impl

    _msvcrt = _msvcrt_impl
except ImportError:  # pragma: no cover - POSIX
    pass


def lock_backend() -> str:
    if _fcntl is not None:
        return "fcntl"
    if _msvcrt is not None:
        return "msvcrt"
    return "none"


@contextlib.contextmanager
def file_lock(handle: BinaryIO) -> Iterator[None]:
    """Hold an exclusive advisory lock on ``handle`` for the context duration."""
    if _fcntl is not None:
        _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX)
        try:
            yield
        finally:
            _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
        return

    if _msvcrt is not None:  # pragma: no cover - exercised on Windows CI
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        _msvcrt.locking(handle.fileno(), _msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 1)
        return

    yield