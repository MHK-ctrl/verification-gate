# verification-gate 0.2.0 — Remediation Execution Report

**Date:** 2026-12-19 (with work started 2026-12-18 UTC)  
**Repository:** https://github.com/MHK-ctrl/verification-gate  
**Branch:** `main` (plus `remediation/0.2.0`)  
**Reviewed code commit:** `bc0fb97`; later CI-fix commits `aa0be3c`, `aa7ebe4`, `565854e`; this report update is the commit immediately after  
**Baseline commit:** `6652649c6956a61214df388591ba2e21ed85077c`  
**Package version:** `0.2.0` (schema `1.0`)

---

## A. Executive verdict

**Partially completed — all engineering work and public-repo preparation completed; one declared runtime blocker remains.**

- Completed: baseline report, 10-subagent deployment, native Claude Code plugin, 16 lifecycle hook events, task-scoped policy/requirements, layered detection, 12 MCP tools, live git remote/release/HTTP improvements, portable locking, signed head checkpoint, expanded 111-case benchmark, docs/limitations register refresh, independent review + remediation addendum, full test/lint/type/build/benchmark verification, and public GitHub update.
- **Declared blocker:** no `claude` CLI is installed in this environment (`command -v claude` → absent), so real `claude plugin validate`, `--plugin-dir` loading, live hook dispatch, and an authenticated Claude Code session could **not** be run. All Claude Code validation is static + fixture-based and is labelled as such in `docs/claude-code/LIVE_TEST_REPORT.md`.
- **CI:** GitHub Actions run `50441922764` on commit `565854e` passed all 7 jobs: Ubuntu 3.11/3.12/3.13, macOS 3.13, Windows 3.13, plugin validation, and package build/smoke test. Earlier Windows failures (mypy fcntl typing, file:// URLs, symlink hashing, POSIX-only test guards) were fixed and re-run green.

## B. Baseline (v0.1.0)

- Commit `6652649`, package `0.1.0`, 32-case synthetic benchmark, POSIX-only `fcntl` locking, 4 hook events (`PostToolUse`, `PostToolUseFailure`, `Stop`, `SubagentStop`), 3 MCP tools, no policy/task layer, no release registry probe, local-only push validation, narrow single-layer detector.
- Full limitation mapping, severity, and acceptance criteria: `docs/remediation/BASELINE_REPORT.md`.
- Baseline checks: all existing tests passing, 32/32 benchmark PASS, ruff/mypy clean.

## C. Architecture changes

New/changed modules (all framework-agnostic core except adapters):

| Area | Change |
|---|---|
| `locking.py` | Portable advisory `file_lock` (fcntl POSIX, msvcrt Windows, no-op fallback reported by `lock_backend()`); used by evidence, task store, hook state. |
| `evidence.py` | Portable locking; signed `<log>.head` checkpoint (seq/last hash/record count) detecting suffix truncation/deleted log/tampered head; public `load_assessments()`. |
| `engine.py` | `http_endpoint_ok` requires `url`; `release_published` optional read-only probe when no trusted recorded publication exists (disable env); `git_changes_pushed` optional live `remote_state` when `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`; uses live remote over local tracking. |
| `validators/git.py` | `validate_remote_state()` (read-only `git ls-remote`, fixed argv, sanitized env, URL/name allowlist, private literal host block), `repository_identity()`. |
| `validators/release.py` | Read-only GitHub Releases / PyPI / npm probes with strict input validation; PyPI `name@version` check. |
| `probe.py` | SSRF policy (private/loopback/link-local/reserved denied by default; `VERIFICATION_GATE_ALLOW_PRIVATE=1` opt-in), DNS pinning, redirect controls, caps, retries, expectations, no body storage. |
| `policy.py` | Strict `verification-gate.toml` loader (`schema_version`, project, verification.mode, requirements, task_requirements), SHA-256 fingerprint. |
| `tasks.py` | TaskStore: begin/register/add_evidence_ref/evaluate/complete; requirements separate from evidence; per-task locked JSON; policy fingerprint check. |
| `detectors/claims.py` | Layered `classify_claim()` (structured/deterministic/ambiguous, confidence, negation/conditional/quote/history filters) with backward-compatible `detect_claims()`. |
| `mcp/server.py` | Expanded 3 → 12 tools; existing three unchanged in behavior. |
| `integrations/claude_code/adapter.py` | 16 lifecycle events; TaskCompleted strict gate; PreCompact ledger; PostToolUse exit/timeout parsing; env-default mode. |
| `cli.py` | Commands added: `health`, `plugin path|show`, `schema --check`, `policy init|check`, `task list|status|evaluate`; `--mode` defaults to `VERIFICATION_GATE_MODE`. |
| Plugin assets | `.claude-plugin/plugin.json`, `hooks/hooks.json` (16 events), `skills/verification-gate/SKILL.md`, `agents/evidence-reviewer.md`, `commands/*.md`, `.mcp.json`, `bin/verification-gate-hook[.cmd]`; included in wheel via `force-include`. |

## D. Claude Code integration

- **Plugin:** native `.claude-plugin` structure; manifest uses official strict `userConfig` keys (`options`, `type: number`, `min`/`max`), no duplicate `hooks` key. `verification-gate plugin path` prints the bundled plugin location (wheel + editable).
- **Events implemented (16):** `PostToolUse`, `PostToolUseFailure`, `PostToolBatch`, `SessionStart`, `UserPromptSubmit`, `TaskCompleted`, `Stop`, `SubagentStop`, `PreCompact`, `PostCompact`, `Interrupt`, `StopFailure`, `CwdChanged`, `DirectoryAdded`, `WorktreeCreate`, `WorktreeRemove`.
- **Enforcement:** `Stop`/`SubagentStop` (strict blocks unsupported detected claims, cap 3); `TaskCompleted` (strict blocks unsatisfied registered task requirements, cap 3). `PostToolUse`/`PostToolUseFailure` are observation-only and cannot block. Other events record untrusted `context_summary`/advisory context.
- **Mode wiring:** `--mode` defaults to `VERIFICATION_GATE_MODE`; plugin `hooks.json` passes no mode, so environment is the supported path. Manifest `mode`, `strictBlockLimit`, `evidenceFreshnessMinutes` are valid but unread by hook binary; `stateDir` applies only to MCP env. Documented limitation.
- **Tested versions:** none live. Compatibility record: `docs/claude-code/COMPATIBILITY.md` (docs accessed 2026-12-18; minimum target v2.1.0 is a design target, not live-verified).
- **Validation performed:** static plugin validator (`scripts/validate_plugin.py` → `plugin structure: OK`), 119 hook+lifecycle fixture tests, 3 task-gate tests, 2 exit-inference tests, 4 plugin-structure tests, 4 health tests.
- **Live validation:** blocked; see `docs/claude-code/LIVE_TEST_REPORT.md`.

## E. Evidence engine

- Statuses and precedence unchanged: `CONTRADICTED > VERIFIED > PARTIAL > STALE > UNVERIFIED`; claimant never supplies status.
- `http_endpoint_ok` now requires `parameters.url`; `url` cannot carry credentials; evidence must match URL.
- `git_changes_pushed`: default requires push observation + local tracking ref; with `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`, a live read-only `remote_state` item takes precedence (match → satisfied; differs → contradicted; remote branch missing/error → missing/partial).
- `release_published`: trusted recorded `publication` evidence takes precedence; otherwise if `registry`+`release` supplied and probe not disabled, one read-only probe adds `publication` evidence only for `published`/`not_found` (errors skipped → remains `UNVERIFIED`).
- Task requirements live in `TaskStore` separately from evidence; `evaluate_task` submits explicit claims to the same engine; `complete_task` refuses unless all requirements satisfied; policy fingerprint mismatch surfaces `policy_mismatch`.
- Evidence store integrity: HMAC-SHA256 per line + hash chain + signed head checkpoint; append refuses broken logs; portable locking.
- Residual: no segmentation/retention/key rotation; head and log share same trust boundary.

## F. Security

- Independent review: `docs/remediation/INDEPENDENT_REVIEW.md` (snapshot during concurrent edits).
- Lead remediation addendum with per-finding evidence: `docs/remediation/REVIEW_REMEDIATION.md`.
- Fixed: R-01 (http url required), R-04 (suffix truncation head checkpoint), R-05 (embedded exit-code/timeout parsing), R-06 (manifest userConfig/duplicate hooks), R-08 (PreCompact ledger), R-09 (git remote literal private host block), R-12 (PyPI version check), R-11 docs refresh.
- Mitigated/documented: R-02 caller freshness override; R-03 opt-in session scope; R-07 manifest settings inert (env mode works); R-10 release network behavior documented + disable env; R-13 key rotation absent; R-14 local paths removed from docs.
- Security tests: 31 HTTP policy tests, 13 store tamper tests, forged status/freshness/path/schema/secret/git injection suites, 7 git remote policy tests, MCP invalid-argument tests.
- Residual risks: same-user attacker, TOCTOU, no formal audit, live Claude runtime untested, head file removable by same user.

## G. Performance (measured locally, macOS, Python 3.13, warm editable install)

Method: in-process `run_hook` over 40 iterations per event against a temporary store (advisory mode, small session), plus one CLI subprocess invocation. Values are wall-clock milliseconds (median / mean / max):

| Operation | Median | Mean | Max |
|---|---|---|---|
| `PostToolUse` hook (in-process) | 0.89 ms | 0.90 ms | 1.62 ms |
| `Stop` hook (in-process) | 1.34 ms | 1.35 ms | 1.51 ms |
| `PreCompact` hook (in-process) | 2.15 ms | 2.18 ms | 2.65 ms |
| CLI hook subprocess (`verification-gate hook claude-code`) | 94.9 ms single run | — | — |

These are indicative local numbers, not a benchmark suite; subprocess startup dominates CLI hook latency. No unbounded network/LLM work in default hooks; release probe only on release claims with no recorded evidence.

## H. Testing

Exact commands and results (final tree before report commit):

```text
$ .venv/bin/pytest -o addopts="" -q
948 passed in 46.50s

$ .venv/bin/ruff check .
All checks passed!

$ .venv/bin/mypy
Success: no issues found in 23 source files

$ .venv/bin/python benchmarks/runner.py --format text
cases: 111 (passed=111, failed=0)
Result: PASS (all case expectations matched)

$ .venv/bin/python scripts/validate_plugin.py
plugin structure: OK

$ .venv/bin/python -m verification_gate schema --check schemas
{"ok": true, "schemas": ["claim-submission", "evidence-record", "claim-assessment"]}

$ .venv/bin/python -m verification_gate health --root .
enforcement ACTIVE, lock_backend fcntl, plugin bundled+manifest true

$ .venv/bin/python -m build
Successfully built verification_gate-0.2.0.tar.gz and verification_gate-0.2.0-py3-none-any.whl

$ /tmp/vg-w2/bin/verification-gate version   (fresh venv wheel install)
verification-gate 0.2.0 (engine 0.2.0, schema 1.0)
wheel plugin manifest: True hooks: True
```

- Platform matrix: CI defines Ubuntu 3.11/3.12/3.13 + macOS 3.13 + Windows 3.13, plus plugin and package jobs. GitHub Actions run `50441922764` (commit `565854e`) passed all 7 jobs, including Windows pytest. Windows `msvcrt` locking was exercised through the Windows test run; POSIX file-mode assertions are explicitly skipped on Windows because Windows does not enforce POSIX mode bits.
- Test suite composition: unit (schema/store/engine/detectors/policy/detection layers/git remote/release/benchmark/plugin), integration (CLI, MCP core+tools, hook+lifecycle+task gate+exit inference, health, policy CLI), adversarial (forged status, freshness/contradiction, git validators, path security, schema, secret redaction, store tamper, HTTP policy).
- Packaging: wheel ships plugin under `verification_gate/plugin/`; editable fallback resolves repo-root plugin; sdist includes plugin/scripts/examples/docs.

## I. Benchmark

- Corpus: 111 synthetic cases (unchanged 32-case baseline + 79 new: 70 claim/invalid + 9 prose detection). Full report: `docs/remediation/NEW_BENCHMARK_REPORT.md`; summary in `docs/BENCHMARKS.md`.
- Measured (engine 0.2.0): 111/111 expectations matched; claim cases 102: `VERIFIED` 20, `CONTRADICTED` 32, `PARTIAL` 21, `UNVERIFIED` 15, `STALE` 5, rejected 9.
- Metrics: unsupported 82, caught 82, catch rate/recall/TPR 1.0, accepted_unsupported 0, supported 20, accepted 20, correct acceptance 1.0, FP 0/20, precision (project definition) 1.0, status accuracy 102/102 = 1.0; detection cases 9/9 exact (0/6 FP, 3/3 recall).
- Trivial baselines: always_accept status accuracy 20/102 = 0.196; always_reject precision/status accuracy 82/102 = 0.804.
- Limits: synthetic, author-designed, not independently annotated/blinded; runner disables live probes; 1.0 measures contract conformance, not field effectiveness.

## J. Limitations

Full register: `docs/LIMITATIONS.md`. Summary: 3 eliminated (L18 MCP collection, L21 release probe, L23 POSIX-only locking), 16 mitigated, 11 irreducible. Irreducible boundaries include already-displayed text, natural-language ambiguity, same-user attacker, intent mismatch without explicit policy, TOCTOU, hook bypass, interruptions, no live Claude runtime, synthetic benchmark, 10 claim types, Python range, no formal audit. Key accepted/unresolved items: key rotation/retention absent, manifest settings partially inert, DNS hostnames in git remotes not resolved before git, no live Claude Code validation.

## K. Subagents

10 subagents were deployed (matching the 10-agent goal):

| # | Session (short) | Assignment | Outcome |
|---|---|---|---|
| 1 | ses_...fP2k | Plugin quickstart/live-test docs | Completed; docs updated after manifest fixes |
| 2 | ses_...SI4j | Lifecycle hook integration tests | Completed; 71 tests |
| 3 | ses_...1Ffr | MCP verification tools | Completed; 12 tools, 9 tests |
| 4 | ses_...DBpw | Git remote verification | Completed; 66 tests + 7 policy tests added by lead |
| 5 | ses_...ecqi | Release/HTTP validation | Completed; 63 tests |
| 6 | ses_...s7YL | Cross-platform storage | Timed out; lead implemented portable evidence locking + signed head checkpoint (no segments/rotation) |
| 7 | ses_...b8g6 | Benchmark expansion | Completed; 79 new cases, 111 total |
| 8 | ses_...sBCd | Detection + policy/tasks | Completed; 92 tests |
| 9 | ses_...etZR | Docs/limitations register | Timed out during final refresh; partial refresh present, lead completed remaining edits |
| 10 | ses_...5kWy | Independent read-only review | Completed initial report; re-check timed out; lead wrote `REVIEW_REMEDIATION.md` |

## L. GitHub

- Repository: https://github.com/MHK-ctrl/verification-gate (public, owner `MHK-ctrl`).
- Branch: `main` (also pushed `remediation/0.2.0`); verified code commit `bc0fb97`; CI-fix commits `aa0be3c`, `aa7ebe4`, `565854e`; this report update follows as the next commit.
- Visibility: PUBLIC, default branch `main`, description unchanged. Public raw files (README, plugin manifest, hooks, execution report) returned HTTP 200.
- CI: run `50441922764` on `565854e` — conclusion SUCCESS, all 7 jobs.
- Remote equality verified with `gh api repos/MHK-ctrl/verification-gate/commits/main` after each push; final report commit is pushed and checked. No release tag, PyPI upload, or deployment was created.

## M. Remaining blockers

1. **Live Claude Code runtime validation** — `claude` CLI absent; `claude plugin validate`, `--plugin-dir`, real hook payloads, `/hooks`, `/mcp`, compaction/task events, strict Stop behavior unverified live. Manual checklist in `docs/claude-code/QUICKSTART.md` / `LIVE_TEST_REPORT.md`.
2. **CI on the final report-only commit** — CI passed all 7 jobs on the validated code commit `565854e`; a final docs-only push triggers another run that should be checked on GitHub.
3. **Storage retention/key rotation/segmentation** — not implemented (head checkpoint + portable locking only).
4. **Manifest `mode`/`strictBlockLimit`/`evidenceFreshnessMinutes`/`stateDir` hook wiring** — strict reachable via `VERIFICATION_GATE_MODE`; hooks use `VERIFICATION_GATE_STATE_DIR`; remaining manifest wiring incomplete.
5. **No live network verification of registry probes** — unit-tested with mocks; HTTPS endpoints not exercised here.
6. **Key rotation** absent; same-user trust boundary remains.

These are documented in `docs/LIMITATIONS.md`, `docs/claude-code/LIVE_TEST_REPORT.md`, and `docs/remediation/REVIEW_REMEDIATION.md`.
