"""Tamper-evident local evidence store (HMAC-SHA256 + hash chain, file-locked)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .locking import file_lock
from .models import (
    EVIDENCE_TYPES,
    SCHEMA_VERSION,
    Provenance,
    canonical_json,
    isoformat_z,
    parse_timestamp,
    utcnow,
)
from .schema import SchemaValidationError, validate_instance

GENESIS_HASH = "0" * 64


def _log_lines(text: str) -> list[str]:
    """Split JSONL on LF only (not str.splitlines, which also splits U+2028/U+0085)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


class EvidenceStoreError(RuntimeError):
    """Raised for store I/O, integrity, or key errors."""


def default_state_dir() -> Path:
    env = os.environ.get("VERIFICATION_GATE_STATE_DIR")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return base / "verification-gate"


def project_id_for(root: Path) -> str:
    resolved = os.path.realpath(os.fspath(root))
    return hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]


_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(authorization\s*:\s*(?:bearer|token|basic)\s+)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:--password|--passwd|--token|--api-key|--apikey|--secret)(?:=|\s+))\S+"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)(\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|ACCESS_KEY)[A-Z0-9_]*=)\S+"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@"), r"\1[REDACTED]@"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED]"),
]


def redact_secrets(text: str) -> str:
    """Best-effort redaction of common credential shapes before storing command text."""
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


@dataclass
class LoadResult:
    records: list[dict[str, Any]]
    errors: list[str]


class _ChainLog:
    """Append-only signed hash-chained JSONL log. Caller must hold the store lock."""

    def __init__(self, path: Path, key_path: Path):
        self.path = path
        self.key_path = key_path
        self.head_path = path.with_name(path.name + ".head")

    def _write_head(self, key: bytes, *, seq: int, last_hash: str, records: int) -> None:
        body = {
            "version": 1,
            "seq": seq,
            "last_hash": last_hash,
            "records": records,
            "log": self.path.name,
        }
        signature = hmac.new(key, canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()
        payload = canonical_json({"body": body, "signature": signature})
        tmp = self.head_path.with_name(f"{self.head_path.name}.{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.head_path)

    def _verify_head(self, key: bytes, records: list[dict[str, Any]]) -> str | None:
        if not self.head_path.exists():
            if records:
                return "head checkpoint is missing for a non-empty log (truncation detection unavailable)"
            return None
        try:
            raw = self.head_path.read_text(encoding="utf-8").strip()
            envelope = json.loads(raw)
            body = envelope["body"]
            signature = envelope["signature"]
            expected = hmac.new(key, canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()
            if not isinstance(body, dict) or not hmac.compare_digest(expected, signature):
                return "head checkpoint signature mismatch"
            if body.get("version") != 1 or body.get("log") != self.path.name:
                return "head checkpoint is for a different log"
            if body.get("records") != len(records):
                return "log record count does not match the head checkpoint (suffix truncation?)"
            if records:
                if body.get("seq") != records[-1].get("seq"):
                    return "head checkpoint sequence mismatch (suffix truncation?)"
                last_line_hash = hashlib.sha256(
                    _log_lines(self.path.read_text(encoding="utf-8"))[-1].encode("utf-8")
                ).hexdigest()
                if body.get("last_hash") != last_line_hash:
                    return "head checkpoint hash mismatch (suffix truncation?)"
            elif body.get("records") not in (0, None):
                return "head checkpoint expects records but log is empty"
        except (OSError, ValueError, TypeError, KeyError):
            return "head checkpoint is malformed"
        return None

    def _read_key(self, *, create: bool) -> bytes:
        if create:
            self.key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # The key is shared by every project under this state directory, so
            # serialize first-time creation with a state-level lock as well as the
            # per-project lock held by the caller. Lock order is always
            # project lock -> key lock.
            lock_path = self.key_path.with_name(self.key_path.name + ".lock")
            with open(lock_path, "a+b") as lock_handle, file_lock(lock_handle):
                if not self.key_path.exists():
                    fd = os.open(
                        self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                    )
                    with os.fdopen(fd, "wb") as key_handle:
                        key_handle.write(secrets.token_bytes(32))
                        key_handle.flush()
                        os.fsync(key_handle.fileno())
        try:
            st = self.key_path.stat()
        except FileNotFoundError as exc:
            raise EvidenceStoreError("signing key is missing; cannot verify evidence log") from exc
        if not os.path.isfile(self.key_path) or st.st_size < 32:
            raise EvidenceStoreError("signing key is malformed")
        if os.name != "nt" and stat.S_IMODE(st.st_mode) & 0o077:
            raise EvidenceStoreError(
                "signing key permissions are too open; expected mode 0600 (run chmod 600)"
            )
        key = self.key_path.read_bytes()
        if len(key) < 32:
            raise EvidenceStoreError("signing key is malformed")
        return key

    def load(self, verify_key: bool = True) -> LoadResult:
        if not self.path.exists():
            if self.head_path.exists():
                return LoadResult([], ["log file is missing but a head checkpoint exists"])
            return LoadResult([], [])
        try:
            key = self._read_key(create=False) if verify_key else None
        except EvidenceStoreError as exc:
            return LoadResult([], [str(exc)])
        records: list[dict[str, Any]] = []
        expected_seq = 1
        expected_prev = GENESIS_HASH
        try:
            raw_lines = _log_lines(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            return LoadResult([], [f"cannot read log: {exc}"])
        for idx, line in enumerate(raw_lines, start=1):
            try:
                envelope = json.loads(line)
                if not isinstance(envelope, dict) or set(envelope) != {"body", "signature"}:
                    raise ValueError("malformed envelope")
                body = envelope["body"]
                signature = envelope["signature"]
                if not isinstance(body, dict) or not isinstance(signature, str):
                    raise ValueError("malformed envelope fields")
                if body.get("seq") != expected_seq or body.get("prev_hash") != expected_prev:
                    raise ValueError("sequence or hash chain mismatch")
                if key is None:
                    raise ValueError("signing key unavailable")
                expected_sig = hmac.new(key, canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(expected_sig, signature):
                    raise ValueError("HMAC signature mismatch")
                records.append(body)
                expected_seq += 1
                expected_prev = hashlib.sha256(line.encode("utf-8")).hexdigest()
            except (ValueError, TypeError, KeyError) as exc:
                return LoadResult(records, [f"line {idx}: {exc}; log truncated at last valid record"])
        if key is not None:
            head_error = self._verify_head(key, records)
            if head_error:
                return LoadResult(records, [head_error])
        return LoadResult(records, [])

    def append(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self._read_key(create=True)
        existing = self.load(verify_key=True)
        if existing.errors:
            raise EvidenceStoreError("refusing to append: existing log failed integrity check: " + existing.errors[0])
        if existing.records:
            last = existing.records[-1]
            seq = int(last["seq"]) + 1
            raw_text = self.path.read_text(encoding="utf-8")
            if not raw_text.endswith("\n"):
                raise EvidenceStoreError("refusing to append: evidence log is missing its trailing newline")
            last_line = _log_lines(raw_text)[-1]
            prev_hash = hashlib.sha256(last_line.encode("utf-8")).hexdigest()
        else:
            seq = 1
            prev_hash = GENESIS_HASH
        body = dict(payload)
        body["seq"] = seq
        body["prev_hash"] = prev_hash
        signature = hmac.new(key, canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()
        line = canonical_json({"body": body, "signature": signature})
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self._write_head(
            key,
            seq=seq,
            last_hash=hashlib.sha256(line.encode("utf-8")).hexdigest(),
            records=seq,
        )
        return body


class EvidenceStore:
    """Project-scoped evidence and assessment store.

    Layout under ``state_dir``::

        signing.key                       HMAC key (0600), shared across projects
        projects/<project_id>/evidence.jsonl
        projects/<project_id>/assessments.jsonl
        projects/<project_id>/store.lock
    """

    def __init__(self, state_dir: Path | None = None, project_root: Path | None = None):
        self.state_dir = Path(state_dir) if state_dir is not None else default_state_dir()
        self.project_root = Path(os.path.realpath(os.fspath(project_root or Path.cwd())))
        self.project_id = project_id_for(self.project_root)
        self.project_dir = self.state_dir / "projects" / self.project_id
        self.key_path = self.state_dir / "signing.key"
        self.evidence_path = self.project_dir / "evidence.jsonl"
        self.assessments_path = self.project_dir / "assessments.jsonl"
        self._evidence_log = _ChainLog(self.evidence_path, self.key_path)
        self._assessments_log = _ChainLog(self.assessments_path, self.key_path)

    @contextmanager
    def _locked(self, *, create: bool = True) -> Iterator[None]:
        if create:
            self.project_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.project_dir / "store.lock"
        if not create and not lock_path.exists():
            yield
            return
        with open(lock_path, "a+b") as handle, file_lock(handle):
            yield

    # -- evidence ---------------------------------------------------------
    def append(
        self,
        *,
        type: str,
        details: dict[str, Any],
        provenance: str = Provenance.OBSERVED_TOOL_RESULT.value,
        origin: str = "unknown",
        observed_at: datetime | str | None = None,
        expires_at: datetime | str | None = None,
        session_id: str | None = None,
        tool_use_id: str | None = None,
        agent_id: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        if type not in EVIDENCE_TYPES:
            raise ValueError(f"unsupported evidence type: {type}")
        if provenance not in {p.value for p in Provenance}:
            raise ValueError(f"unsupported provenance: {provenance}")
        if not isinstance(details, dict):
            raise ValueError("details must be an object")
        if len(details) > 40:
            raise ValueError("details has too many properties")
        if notes is not None and len(notes) > 1000:
            raise ValueError("notes exceeds 1000 characters")
        if observed_at is None:
            observed_dt = utcnow()
        elif isinstance(observed_at, str):
            observed_dt = parse_timestamp(observed_at)
        else:
            observed_dt = observed_at
        expires_iso: str | None = None
        if expires_at is not None:
            expires_dt = parse_timestamp(expires_at) if isinstance(expires_at, str) else expires_at
            expires_iso = isoformat_z(expires_dt)
        now = utcnow()
        record: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "evidence_id": "ev_" + secrets.token_hex(12),
            "recorded_at": isoformat_z(now),
            "observed_at": isoformat_z(observed_dt),
            "expires_at": expires_iso,
            "project_id": self.project_id,
            "type": type,
            "provenance": provenance,
            "origin": origin[:120],
            "session_id": session_id,
            "tool_use_id": tool_use_id,
            "agent_id": agent_id,
            "notes": notes,
            "details": details,
        }
        # Validate the payload (seq/prev_hash are added by the log and validated on load).
        probe = dict(record)
        probe.update({"seq": 1, "prev_hash": GENESIS_HASH})
        try:
            validate_instance("evidence-record", probe)
            canonical_json(record)
        except SchemaValidationError as exc:
            raise ValueError(f"invalid evidence record: {exc}") from exc
        except (TypeError, ValueError) as exc:
            raise ValueError(f"evidence details are not JSON-serializable: {exc}") from exc
        with self._locked():
            body = self._evidence_log.append(record)
        return body

    def load(self, *, verify: bool = True) -> LoadResult:
        with self._locked(create=False):
            result = self._evidence_log.load(verify_key=verify)
        return LoadResult([r for r in result.records], result.errors)

    def get(self, evidence_id: str) -> dict[str, Any] | None:
        if not isinstance(evidence_id, str) or not re.fullmatch(r"ev_[0-9a-f]{16,64}", evidence_id):
            return None
        result = self.load()
        if result.errors:
            return None
        for record in reversed(result.records):
            if record.get("evidence_id") == evidence_id:
                return {k: v for k, v in record.items()}
        return None

    def recent(self, *, limit: int = 20, session_id: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        records = self.load().records
        if session_id is not None:
            records = [r for r in records if r.get("session_id") == session_id]
        return list(reversed(records[-limit:]))

    # -- assessments ------------------------------------------------------
    def save_assessment(self, assessment: dict[str, Any]) -> None:
        validate_instance("claim-assessment", assessment)
        with self._locked():
            self._assessments_log.append(assessment)

    def get_assessment(self, claim_id: str) -> dict[str, Any] | None:
        if not isinstance(claim_id, str) or not re.fullmatch(r"claim_[0-9a-f]{16,32}", claim_id):
            return None
        with self._locked(create=False):
            result = self._assessments_log.load(verify_key=True)
        if result.errors:
            return None
        for body in reversed(result.records):
            payload = {k: v for k, v in body.items() if k not in ("seq", "prev_hash")}
            if payload.get("claim_id") == claim_id:
                return payload
        return None

    def load_assessments(self, *, session_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._locked(create=False):
            result = self._assessments_log.load(verify_key=True)
        out: list[dict[str, Any]] = []
        for body in reversed(result.records):
            payload = {k: v for k, v in body.items() if k not in ("seq", "prev_hash")}
            if session_id is not None and payload.get("session_id") != session_id:
                continue
            out.append(payload)
            if len(out) >= limit:
                break
        return out

    def integrity_errors(self) -> list[str]:
        with self._locked(create=False):
            e = self._evidence_log.load(verify_key=True).errors
            a = self._assessments_log.load(verify_key=True).errors
        return e + a
