# Claude Code Compatibility Matrix (v0.3, 2026-12-19)

**Installed CLI used for checks:** `@anthropic-ai/claude-code@2.1.353` (installed
into an isolated `/tmp` prefix with `HOME=/tmp/vg-claude-home`; **not** added to
PATH; user config untouched). Returned by `claude --version` → `2.1.353 (Claude Code)`.

**Authentication:** none. `claude auth status` → `{"loggedIn": false, "authMethod": "none"}`.
`claude doctor` shows API and platform endpoints reachable, no sign-in, and an unwritable
keychain warning. No prompt was sent and no model was invoked.

**Confidence legend**

| Level | Meaning |
|---|---|
| DOC | Stated in official docs (hooks.md / plugins docs, accessed 2026-12-18). |
| CLI | Confirmed by the installed 2.1.353 CLI (`plugin validate`, `plugin details`, `--help`). |
| LIVE | Observed inside an authenticated Claude Code session. **None performed.** |
| FIXTURE | Verified against documented payload fixtures in this repository. Not a live run. |

## 1. Plugin and toolchain

| Capability | Evidence | Level |
|---|---|---|
| CLI present (isolated) | `claude --version` → `2.1.353` | **CLI** |
| On user PATH | absent (`command -v claude` → not found) | confirmed absent |
| Plugin validation command exists | `claude plugin validate .` → exit 0, "✔ Validation passed" | **CLI** |
| Plugin validation `--strict` | exit 0 clean after icon added and manifest cleanup (only claude.ai/`bin/` advisory); pre-icon run had one icon advisory | **CLI** |
| Plugin loads from disk | `claude --plugin-dir <repo> plugin details verification-gate` prints: Skills 1 (`verification-gate`), Agents 1 (`evidence-reviewer`), Hooks 16, MCP `verification-gate`, token estimate ~89 always-on | **CLI** |
| Hook set listed by CLI | the same 16 events as `hooks/hooks.json` | **CLI** |
| MCP config accepted | `mcpServers.verification-gate` listed by `plugin details`; stdio, `command: verification-gate`, `args: ["mcp"]` (user_config env removed in v0.3; state dir inherited from environment) | **CLI** (load-time only; not exercised by a live model) |
| Authenticated session | `claude auth status` → not logged in; `claude doctor` → not signed in, API endpoints reachable | **CLI** (negative) |
| Runtime hook firing | not observed | **NOT VERIFIED** |
| Model-facing behavior (skill loaded, claim detection in a turn) | not observed | **NOT VERIFIED** |

## 2. Hook events

Official source: <https://code.claude.com/docs/en/hooks> (accessed 2026-12-18);
hook inventory per v0.2 `docs/claude-code/COMPATIBILITY.md` and confirmed against the
2.1.353 CLI's hook list (`plugin details` enumerates the same 16 names).

Columns: DOC = documented contract; CLI = name confirmed by 2.1.353 plugin load;
FIXTURE = adapter tests pass; LIVE = verified in an authenticated session (never).

| Event | Matcher | DOC | CLI | FIXTURE | LIVE | Blocking per docs | Notes / residual risk |
|---|---|---|---|---|---|---|---|
| SessionStart | none | yes | yes | yes (71) | **no** | no | startup/resume/clear/compact/fork; env-var persistence possible; not observed live |
| UserPromptSubmit | none | yes | yes | yes (71) | **no** | yes (`decision:block` / exit 2) | adapter injects session evidence summary only |
| PostToolUse | `Bash` | yes | yes | yes (48 + 71) | **no** | no (observation only) | exit-0 inference replaced by output parsing; still untested against real payload |
| PostToolUseFailure | `Bash` | yes | yes | yes | **no** | no | error-text parsing fixtures only |
| PostToolBatch | none | yes | yes | yes | **no** | yes | blocks before next model call per docs; not observed |
| TaskCompleted | none | yes | yes | yes | **no** | yes | enforced against registered `TaskStore` requirements; not observed live |
| Stop | none | yes | yes | yes | **no** | yes (8-continuation cap) | detection advisory, strict block path exists; not observed live |
| SubagentStop | none | yes | yes | yes | **no** | yes | subagent identity not cross-checked cryptographically |
| PreCompact | manual/auto | yes | yes | yes | **no** | yes (can block compaction) | ledger injection via additionalContext; not observed live |
| PostCompact | manual/auto | yes | yes | yes | **no** | no | records compact summary; not retraced live |
| Interrupt | none | yes | yes | yes | **no** | no | records untrusted context marker only |
| StopFailure | none | yes | yes | yes | **no** | no | audit only |
| CwdChanged | none | yes | yes | yes | **no** | no | namespace note only; store path not re-isolated per cwd (out of scope) |
| DirectoryAdded | none | yes | yes | yes | **no** | no | namespace note only |
| WorktreeCreate | none | yes | yes | yes | **no** | no | records event only; worktree git state not separately namespaced |
| WorktreeRemove | none | yes | yes | yes | **no** | no | records event only |

"48 + 71" refers to `tests/integration/test_claude_code_hooks.py` (48) and
`tests/integration/test_claude_code_lifecycle.py` (71) fixture tests at current `main`.

## 3. Observed CLI validation output (verbatim essence)

```text
$ claude plugin validate .
✔ Validation passed            # exit 0; one advisory about bin/ not being usable on claude.ai
$ claude plugin validate . --strict
✔ Validation passed            # exit 0 after adding .claude-plugin/icon.png; claude.ai bin/ note remains informational
$ claude --plugin-dir . plugin details verification-gate
Hooks (16) … MCP servers (1) verification-gate … Skills (1) … Agents (1) …
$ claude auth status
{"loggedIn": false, "authMethod": "none", ...}
$ claude doctor
API (api.anthropic.com): answered HTTP 200 in 342 ms
Sign-in … Not signed in
Keychain not writable; console login will fail
```

No secret material was read, printed, or stored. `claude doctor` reports reachability only.

## 4. Known gaps and honest labels

1. **No LIVE evidence anywhere in this matrix.** Nothing in this file should be read as
   "verification-gate was observed blocking or allowing a real Claude Code turn."
2. `claude plugin validate` proves manifest/hook/skill/command/agent structure only.
3. `plugin details` proves the loader enumerates components; it does not execute hooks.
4. Windows hook execution (`bin/verification-gate-hook.cmd`) is untested on Windows.
5. Icon added at `.claude-plugin/icon.png`; the remaining validation note concerns `bin/` for claude.ai (Claude Code loads it).
6. `--bare` and `--strict-mcp-config` can disable plugin MCP/hooks; this is documented
   behavior, not a gate bypass bug.
7. Plugin `userConfig` was removed in v0.3; configuration is environment-based (see
   `docs/v0.3/POLICY_ENFORCEMENT_REPORT.md`).

## 5. Reproduction commands

```bash
# isolated, non-global CLI (do NOT add to PATH for normal use)
npm install --prefix /tmp/vg-claude-code @anthropic-ai/claude-code@2.1.353
export CLAUDE_BIN=/tmp/vg-claude-code/node_modules/.bin/claude
export HOME=/tmp/vg-claude-home          # or any scratch dir; never your real profile
"$CLAUDE_BIN" --version
"$CLAUDE_BIN" plugin validate /path/to/verification-gate
"$CLAUDE_BIN" --plugin-dir /path/to/verification-gate plugin details verification-gate
"$CLAUDE_BIN" auth status                  # expected: loggedIn false on a fresh machine
"$CLAUDE_BIN" doctor                       # connectivity only; not an installation test
```

No authenticated session was attempted. Do not paste credentials into this repository.