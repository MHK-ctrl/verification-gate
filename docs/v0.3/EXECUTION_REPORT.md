# v0.3 Execution Report — completion of runtime-validation milestone

Date: 2026-12-19 (UTC). Branch: `v0.3/claude-code-runtime-validation`.
**Verdict used in §A: ENGINEERING COMPLETE — LIVE CLAUDE CODE VALIDATION BLOCKED.**

## A. Overall verdict

**ENGINEERING COMPLETE — LIVE CLAUDE CODE VALIDATION BLOCKED**

All finishable engineering, integration, validation, documentation, and final checks
for the v0.3 branch are complete. A real Claude Code CLI (2.1.353) was obtained in an
isolated non-global location and validated plugin structure + plugin loading, but **no
authenticated session was available** (`claude auth status` → `loggedIn: false`).
Therefore no live hook firing, MCP-in-session, compaction, or strict-block runtime test
was performed. No credentials were requested, entered, or stored, and no login/account
change was attempted.

## B. Repository state

| Item | Value |
|---|---|
| Published `main` (untouched) | `9203ff44ac434934a5ea5ad5a67d2bef9e71d765` |
| Development branch | `v0.3/claude-code-runtime-validation` |
| Branch base | `9203ff44ac434934a5ea5ad5a67d2bef9e71d765` (v0.2.0) |
| Prior v0.3 commits | `8ad78b7`, `35affec`, `d58ab22`, `b0e9cdf` |
| Finalization commits | `903d415` (code + reports), followed by docs-only review-status commit (HEAD; see `git log -1`) |
| `main` modification | none; never checked out/edited/pushed |
| Published/pushed | release or tag: none; branch not pushed (network publication not performed) |
| Working tree after final commit | clean |

Version bumped to `0.3.0` in `pyproject.toml`, `models.ENGINE_VERSION`, plugin manifest,
and regenerated assessment schema; schema contract remains `1.0`.

## C. Work recovered and subagent accounting

- Earlier v0.3 commits (`8ad78b7`…`d58ab22`) were preserved unchanged.
- Two uncommitted files from the interrupted live-endpoint subagent were recovered:
  `probe.py` and `validators/release.py` TLS CA-bundle fallback. Root cause confirmed:
  this Python's default SSL context has 0 CA certificates; `/etc/ssl/cert.pem` provides
  123. Verification stays `CERT_REQUIRED`/`check_hostname=True`. Retained + tests added.
- Eight subagents were launched in the interrupted session; none had produced a report.
  Only the two CA-fallback edits were recoverable. Table with per-assignment status is in
  `FINALIZATION_WORKLOG.md`; no agent result was assumed. Interrupted assignments were
  completed by the lead (runtime evidence, policy, accuracy, performance, security) or
  left as explicit documented limitations (key rotation, storage segmentation).
- A separate reviewer subagent completed `docs/v0.3/INDEPENDENT_REVIEW.md` after the
  finalization commit (no BLOCKER/HIGH; docs-only findings fixed in a follow-up commit).

## D. Real Claude Code validation

| Check | Result | Evidence |
|---|---|---|
| CLI on user PATH | absent (`command -v claude`) | baseline |
| Isolated local CLI | `@anthropic-ai/claude-code@2.1.353` under `/tmp/vg-claude-code`, `HOME=/tmp/vg-claude-home` | `claude --version` → `2.1.353 (Claude Code)` |
| Auth | **not logged in** | `claude auth status` → `{"loggedIn": false, "authMethod": "none"}`; `claude doctor` reports endpoints reachable, not signed in |
| `claude plugin validate .` | **PASS** exit 0 | `✔ Validation passed` |
| `claude plugin validate . --strict` | **PASS** exit 0 | `✔ Validation passed` (icon advisory fixed; bin/ claude.ai note is informational for Claude Code) |
| Plugin load without install | **PASS** | `claude --plugin-dir <repo> plugin details verification-gate` → Verification Gate 0.3.0; Skills 1, Agents 1, Hooks 16 (all names), MCP 1 `verification-gate`; ~89 always-on tokens |
| Hook event names accepted | yes (loader lists the 16 configured names) | `plugin details` |
| Live hook invocation | **NOT RUN** | no auth |
| MCP in real session | **NOT RUN** | no auth |
| Strict blocking in real turn | **NOT RUN** | no auth |

Full per-event matrix and scenario A–H labels: `CLAUDE_CODE_COMPATIBILITY_MATRIX.md`,
`PLUGIN_RUNTIME_VALIDATION.md`, `REAL_RUNTIME_TEST_REPORT.md`. Every scenario is labelled
NOT RUN (LIVE) or FIXTURE TEST; none is labelled LIVE.

## E. Implementation changes (v0.3 finalization)

1. **Environment-controlled runtime settings** (new in finalization)
   - Problem: previous manifest `userConfig` values were never consumed; hooks had fixed cap/freshness defaults.
   - Fix: `engine._default_max_age()` honors `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` (1..604800; claim value overrides; invalid ignored); `adapter._strict_block_limit()` honors `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` (1..10; default 3) for Stop/SubagentStop and TaskCompleted; mode remains `--mode` > `VERIFICATION_GATE_MODE` > advisory.
   - Files: `engine.py`, `adapter.py`, tests `tests/integration/test_v03_policy_env.py`.
   - Verified: 4 new tests pass; full suite 955 passed.
2. **Plugin manifest cleanup**
   - Problem: `userConfig` declared fields hooks didn't read; `.mcp.json` used `${user_config.stateDir}`; removing userConfig alone caused `claude plugin validate` error.
   - Fix: removed `userConfig` from `.claude-plugin/plugin.json` and the `env` reference from both manifest MCP entry and `.mcp.json`. Env vars inherit from parent environment/`.claude/settings.json` `env`.
   - Verified: `claude plugin validate . --strict` pass; `plugin details` load pass; `test_plugin_manifest_has_no_unwired_user_config`.
3. **TLS CA fallback (recovered uncommitted work)**
   - Problem: live HTTPS failed on this Python because default trust store empty.
   - Fix: `_default_ssl_context()` fallback to fixed system CA bundle paths only when default context has 0 CAs; verification never relaxed.
   - Files: `probe.py`, `validators/release.py`; tests `tests/unit/test_ssl_fallback.py` (2 test functions / 3 collected cases).
   - Verified: live PyPI/npm/GitHub/IANA calls succeed; default-deny and credential/redirect/cap tests pass.
4. **Live endpoints validated read-only** — see `LIVE_ENDPOINT_VALIDATION.md`.
5. **Version bump 0.2.0 → 0.3.0** with schema regeneration (`schema --check` ok) and updated existing version assertions (no assertions weakened otherwise).
6. **Docs**: README, INTEGRATIONS, QUICKSTART, LIMITATIONS, examples/plugin README, CHANGELOG, MIGRATION, and all v0.3 reports updated to match the above and to state live-validation blocker.
7. **Project AGENTS.md** committed (Graphify graph-first guidance; no machine paths/secrets). Graph exists at `graphify-out/` excluded via `.git/info/exclude`.

No changes to storage format, MCP tool count, benchmark cases, or validators beyond the TLS fallback.

## F. Test results

Final integrated run on the finalized tree (before committing the report only; no source changes after):

```text
.venv/bin/pytest -o addopts="" -q
959 passed, 3 skipped in 49.44s          # 3 skipped = opt-in live endpoint tests

VERIFICATION_GATE_LIVE_HTTP=1 .venv/bin/pytest tests/integration/test_live_endpoints.py -o addopts="" -q
3 passed in 0.76s

.venv/bin/ruff check .
All checks passed!

.venv/bin/mypy
Success: no issues found in 23 source files

.venv/bin/python benchmarks/runner.py --format text
cases: 111 (passed=111, failed=0)  Result: PASS

.venv/bin/python scripts/validate_plugin.py
plugin structure: OK

claude plugin validate . --strict        # CLI 2.1.353, isolated HOME
✔ Validation passed                       # exit 0

claude --plugin-dir <repo> plugin details verification-gate
Verification Gate (verification-gate) 0.3.0
  Skills (1) verification-gate; Agents (1) evidence-reviewer;
  Hooks (16) …; MCP servers (1) verification-gate

.venv/bin/python -m build
Successfully built verification_gate-0.3.0.tar.gz and verification_gate-0.3.0-py3-none-any.whl

fresh venv wheel install:  verification-gate 0.3.0 (engine 0.3.0, schema 1.0); plugin files present
fresh venv sdist install:  verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
```

Baseline (for comparison, unchanged `main`): 948 passed, ruff/mypy clean, 111/111 benchmark.
New tests added: 11 default-passing (4 policy/env/manifest, 7 SSL fallback including reviewer
F-07 boundary cases) + 3 opt-in live endpoint tests (collected, skipped by default).
959 - 948 = 11; skipped 3 opt-in.
MCP (16 tests) and CLI (20 tests) are included in the full pytest run and passed.
Cross-platform CI was not run on this unpushed branch; the v0.2 CI matrix (Ubuntu/macOS/Windows)
passed on `main`, and the finalization changes are platform-neutral Python + fixed-path CA fallback.

## G. Security and reliability

- Detailed lead review: `SECURITY_REVIEW.md`. No BLOCKER/HIGH found; MEDIUM S-01 (unwired plugin
  settings) fixed; LOW items accepted/documented (duplicate SSL helper, git hostname no DNS
  pre-resolution, no key rotation, MCP probe public GET by design).
- New protections: system CA fallback without relaxing TLS; freshness/block-cap env clamped and
  invalid-safe; plugin config reduced to environment-only authoritative path; removed dangling
  `user_config` reference that broke loader validation.
- Evidence integrity unchanged and tested: HMAC chain, signed head, truncation detection, portable
  locking, tamper tests.
- Storage: key rotation/segmentation/retention **not implemented** (documented in
  `STORAGE_SECURITY_REPORT.md`); same-user attacker boundary remains.

## H. Performance

Measured locally (full details/method in `PERFORMANCE_REPORT.md`):
in-process hook medians 1.29 ms (PostToolUse), 1.48 ms (Stop), 2.29 ms (PreCompact),
3.10 ms (TaskCompleted); CLI subprocess ~96–99 ms (interpreter startup dominated);
store append median 0.77 ms, load 60 records 0.65 ms. No live-session overhead measurement.

## I. Remaining limitations

| Limitation | Classification |
|---|---|
| Authenticated Claude Code runtime (live hooks, MCP-in-session, strict block, compaction, subagents) | **Blocked** (no login; no credentials used) |
| Plugin validation + load without auth (CLI 2.1.353) | **Resolved** (verified) |
| Unwired plugin `userConfig` settings | **Resolved** (removed; env settings implemented/tested) |
| `[verification] mode` in policy TOML not read by hooks | **Accepted** (documented unsupported-to-enforce) |
| Key rotation / backup recovery | **Not attempted** / Accepted (documented) |
| Log segmentation / retention / pruning | **Not attempted** / Accepted |
| Registry/live endpoints | **Mitigated**: read-only live verified for IANA/PyPI/npm/GitHub; negative TLS/IPv6/rebinding not live-tested |
| Synthetic benchmark accuracy vs real-world | **Accepted** (111/111 synthetic only) |
| Windows hook `.cmd` runtime | **Not attempted** (Windows Python CI green on main; hook wrapper untested live) |
| Same-user attacker / TOCTOU / already-displayed text / detector ambiguity | **Accepted** irreducible/documented |
| GitHub Actions CI on v0.3 branch | **Not attempted** (branch unpushed per instruction) |

## J. Independent review

A separate reviewer subagent performed a read-only review of the final diff and wrote
`docs/v0.3/INDEPENDENT_REVIEW.md`: **no BLOCKER/HIGH findings**, verdict "Ready for
review: YES; Ready for release: NO" (live authenticated Claude Code validation remains the
external release blocker). Its F-01 MEDIUM (stale Quickstart statements) and LOW/INFO documentation findings were
fixed in the follow-up doc commit, and F-07 SSL boundary tests were added (final suite:
959 passed, 3 skipped); F-06/F-08 remain documented low/informational items. Lead review is in `SECURITY_REVIEW.md`.

## K. Release readiness

**Ready for independent review on the development branch** — not merged, not pushed, no tag,
no package release, no public announcement. `main` is unchanged. Live Claude Code runtime
validation remains an explicit external blocker before any "runtime validated" claim.

## L. Next recommended milestone

Authenticate an existing Claude Code installation in a user-controlled environment and execute
scenarios A–H in `REAL_RUNTIME_TEST_REPORT.md` (record hook debug logs + state dir + engine
statuses). Only after that consider key rotation and storage retention as a separate storage
milestone.
