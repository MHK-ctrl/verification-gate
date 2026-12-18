# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Pre-1.0 releases may change schema and API details; schema versions are explicit
(`schema_version: "1.0"`).

## [Unreleased]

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

[Unreleased]: https://github.com/MHK-ctrl/verification-gate/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/MHK-ctrl/verification-gate/releases/tag/v0.1.0
