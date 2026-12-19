# Performance Report (v0.3)

Measurements taken 2026-12-19 on Apple silicon macOS, Python 3.13.0 (`.venv`), warm
editable install, temporary state dir, single process, no parallel load. These are
indicative workstation measurements, not a controlled benchmark.

## Hook handlers (in-process, advisory, `run_hook`)

Method: 30 iterations per event with documented payloads against a small temporary store.

| Event | Median | p95 |
|---|---|---|
| `PostToolUse` (Bash, pytest output) | 1.29 ms | 1.80 ms |
| `Stop` (advisory evaluation) | 1.48 ms | 1.82 ms |
| `PreCompact` (ledger build) | 2.29 ms | 2.68 ms |
| `TaskCompleted` (registered/unregistered path) | 3.10 ms | 5.00 ms |

No hook in this run performed network I/O (release probe not triggered; no HTTP probe;
no live git remote flag set).

## CLI subprocess startup

Method: 6 subprocess runs of `python -m verification_gate ...`, median/min.

| Command | Median | Min |
|---|---|---|
| `verification-gate version` | 95.9 ms | 85.2 ms |
| `verification-gate hook claude-code --event stop` | 99.4 ms | 95.8 ms |

Python interpreter/import startup dominates (~90 ms); the adapter itself adds ~1–3 ms.
Hooks configured with `timeout: 10–15` seconds in `hooks/hooks.json` are far above this.
There is no always-on background service.

## Evidence store

Method: 60 sequential `EvidenceStore.append()` calls on a fresh project log, then one `load()`.

| Operation | Result |
|---|---|
| Append (per record, includes HMAC, fsync of log + head, lock) | median 0.77 ms, p95 1.06 ms |
| `load()` verify 60 records + head checkpoint | 0.65 ms |

Append cost is dominated by `fsync` and grows with chain verification on each append
(`append` verifies the existing log first by design). For very long logs this is linear;
see `STORAGE_SECURITY_REPORT.md` (no segmentation/retention implemented).

## MCP

MCP tests spawn the real stdio server and complete initialize/list_tools/tool calls within
their pytest timeouts (16 tests in ~8 s including interpreter startups; per-test timeout 30 s).
No individual tool-latency benchmark was run in this finalization; the server calls the same
in-process engine paths measured above. Earlier v0.2 measurements were in the same range.

## Benchmark runner

111 cases (102 claims with temp git repos/files + 9 detector cases) complete in roughly a
few seconds to ~10 s locally depending on git I/O; it is a validation tool, not an
interactive path.

## Targets and verdict

| Target | Result |
|---|---|
| In-process hook < 50 ms | Met (1–3 ms medians) |
| CLI hook invocation < 250 ms | Met (~100 ms, dominated by interpreter startup) |
| Append < 5 ms for small logs | Met (0.77 ms median) |
| No unbounded network in hooks | Met by default; release probe only on `release_published` claims without recorded publication (5 s timeout) |

No measured performance blocker for ordinary development sessions. Large-log and
high-concurrency workloads were not benchmarked.
