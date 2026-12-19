# v0.3 Baseline Report — 2026-12-19T04:55Z

## Identity

| Field | Value |
|---|---|
| Repository | `github.com/MHK-ctrl/verification-gate` |
| Baseline commit | `9203ff44ac434934a5ea5ad5a67d2bef9e71d765` (published `main`) |
| Working branch | `v0.3/claude-code-runtime-validation` |
| Working tree before branch | clean; no local changes overwritten |
| Package | `verification-gate` 0.2.0, schema `1.0` |

## Environment

- macOS (darwin), Apple silicon
- Python 3.13.0 (`.venv`)
- Claude Code CLI: **not on PATH** (`command -v claude` → not found). A local, non-global install of `@anthropic-ai/claude-code@2.1.353` was placed under `/tmp/vg-claude-code` (npm `--prefix`), invoked with isolated `HOME=/tmp/vg-claude-home`; nothing was installed globally and user configuration was not modified. It is unauthenticated (`claude auth status` → `loggedIn: false`).

## Baseline checks executed on the branch base

| Check | Command | Result |
|---|---|---|
| Test suite | `.venv/bin/pytest -o addopts="" -q` | **948 passed** |
| Lint | `.venv/bin/ruff check .` | clean |
| Type-check | `.venv/bin/mypy` | 23 source files, no issues |
| Benchmark | `.venv/bin/python benchmarks/runner.py --format text` | 111/111 PASS |
| Plugin validation | `claude plugin validate .` (local CLI 2.1.353, isolated HOME) | exit 0 (one advisory: `bin/` not usable for claude.ai; Claude Code loads it) |
| Plugin load inventory | `claude --plugin-dir <repo> plugin details verification-gate` | loads; 1 skill, 1 agent, 16 hooks, 1 MCP server listed |
| Interactive/authenticated session | — | **NOT RUN** (no login; no auth material used) |

## Known baseline limitations (carried forward)

1. No authenticated Claude Code session; no `claude -p` model run; no live hook dispatch inside a real turn.
2. Key rotation and log segmentation/retention not implemented (signed head + portable locking exist).
3. Manifest `mode`, `strictBlockLimit`, `evidenceFreshnessMinutes` are valid manifest fields but are not consumed by the hook binary; `VERIFICATION_GATE_MODE` env is the supported strict/disabled switch.
4. Registry probes tested with mocks, not live endpoints.
5. 111-case benchmark is synthetic and author-designed; 1.0 scores measure contract conformance, not real-world accuracy.
6. `bin/verification-gate-hook.cmd` is provided but Windows CI covers Python tests; hook invocation via plugin on Windows not runtime-tested.
7. Plugin validation emitted a claude.ai-oriented warning about `bin/`; Claude Code uses it.

## Acceptance criteria mapping (this milestone)

See `docs/v0.3/EXECUTION_REPORT.md` (created at the end) for status of each criterion.

## Baseline verdict

**Engineering baseline is healthy and reproducible.** Live Claude Code validation remains unverified at baseline; it is the primary risk of this milestone.