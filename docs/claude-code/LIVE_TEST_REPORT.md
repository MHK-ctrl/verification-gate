# Claude Code live-test report

**Repository:** `verification-gate` v0.2.0 (package and plugin manifest)  
**Date:** 2026-12-18; manifest/hook fixes re-checked 2026-12-19  
**Environment:** macOS (darwin), Python 3.13 venv at `.venv`

This report separates four levels of validation so that no result is read as a
stronger claim than it is:

1. **Static compatibility validation** — JSON parsing, referenced-path checks,
   manifest field checks against the official plugin documentation, hook-event
   coverage, frontmatter presence, MCP tool registration.
2. **Fixture-based adapter validation** — the Python hook adapter and MCP server run
   against documented payload shapes, plus direct CLI demonstrations.
3. **Real CLI validation** — `claude` itself, `claude plugin validate`,
   `claude --plugin-dir`.
4. **Authenticated session testing** — a signed-in interactive or `-p` session with
   the plugin loaded, real hooks firing, real MCP calls, compaction, and subagents.

**Level 1 and level 2 were performed. Levels 3 and 4 were not possible. The `claude`
CLI is not installed in this environment.**

---

## 1. Blocker: no Claude Code CLI

Exact commands and output:

```console
$ command -v claude || echo absent
absent
```

```console
$ claude --version || true
zsh:1: command not found: claude
```

Consequences:

- No `claude plugin validate` run.
- No `claude --plugin-dir` session.
- No real hook invocation by Claude Code.
- No authenticated session, no `/mcp`, `/hooks`, `/plugin`, or `/reload-plugins`.
- No live compaction, task, or subagent event.
- No real MCP transport test against Claude Code; the MCP server was exercised
  in-process by `tests/integration/test_mcp.py`.

This is an environment blocker, not a skipped step.

---

## 2. Level 1 — static compatibility validation (performed)

### 2.1 JSON files parse

```console
$ .venv/bin/python -m json.tool .claude-plugin/plugin.json >/dev/null && echo plugin.json-ok
plugin.json-ok
$ .venv/bin/python -m json.tool hooks/hooks.json >/dev/null && echo hooks-ok
hooks-ok
$ .venv/bin/python -m json.tool .mcp.json >/dev/null && echo mcp-ok
mcp-ok
```

All three exited `0`. No JSON file was modified for this task.

### 2.2 Manifest references and layout

Command: `.venv/bin/python` script reading the three JSON files and the filesystem.
Output:

```text
manifest name/version: verification-gate 0.2.0
package version: 0.2.0
skill dir: ./skills/ exists: True SKILL.md: True
command: verify ./commands/verify.md True
command: verify-status ./commands/verify-status.md True
command: verify-release ./commands/verify-release.md True
agent: ./agents/evidence-reviewer.md True
top-level hooks key: False
hooks file: True
hook script executable: True
hook events: 16 ['CwdChanged', 'DirectoryAdded', 'Interrupt', 'PostCompact', 'PostToolBatch', 'PostToolUse', 'PostToolUseFailure', 'PreCompact', 'SessionStart', 'Stop', 'StopFailure', 'SubagentStop', 'TaskCompleted', 'UserPromptSubmit', 'WorktreeCreate', 'WorktreeRemove']
mcp servers manifest/.mcp.json: ['verification-gate'] ['verification-gate']
userConfig keys: ['evidenceFreshnessMinutes', 'mode', 'stateDir', 'strictBlockLimit']
```

Conclusion: every referenced component path exists; the hook script is executable;
the manifest and `.mcp.json` declare the same server name; the manifest has no
top-level `hooks` key, so only the default `hooks/hooks.json` is loaded.

### 2.3 Hook-event coverage in the adapter

Command: import `SUPPORTED_EVENTS` and compare with the configured events. Output:

```text
configured events: 16
supported events: 16
missing from supported: []
supported not configured: []
```

All 16 configured events are implemented by the adapter. `SessionEnd` is no longer
configured, and `SUPPORTED_EVENTS` intentionally does not include it.

### 2.4 Manifest field validation against the official reference

Checked with an inline script against the `userConfig` rules in
`https://code.claude.com/docs/en/plugins/manifest-reference` (accessed 2026-12-18).
Output:

```text
mode type= string type_ok= True unknown_keys= []
stateDir type= string type_ok= True unknown_keys= []
strictBlockLimit type= number type_ok= True unknown_keys= []
evidenceFreshnessMinutes type= number type_ok= True unknown_keys= []
```

The official reference states that `userConfig` option objects are **strict**. The
accepted fields are `type`, `title`, `description`, `required`, `default`,
`options`, `multiple`, `sensitive`, `min`, `max`; accepted types are `string`,
`number`, `boolean`, `directory`, `file`. The manifest now satisfies those rules:
`mode` uses `options`, the two limits use `type: "number"` with `min`/`max`, and no
unknown keys remain.

Expected validator result after the fixes, not observed because the CLI is absent:

| Check | Current manifest | Expected result |
|---|---|---|
| `userConfig.mode` | `options: [advisory, strict, disabled]`, default `advisory` | Accepted |
| `userConfig.strictBlockLimit` | `type: number`, `min: 1`, `max: 10`, default `3` | Accepted |
| `userConfig.evidenceFreshnessMinutes` | `type: number`, `min: 1`, `max: 10080`, default `10` | Accepted |
| `userConfig.stateDir` | `type: string`, `required: false` | Accepted |
| Top-level `hooks` | absent | Default `hooks/hooks.json` loads once |
| Component paths | all exist inside the plugin root | Accepted |

`claude plugin validate` is therefore expected to print `Validation passed` (or
`Validation passed with warnings`). This remains an expectation until a user runs it.

### 2.5 Other static findings

| Finding | Evidence | Impact |
|---|---|---|
| `strictBlockLimit` is valid but not read. | Adapter constant `DEFAULT_STOP_BLOCK_CAP = 3`; no user-config lookup. | The block cap stays 3 regardless of the manifest value. |
| `evidenceFreshnessMinutes` is valid but not read. | Engine uses per-claim defaults and `max_evidence_age_seconds`. | The manifest value does not change freshness. |
| `mode` user option is valid but not connected. | Claude exports `CLAUDE_PLUGIN_OPTION_MODE`; `bin/verification-gate-hook` does not map it to `VERIFICATION_GATE_MODE`. | Use `export VERIFICATION_GATE_MODE=...`, not `/plugin configure` alone. |
| `stateDir` is applied only to the MCP server env. | `plugin.json` `mcpServers...env`; hook command has no state env. | Hooks read `VERIFICATION_GATE_STATE_DIR` from the environment. Export the same path to keep stores aligned. |
| `TaskCompleted` and `PostToolBatch` are not enforcement points. | Handlers record `context_summary`; source comments say "placeholder"/"Future". | They cannot block unsupported completion. |
| The repository's own structural validator does not check `userConfig`. | `scripts/validate_plugin.py`; `tests/unit/test_plugin_structure.py`. | `plugin structure: OK` is not a substitute for `claude plugin validate`. |

The MCP server registers twelve tools, matching the skill's tool table (the reviewer
agent allowlists nine of them): `claim_evidence`, `get_claim`, `list_evidence`,
`verify_filesystem`, `verify_git`, `verify_git_remote`, `probe_http`, `begin_task`,
`get_task`, `register_requirements`, `get_session_status`,
`get_verification_report`. The earlier three-tool mismatch is no longer present.

### 2.6 Diagnostics commands

```console
$ .venv/bin/verification-gate plugin path
/absolute/path/to/verification-gate

$ .venv/bin/verification-gate plugin show | .venv/bin/python -c 'import json,sys; m=json.load(sys.stdin); print("name",m["name"],"version",m["version"],"hooks_key", "hooks" in m, "userConfig_keys", sorted(m["userConfig"]))'
name verification-gate version 0.2.0 hooks_key False userConfig_keys ['evidenceFreshnessMinutes', 'mode', 'stateDir', 'strictBlockLimit']

$ .venv/bin/verification-gate health --root . | .venv/bin/python -c 'import json,sys; d=json.load(sys.stdin); print({k:d[k] for k in ("engine_version","mode","enforcement","lock_backend","plugin","mcp")})'
{'engine_version': '0.2.0', 'mode': 'advisory', 'enforcement': 'ACTIVE', 'lock_backend': 'fcntl', 'plugin': {'bundled': True, 'manifest': True}, 'mcp': {'importable': True}}

$ .venv/bin/verification-gate schema --check schemas
{
  "ok": true,
  "schemas": [
    "claim-submission",
    "evidence-record",
    "claim-assessment"
  ]
}
```

All exited `0`. `health` with `VERIFICATION_GATE_MODE=strict` printed
`mode strict enforcement ACTIVE`.

### 2.7 Frontmatter presence

The skill, three commands, and agent each start with a YAML frontmatter block
containing `name` and `description`. `claude plugin validate` also checks these, but
it was not run. Static inspection only.

---

## 3. Level 2 — fixture-based validation (performed)

### 3.1 Hook adapter tests

```console
$ .venv/bin/pytest -o addopts= -q tests/integration/test_claude_code_hooks.py
................................................                         [100%]
48 passed in 0.16s
```

Coverage includes: successful and failed Bash collection, background/interrupted/
truncated commands, git push classification, non-Bash ignore, secret redaction,
advisory warnings, strict blocks, block caps, independent subagent counters,
disabled mode, malformed/oversized input fail-open, invalid mode, and single-line
JSON output.

### 3.2 Plugin structure tests

```console
$ .venv/bin/pytest -o addopts= -q tests/unit/test_plugin_structure.py
....                                                                     [100%]
4 passed in 0.01s
```

```console
$ .venv/bin/python scripts/validate_plugin.py
plugin structure: OK
```

This validator checks manifest shape, component paths, hook event names, handler
types, and the executable bit. It does **not** check the strict `userConfig` keys, so
it is a weaker check than `claude plugin validate` (still not run).

### 3.3 Lifecycle event tests

```console
$ .venv/bin/pytest -o addopts= -q tests/integration/test_claude_code_lifecycle.py
.......................................................................  [100%]
71 passed in 0.60s
```

Coverage includes every supported event's stream contract, `SessionStart`,
`UserPromptSubmit`, `PostToolBatch`, `TaskCompleted`, `PreCompact`, `PostCompact`,
lifecycle accounting, disabled mode, malformed payloads, and CLI `--event` dispatch.

### 3.4 Health command tests

```console
$ .venv/bin/pytest -o addopts= -q tests/integration/test_health.py
....                                                                     [100%]
4 passed in 1.56s
```

`verification-gate health --root .` exits `0` and reports store integrity, lock
backend, bundled-plugin presence, and MCP importability without a Claude Code
session. The tests also cover `plugin path`, `plugin show`, and `schema --check`.

### 3.5 Core MCP server tests

```console
$ .venv/bin/pytest -o addopts= -q tests/integration/test_mcp.py
.......                                                                  [100%]
7 passed in 3.06s
```

Coverage includes: tool list identity/descriptions, `file_exists` verification,
`get_claim`, persistence, contradicted/unverified statuses, invalid/forged
submissions, evidence listing, and `VERIFICATION_GATE_ROOT` handling.

These tests use an in-process MCP client. They do **not** prove that Claude Code's
MCP client can spawn and talk to this server.

### 3.6 Extended MCP tool tests (1 failure at last run)

```console
$ .venv/bin/pytest -o addopts= -q tests/integration/test_mcp_tools.py
......F..                                                                [100%]
1 failed, 8 passed in 5.04s
```

This file exercises `verify_git_remote`, `probe_http`, the task store, and the
status/report tools. The remaining failure was
`test_task_workflow_requirements_are_not_evidence`: `begin_task` accepted a
requirement the test expected it to reject, and later rejected a `path` parameter the
test expected it to accept. The file changed repeatedly while other processes edited
source and tests, so re-run it before quoting a pass count. This is a source/test
ownership issue, not a documentation change.

### 3.7 Direct CLI demonstrations

Run against temporary project/state directories. Exact commands are in
`docs/claude-code/QUICKSTART.md` §8–§10. Observed:

| Operation | Result |
|---|---|
| `PostToolUse` + `pytest -q` (12 passed) | `test_run` evidence `ev_de358…`, `additionalContext` returned, exit 0. |
| `claim tests_passed` referencing it | `VERIFIED`, `supported: true`, exit 0. |
| `claim file_exists` with no evidence refs | `VERIFIED` from independent filesystem validator, exit 0. |
| `PostToolUseFailure` + exit 1 | `test_run` evidence `ev_e22c…`, exit 0. |
| `claim tests_passed` referencing failed run | `CONTRADICTED`, `contradicted_by` set, exit 1. |
| `Stop` advisory with unsupported deployment | `systemMessage` warning, no `decision`, exit 0. |
| `Stop` strict with unsupported deployment | `{"decision":"block",...}`, `block 1 of 3`, exit 0. |
| `SubagentStop` strict | Block, per-subagent counter, exit 0. |
| `TaskCompleted` strict | `systemMessage` reminder, no `decision`, exit 0. |
| `PreCompact` | Evidence ledger in `additionalContext`, exit 0. |
| `PostCompact` | Recording warning, exit 0. |
| `--mode disabled` with invalid JSON | No output, no stderr, exit 0 (stdin not read). |

These demonstrate adapter behavior against documented payload shapes. They are not
live Claude Code events.

---

## 4. Level 3 — real CLI validation (blocked)

Not performed. When a machine has the CLI, run these exact commands from the
repository root and keep the output with this report.

```bash
# 1. CLI present and version
claude --version

# 2. Authoritative plugin validation
claude plugin validate /absolute/path/to/verification-gate
claude plugin validate /absolute/path/to/verification-gate --strict

# 3. Session-only load and component listing
claude --plugin-dir /absolute/path/to/verification-gate plugin list
claude --plugin-dir /absolute/path/to/verification-gate plugin list --json

# 4. Start a session with debug logging and strict mode through the environment
export PATH="/absolute/path/to/verification-gate/.venv/bin:$PATH"
export VERIFICATION_GATE_MODE=strict
claude --plugin-dir /absolute/path/to/verification-gate --debug
```

Inside the session, run:

```text
/plugin
/plugin errors
/hooks
/mcp
/reload-plugins
/verification-gate:verify-status
```

Then trigger a real hook with a harmless Bash command (for example `pytest -q` in a
scratch project), and check evidence outside the session:

```bash
verification-gate evidence --root /absolute/path/to/scratch-project --limit 5
```

Expected results after the manifest fixes:

- `claude plugin validate` prints `Validation passed` (or `Validation passed with warnings`).
- `/plugin errors` is empty.
- `/hooks` lists 16 events.
- `/mcp` shows `verification-gate` connected.
- The Bash call produces one `ev_...` per event, not two.
- A claim referencing that evidence returns `VERIFIED`.
- With `VERIFICATION_GATE_MODE=strict`, an unsupported `Stop` claim returns a block
  reason and the turn continues.

Any deviation is a live-test failure and should be recorded verbatim.

---

## 5. Level 4 — authenticated session testing (blocked)

Not performed. Still unverified:

- Interactive session startup with the plugin.
- Real `PostToolUse` / `PostToolUseFailure` payloads and timing.
- Whether hooks run once or twice with this manifest.
- `Stop` enforcement in a real turn, including continuation behavior after a block.
- `SubagentStop`, `TaskCompleted`, `PostToolBatch`, `PreCompact`, `PostCompact` in a
  real session.
- `/verification-gate:verify`, `verify-status`, and `verify-release` command
  expansion.
- The `evidence-reviewer` agent and its tool allowlist.
- MCP handshake, tool discovery, and tool calls from Claude Code.
- `/reload-plugins` behavior after editing the plugin.
- Compaction: ledger injection, summary recording, and post-compaction claims.
- Session IDs and agent IDs as Claude Code actually supplies them.
- Managed-settings, permission, and `--no-hooks` interactions.
- Minimum supported Claude Code version.

---

## 6. Verdict

| Level | Status |
|---|---|
| Static compatibility validation | **Performed.** JSON valid, paths present, 16 events configured and 16 implemented, 12 MCP tools registered, manifest `userConfig` matches the official strict fields. |
| Fixture-based adapter validation | **Performed.** 48 hook, 4 plugin-structure, 71 lifecycle, 4 health, and 7 core MCP tests passed (134). Extended MCP tools: 8 passed, 1 failed. Direct CLI demos reproduced. |
| Real CLI validation | **Blocked.** `claude` is not installed. |
| Authenticated session testing | **Blocked.** No CLI, no session. |

**Remaining live-test blocker:** install a Claude Code CLI version that supports
plugins and `--plugin-dir`, then run §4 and §5. The manifest and hook-tree fixes are
in place; what remains is proving that the real loader validates the plugin, fires
each hook once, supplies the expected payloads, and enforces `Stop` under
`VERIFICATION_GATE_MODE=strict`. Until then, the plugin's developer experience is
documented and statically checked, but not proven in Claude Code.
