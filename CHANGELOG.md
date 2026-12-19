# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Pre-1.0 releases may change schema and API details; schema versions are explicit
(`schema_version: "1.0"`).

## [0.3.0] — Unreleased release candidate (2026-12-19; audit branch `v0.3/final-release-readiness-audit`)

Not published, not merged to `main`. Schema `1.0` unchanged.

### Added

- Standalone-first workflow without Claude Code: CLI `task begin`, `task add-evidence`,
  `task complete`, `task report` (`--format text|json`), and `evidence --verify`.
- MCP tools `add_task_evidence` and `evaluate_task` (12 → 14 tools), enabling a complete
  begin → attach evidence → evaluate/complete workflow over stdio.
- `tests/standalone/`: 12 end-to-end scenario/CLI tests (scenarios 1–10 + CLI workflow + policy-change
  detection) and 2 real-stdio MCP workflow tests; `docs/standalone/` quickstart, CLI workflow, architecture,
  integration contract, e2e/MCP/final test reports, security review and baseline.
- README/INTEGRATIONS repositioned: standalone CLI/Python/MCP primary, Claude Code plugin
  optional. Example policy verified to parse with the strict loader.
- Plugin icon (`.claude-plugin/icon.png`); `claude plugin validate . --strict` passes with
  Claude Code CLI 2.1.353 and `--plugin-dir` loads 1 skill, 1 agent, 16 hooks, 1 MCP server.
- `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` default-freshness override (claim value wins).
- `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` (1..10, default 3) for Stop/SubagentStop/TaskCompleted.
- TLS system-CA fallback for Python builds with an empty default trust store (probe + release).
- v0.3 validation reports under `docs/v0.3/` including live endpoint checks, performance,
  policy truth table, storage/security review, and compatibility matrix.

### Changed

- Removed non-functional plugin `userConfig` and `${user_config.stateDir}` MCP env reference;
  configuration is environment-based and shared by hooks and MCP.
- Documentation updated for env settings, plugin validation results, and v0.3 reports.

### Fixed

- `http_endpoint_ok` requires `parameters.url`; suffix-truncation head checkpoint; embedded
  exit-code parsing in PostToolUse (these landed in the 0.2.x line and are retained).

### Known limitations

- No authenticated Claude Code session; live hook firing/strict blocking not demonstrated.
- Key rotation, log segmentation/retention not implemented.
- `[verification] mode` in `verification-gate.toml` is not read by hooks.
- 111-case benchmark remains synthetic.

## [0.2.0] — Unreleased (2026-12-18)

Not published. `pyproject.toml`, `models.ENGINE_VERSION` and the generated
assessment schema report `0.2.0`; schema `1.0` is unchanged.

### Added

- Native Claude Code plugin: `.claude-plugin/plugin.json`, `hooks/hooks.json`
  (16 events), `bin/verification-gate-hook` plus a Windows `.cmd` wrapper,
  `skills/verification-gate/SKILL.md`, `commands/verify*.md`, an
  `agents/evidence-reviewer.md` agent and `.mcp.json`. The wheel/sdist now
  include these files under `verification_gate/plugin/` (wheel) and at the repo
  root (sdist).
- MCP workflow tools beyond the three contract tools: `verify_filesystem`,
  `verify_git`, `verify_git_remote`, `probe_http`, `begin_task`, `get_task`,
  `register_requirements`, `get_session_status` and `get_verification_report`
  (12 tools total).
- Strict `verification-gate.toml` policy loader (`policy.py`) with unknown-key
  rejection and a canonical SHA-256 fingerprint, plus a library task lifecycle
  (`tasks.py`: begin, register requirements, add evidence refs, evaluate,
  complete). MCP `begin_task` scopes new tasks with the project policy (or a
  fixed empty default) and reports `policy_source`/`policy_fingerprint`.
- Built-in release verification for GitHub Releases, PyPI and npm
  (`validators/release.py`). The engine records a `publication` observation when
  a `release_published` claim supplies both `registry` and `release`;
  `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1` disables it. Unsupported
  registries never call the network.
- Optional live git remote verification: `validate_remote_state()` performs one
  read-only `git ls-remote` with a remote name/URL allowlist, sanitized
  environment and bounded timeout; `repository_identity()` reports worktree
  layout. The engine uses the live observation only with
  `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`; MCP `verify_git_remote` uses it when
  available.
- HTTP probe network policy: private/loopback/link-local/multicast/reserved/
  unspecified targets are denied by default with
  `VERIFICATION_GATE_ALLOW_PRIVATE=1` as an explicit opt-in; DNS is resolved
  once and the validated address is pinned; redirects are off by default
  (opt-in max three same-origin hops, revalidated); configurable response cap
  (1 byte–16 MiB), retries (0–3) and expected status/content-type/header checks
  in the Python API.
- Portable advisory locking (`locking.py`, `fcntl`/`msvcrt`/no-op) used by the
  evidence store, task store and adapter hook-state counter; reported by
  `verification-gate health`.
- CLI: `health` (`ACTIVE`/`DEGRADED`/`DISABLED`/`MISCONFIGURED`), `policy
  init|check`, `task list|status|evaluate`, `plugin path|show`,
  `schema --check DIR`, and `hook claude-code --event` for the 16 supported
  lifecycle events. Task evaluation maps engine statuses to requirement states
  and reports `policy_mismatch` when a supplied policy fingerprint differs.
- Layered completion detector `2.0.0`: `classify_claim()` reports structured,
  deterministic and ambiguous matches with confidence and
  negation/conditional/quote/history handling; `detect_claims()` remains the
  blockable subset used by Stop/SubagentStop.
- Benchmark corpus expanded from 32 to 111 cases (valid claim types, detector
  cases, path/SSRF policy, validator behavior), with runner and CI updates.
- Tests for the new surfaces: MCP workflow tools, lifecycle hooks, health,
  plugin structure, HTTP policy, release and git-remote validators, and engine
  wiring for the optional network observations.
- CI: macOS and Windows 3.13 jobs, `schema --check`, and plugin-structure
  validation.

### Changed

- Version to `0.2.0` in `pyproject.toml`, `models.ENGINE_VERSION` and the
  generated claim-assessment schema.
- Documentation rewritten to match the implementation: `README.md`,
  `docs/EVIDENCE_CONTRACT.md`, `docs/LIMITATIONS.md` (L1–L30 status register),
  `docs/THREAT_MODEL.md`, `docs/INTEGRATIONS.md`, `SECURITY.md` and this
  changelog. Added `docs/claude-code/` compatibility, quickstart and live-test
  records; `docs/remediation/BASELINE_REPORT.md` is the v0.1.0 baseline.
- Corrected documentation errors from 0.1.0: CLI `--input` examples (the
  commands take positional files), the probe's claimed `httpx`/30 s behavior
  (it uses `urllib` with a 1–60 s timeout), and the git validator environment.

### Known limitations in this revision

- The plugin's declared `mode`, `strictBlockLimit` and
  `evidenceFreshnessMinutes` are not read by the hook binary; the adapter stays
  `advisory` with a fixed 3-block cap unless a wrapper passes `--mode`.
  `stateDir` is applied only to the plugin's MCP server, not to hooks.
- The plugin manifest's `hooks` value points at the default `hooks/hooks.json`;
  enabling both plugin and project-local hooks can run events twice.
- MCP task tools store requirements and a policy fingerprint but expose no
  `evaluate_task`/`complete_task`; `get_task` reports `evaluated: false`. The CLI
  provides `task evaluate`, but the example policy does not parse with the
  current loader.
- No log segmentation, retention or key rotation. Locking is portable
  (`fcntl`/`msvcrt`), but Windows CI was added rather than executed here.
- No live Claude Code session or `claude plugin validate` run was possible; the
  `claude` CLI is not installed in the development environment. The macOS/Windows
  CI jobs were added but not executed here.
- The 111-case benchmark is reported in
  `docs/remediation/NEW_BENCHMARK_REPORT.md` (111/111 expectations matched at the
  recorded point in time, with a working-tree caveat); the 32-case v0.1.0 numbers
  remain the historical baseline.

## [0.1.0] - 2026-12-18

First public source release. Not published to PyPI.

### Added

- Framework-agnostic verification core with five engine-computed statuses:
  `VERIFIED`, `PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`.
- Evidence contract covering ten claim types: `command_succeeded`, `tests_passed`,
  `file_exists`, `file_hash_matches`, `git_commit_exists`,
  `git_changes_committed`, `git_changes_pushed`, `http_endpoint_ok`,
  `deployment_healthy`, and `release_published`.
- Strict versioned JSON Schemas (schema `1.0`) for claim submissions, evidence
  records, and claim assessments. Caller-supplied statuses are rejected; inline
  evidence is never trusted.
- Local, project-namespaced evidence store with HMAC-SHA256 signatures,
  hash-chained JSONL records, file locking, and integrity-checked loading.
- Read-only filesystem and git validators with path containment, symlink refusal
  for file targets, fixed-argv git calls, sanitized environment, and timeouts.
- Claude Code hook adapter:
  - `PostToolUse` / `PostToolUseFailure` collectors for Bash observations,
    including bounded test-count parsing and command redaction;
  - `Stop` / `SubagentStop` claim checks in `advisory` (warn only), `strict`
    (block stopping with a cap), and `disabled` modes, plus a narrow completion
    language detector;
  - project-local configuration examples (no automatic config edits).
- MCP stdio server (`mcp` optional extra) exposing only `claim_evidence`,
  `get_claim`, and `list_evidence` through the same engine as the CLI.
- CLI: `validate`, `claim`, `inspect`, `evidence`, `probe http`, `hook claude-code`,
  `mcp`, `schema`, `benchmark`, and `version`.
- CLI-only HTTP probe with no redirects, URL credential rejection, timeout, and a
  4 MiB response cap.
- Synthetic benchmark corpus of 32 reconstructed scenarios with a reproducible
  runner, explicit metric definitions, and trivial baselines.
- Documentation: README, architecture, evidence contract, threat model,
  limitations, integrations, benchmarks, research notes, security policy,
  contributing guide, and execution report.
- Tests: unit, integration (CLI, MCP over real stdio, hook fixtures), and
  adversarial/security suites; GitHub Actions CI across Python 3.11–3.13.

### Known limitations

- No built-in release-registry probe; `release_published` requires a trusted
  integrator to record `publication` evidence.
- `git_changes_pushed` checks local remote-tracking refs, not the live remote.
- The Claude Code adapter is tested against documented hook fixtures; no live
  Claude Code CLI was available in the development environment.
- Evidence logs are not automatically pruned.
- POSIX platforms only (uses `fcntl`).

[0.3.0]: https://github.com/MHK-ctrl/verification-gate/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/MHK-ctrl/verification-gate/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/MHK-ctrl/verification-gate/releases/tag/v0.1.0
