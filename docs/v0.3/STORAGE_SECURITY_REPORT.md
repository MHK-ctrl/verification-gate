# Storage Security Report (v0.3)

Scope: `src/verification_gate/evidence.py`, `locking.py`, `tasks.py`, and related tests.

## 1. Current integrity design (verified by tests)

| Property | Implementation | Evidence |
|---|---|---|
| Per-line authentication | HMAC-SHA256 over canonical JSON body with 32-byte key at `<state_dir>/signing.key` (mode 0600 on POSIX) | `tests/unit/test_store.py`, `tests/adversarial/test_store_tamper.py` |
| Chain continuity | `seq` monotonic from 1 + `prev_hash` = SHA-256 of previous exact line bytes; genesis 64 zeros | `test_store.py`, `test_store_tamper.py` |
| Suffix truncation detection | Signed `<log>.head` checkpoint written after every append with `{version, seq, last_hash, records, log}`; load reports truncation, deleted log, or head tamper | `tests/unit/test_store_head.py` (3 tests), tamper suite |
| Torn write refusal | append refuses if existing log has errors or lacks trailing newline | `tests/unit/test_store_platform.py`? (v0.2 tests) / `test_store.py` |
| Locking | `locking.file_lock`: `fcntl.flock` POSIX, `msvcrt.locking` Windows, no-op fallback; exclusive lock around read-modify-write and key creation | `locking.py`, store tests, Windows CI |
| Append-only | No delete/rewrite API; assessments log same chain + head | source inspection |
| Secret minimization | Commands redacted/truncated; stdout/stderr hashed only; bodies not stored by probes/response parsing | `tests/adversarial/test_secret_redaction.py`, probe tests |
| Task store | per-task JSON, atomic temp+`os.replace`, mode 0600, file lock, requirements separated from evidence, fingerprint checked | `tests/unit/test_policy.py`, `tests/integration/test_task_gate.py` |

## 2. Key rotation — NOT IMPLEMENTED

An interrupted subagent assignment for key rotation produced no code or report. Under
finish-fast rules no new rotation design was introduced.

Consequences (all remain true):

- `signing.key` is a single active key. Losing it makes the log unverifiable and appends refuse.
- Replacing it invalidates verification of existing records (HMAC mismatch) — it is not a rotation.
- No multi-epoch keyring or backup is implemented.
- A same-user attacker who can read/write both `signing.key` and the JSONL/head files can
  forge a complete history. Local HMAC is tamper-evident for accidental/partial modification,
  not tamper-proof against that attacker.

If rotation is added later it must record an explicit per-record key epoch (historical records
have no epoch), keep old keys trusted for verification only, sign new records with the active
key, and include the epoch in the head checkpoint. Do not rewrite historical lines.

## 3. Log segmentation and retention — NOT IMPLEMENTED

- One `evidence.jsonl` and one `assessments.jsonl` per project; grow without pruning.
- No segmentation, archive export, or deletion tool exists.
- Manual deletion of a suffix is now detected via the head checkpoint, but deleting both log
  and head (or deleting all but an old head) is indistinguishable from a fresh store within
  the same trust boundary.
- Reads are linear in log size; measured ~0.65 ms to verify/load 60 records (see
  `PERFORMANCE_REPORT.md`). No measured need for a database at current sizes.

## 4. Failure-mode review

| Condition | Behavior |
|---|---|
| Corrupt JSON line / bad HMAC / seq break | load returns valid prefix + error; engine does not trust stored evidence; append refuses |
| Suffix truncation / deleted log with head present | load reports head checkpoint error; append refuses |
| Head tampered / malformed | load reports signature/malformed error |
| Missing key, log exists | load error "signing key is missing"; append errors before writing |
| Missing key, empty store | append creates a new key (first use) |
| Read-only / unwritable state dir | raises `EvidenceStoreError`/OSError; CLI maps to internal error; hook fail-open with stderr |
| Concurrent writers | exclusive file lock; tests cover parallel writes |
| Clock forward/backward | timestamp-based freshness; future >60 s ignored; backward clock only makes evidence look newer/staler unpredictably — documented limitation |

## 5. Residual risks

1. Same-user attacker with write access to state dir or engine code.
2. Backup of `signing.key` is not automatic; loss is unrecoverable.
3. No retention/segmentation; unbounded disk growth over long projects.
4. Task JSON is unsigned (integrity relies on file permissions/lock, not HMAC).
5. Windows file-mode bits are not enforced (POSIX mode assertions skipped there); ACLs inherit user profile.
6. No external anchoring/attestation; `head` lives beside the log.

## 6. Tests run for this report

```text
.venv/bin/pytest tests/unit/test_store.py tests/unit/test_store_head.py \
  tests/adversarial/test_store_tamper.py tests/unit/test_policy.py -o addopts="" -q
```

All passed as part of the final integrated suite (count in `EXECUTION_REPORT.md`).
