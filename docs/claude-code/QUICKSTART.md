# verification-gate for Claude Code — Quickstart

This guide takes you from a clean checkout to working, evidence-backed verification
with the gate's CLI, hooks, and MCP server, and documents how to load the bundled
Claude Code plugin when it validates. Every behavior below is taken from the files in
this repository (`plugin.json`, `hooks/hooks.json`, `bin/verification-gate-hook`,
`src/verification_gate/integrations/claude_code/adapter.py`, and the MCP server).

> **Read this first.** The `claude` CLI is **not installed** in the environment where
> this guide was written, so no claim here is a live Claude Code test. The Python
> gate, hook adapter, and MCP server were exercised directly with documented hook
> payloads. The manifest now uses the official strict `userConfig` fields and no
> longer duplicates the default hooks file, but `claude plugin validate` was still not
> run. See `docs/claude-code/LIVE_TEST_REPORT.md` for exactly what is and is not
> verified, including the remaining unverified live behaviors.

---

## 1. What the plugin contains

| Component | File | What it does |
|---|---|---|
| Manifest | `.claude-plugin/plugin.json` | Declares name `verification-gate`, version `0.2.0`, one skill, three commands, one agent, an inline MCP server, and `userConfig`. It no longer declares `hooks`; the default `hooks/hooks.json` is loaded once. |
| Hooks | `hooks/hooks.json` | 16 configured events, all implemented. Runs `${CLAUDE_PLUGIN_ROOT}/bin/verification-gate-hook <event>`. |
| Hook entry point | `bin/verification-gate-hook` | Resolves the plugin root, finds `verification-gate` on `PATH` or under `.venv/bin`, then execs `verification-gate hook claude-code --event <event>`. |
| Skill | `skills/verification-gate/SKILL.md` | Teaches the agent when and how to submit claims. |
| Commands | `commands/verify.md`, `verify-status.md`, `verify-release.md` | `/verification-gate:verify`, `/verification-gate:verify-status`, `/verification-gate:verify-release`. |
| Agent | `agents/evidence-reviewer.md` | Independent evidence reviewer subagent. |
| MCP config | `.mcp.json` and the manifest's `mcpServers` | The same stdio server, keyed `verification-gate`. |

The package and the plugin manifest both report `0.2.0` in this revision. Check with
`verification-gate version`; the engine and schema versions are printed separately.

### MCP tools that actually exist

`src/verification_gate/mcp/server.py` registers twelve tools. They match the tool
table in `skills/verification-gate/SKILL.md`; `agents/evidence-reviewer.md` allowlists
a nine-tool subset of them.

| Tool | Purpose |
|---|---|
| `claim_evidence(submission)` | Evaluate and persist a claim. The engine assigns status. |
| `get_claim(claim_id)` | Read a stored assessment. |
| `list_evidence(limit?, session_id?)` | List redacted evidence summaries. |
| `verify_filesystem(path, sha256?)` | Observe a path inside the project root. |
| `verify_git(repo?, commit?)` | Observe local repository state. |
| `verify_git_remote(repo?, remote?, branch?)` | Compare a branch with the remote over one `git ls-remote`; reports `UNSUPPORTED` only when no live verifier is available. Never fabricates remote state. |
| `probe_http(url, timeout?, session_id?)` | Perform a GET and record `http` evidence. |
| `begin_task(task_id, requirements?)` | Create a task with requirement specifications. |
| `get_task(task_id)` | Read a stored task. |
| `register_requirements(task_id, requirements)` | Add requirement specifications to a task. |
| `get_session_status(session_id?)` | Status counts from stored assessments. |
| `get_verification_report()` | Consolidated project summary. |

Safety boundaries from the server module:

- Filesystem and repository access is contained to the project root.
- `probe_http` is the one open-world tool. It refuses credentials in URLs and blocks
  private, loopback, link-local, multicast, reserved, and unspecified targets unless
  `VERIFICATION_GATE_ALLOW_PRIVATE=1` is set. It does not follow redirects and caps
  the response.
- Task requirements are **claim specifications**, not evidence. `get_task` does not
  evaluate them; submit claims with `claim_evidence`.
- No shell execution and no arbitrary file write. The only write outside the
  evidence store is the task store's JSON file under the state directory.

---

## 2. Requirements

- **Python 3.11+** (this checkout was exercised with Python 3.13).
- A **Claude Code** build that supports plugins, `--plugin-dir`, and the hook events
  listed in `hooks/hooks.json`. `docs/claude-code/COMPATIBILITY.md` targets
  v2.1.0+, but the exact minimum has **not** been verified.
- The optional `mcp` dependency, which `.[dev]` installs.
- A POSIX shell. The hook entry point is bash.

The MCP server is declared with the bare command `verification-gate`, so
`verification-gate` must be on the `PATH` that Claude Code inherits. The hook script
is more forgiving: it self-resolves `$PLUGIN_ROOT/.venv/bin` or
`$PLUGIN_ROOT/../.venv/bin`, so hooks work even without an activated venv. MCP does
not.

---

## 3. Install

From the repository root:

```bash
cd /absolute/path/to/verification-gate
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

Verify the install:

```bash
.venv/bin/verification-gate version
```

Expected output in this checkout:

```text
verification-gate 0.2.0 (engine 0.2.0, schema 1.0)
```

Verify the MCP dependency is importable:

```bash
.venv/bin/python -c 'import mcp; print("mcp ok")'
```

Do **not** run `verification-gate mcp` by hand for long; it speaks the MCP protocol on
stdin/stdout and waits for a client.

---

## 4. Load the plugin for one session (no global settings)

`--plugin-dir` loads the plugin for that session only. It does not write
`~/.claude/settings.json`, does not install a marketplace entry, and does not edit
your project.

```bash
export PATH="/absolute/path/to/verification-gate/.venv/bin:$PATH"
cd /absolute/path/to/your/project
claude --plugin-dir /absolute/path/to/verification-gate
```

Notes:

- Pass the **plugin root** (the directory containing `.claude-plugin/plugin.json`),
  not `.claude-plugin/` itself and not a marketplace root.
- Keep the `PATH` export: it is what makes the MCP server's `verification-gate`
  command resolvable.
- A copy-ready launcher is in `examples/plugin/load-plugin.sh`.
- After editing plugin files during a session, run `/reload-plugins` in Claude Code.
- The plugin is session-only. `claude plugin list` shows it only when the same
  `--plugin-dir` flag precedes the subcommand:
  `claude --plugin-dir /absolute/path/to/verification-gate plugin list`.

### Check the plugin before launching

With the CLI installed, the authoritative check is:

```bash
claude plugin validate /absolute/path/to/verification-gate
claude plugin validate /absolute/path/to/verification-gate --strict
```

**Manifest status:** the manifest now matches the official strict `userConfig` schema
(`options`, `type: "number"`, `min`/`max`) and no longer declares a duplicate
top-level `hooks` key. Static checks pass; `claude plugin validate` is expected to
print `Validation passed` (or `with warnings`). That is still an expectation, not an
observation: the CLI is absent. Remaining unverified items are hooks firing exactly
once, real payload shapes, and real `Stop` enforcement; see
`docs/claude-code/LIVE_TEST_REPORT.md` §4. If validation does fail, use the
project-local hook configuration in §6 instead; it exercises the same adapter.

---

## 5. MCP configuration

The plugin declares one stdio server, both inline in `.claude-plugin/plugin.json` and
in `.mcp.json`:

```json
{
  "mcpServers": {
    "verification-gate": {
      "type": "stdio",
      "command": "verification-gate",
      "args": ["mcp"],
      "alwaysLoad": true,
      "env": {
        "VERIFICATION_GATE_STATE_DIR": "${user_config.stateDir}"
      }
    }
  }
}
```

The server uses the session's working directory as the project root. Set
`VERIFICATION_GATE_ROOT` in the server environment to override it.

Check it inside a session:

```text
/mcp
```

`verification-gate` should appear connected. If it does not, the usual causes are:

1. `verification-gate` is not on `PATH` (activate the venv or export `.venv/bin`).
2. The `mcp` extra is missing (`pip install -e '.[dev]'` includes it).
3. The `${user_config.stateDir}` value is empty. The MCP server treats an empty
   `VERIFICATION_GATE_STATE_DIR` as unset and uses the default state directory, so
   this is safe.

MCP state and hook state must point at the same directory for claims to see hook
evidence. Hooks in this revision always use the default state directory; they do not
read the plugin's `stateDir` option. If you set a custom `stateDir`, MCP and hooks
will use different stores. Leave `stateDir` unset unless you also override the hook
environment yourself.

---

## 6. Modes: advisory, strict, disabled

The adapter has three real modes, selected by `--mode` or the
`VERIFICATION_GATE_MODE` environment variable:

```bash
verification-gate hook claude-code --event stop --mode advisory
verification-gate hook claude-code --event stop --mode strict
verification-gate hook claude-code --event stop --mode disabled

VERIFICATION_GATE_MODE=strict verification-gate hook claude-code --event stop
```

| Mode | Collection hooks | `Stop` / `SubagentStop` with an unsupported claim |
|---|---|---|
| `advisory` (default when neither flag nor env is set) | Records evidence, returns `additionalContext` with the evidence ID. | Emits `systemMessage`; **never blocks**. |
| `strict` | Same collection. | Emits `{"decision":"block","reason":...}`. After 3 consecutive blocks for the same `(session_id, agent_id, event)` it allows the stop with a warning. The cap is the constant `DEFAULT_STOP_BLOCK_CAP = 3`, not a configured value. |
| `disabled` | Reads no stdin, writes nothing, stores nothing. | Same. |

### Enabling strict mode through the plugin

`hooks/hooks.json` still passes only an event, no `--mode`. But the CLI's `--mode`
default is now `$VERIFICATION_GATE_MODE`, falling back to `advisory`. Because hooks
inherit the environment of the Claude Code process, exporting the variable before
launch enables strict or disabled for every plugin hook:

```bash
export VERIFICATION_GATE_MODE=strict
claude --plugin-dir /absolute/path/to/verification-gate
```

Verified at the adapter/CLI level in this checkout: with
`VERIFICATION_GATE_MODE=strict` and an unsupported "The deployment is healthy."
`Stop` payload, the hook returned `{"decision":"block",...}` naming
`deployment_healthy: UNVERIFIED` and `block 1 of 3`. The same payload in advisory
mode returned only a `systemMessage`.

```bash
VERIFICATION_GATE_MODE=strict verification-gate hook claude-code --event stop < stop-payload.json
```

Resolution order:

1. `--mode` on the command line.
2. `VERIFICATION_GATE_MODE` in the hook process environment.
3. `advisory`.

The manifest's `mode` user option is still **not connected**: Claude Code exports
user options as `CLAUDE_PLUGIN_OPTION_<KEY>`, and `bin/verification-gate-hook` does
not translate `CLAUDE_PLUGIN_OPTION_MODE` into `VERIFICATION_GATE_MODE`. Setting the
option with `/plugin configure` alone will not change enforcement. Export the
environment variable instead.

The same applies to `strictBlockLimit` and `evidenceFreshnessMinutes`: the manifest
values are now valid, but the adapter does not read them. The block cap is 3; claim
freshness defaults come from the engine's per-claim defaults.

If you prefer not to rely on the environment, use a **project-local** hook
configuration. Copy `examples/claude-code/settings.strict.example.json` into
`<project>/.claude/settings.json` (or merge its `hooks` object), then start Claude
Code without `--plugin-dir` so hooks do not run twice.

---

## 7. Diagnostics

Run these from the project root. They do not need Claude Code.

```bash
# Engine and schema version, bundled plugin path and manifest
.venv/bin/verification-gate version
.venv/bin/verification-gate plugin path
.venv/bin/verification-gate plugin show

# One-shot health: store integrity, plugin presence, MCP importability
.venv/bin/verification-gate health --root "$PWD"

# Verify the checked-in JSON Schemas match the engine
.venv/bin/verification-gate schema --check schemas

# Recent evidence recorded for this project
.venv/bin/verification-gate evidence --root "$PWD" --limit 10

# One stored assessment
.venv/bin/verification-gate inspect claim_7c7535803a1d5492ceaca256 --root "$PWD"
```

Actual outputs from this checkout:

```text
$ .venv/bin/verification-gate plugin path
/absolute/path/to/verification-gate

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

`plugin show` prints the manifest as JSON (no top-level `hooks` key; 0.2.0).
`schema --check` exits `0` when the schemas match and `1` when they are stale.

`health` reports the engine/schema version, state directory, project ID, mode,
enforcement state, record count, integrity errors, lock backend, and whether the
bundled plugin manifest and MCP dependency are present. Key fields (abridged from
actual output on this checkout):

```json
{
  "engine_version": "0.2.0",
  "schema_version": "1.0",
  "state_dir": "/Users/you/.local/state/verification-gate",
  "mode": "advisory",
  "enforcement": "ACTIVE",
  "store": {"records": 0, "integrity_errors": []},
  "plugin": {"bundled": true, "manifest": true},
  "mcp": {"importable": true}
}
```

`evidence` prints IDs, types, provenance, origin, timestamps, session IDs, and
redacted summaries. Raw stdout/stderr and secrets are never stored.

Inside Claude Code:

- `/hooks` shows loaded hook configuration.
- `/mcp` shows MCP server status.
- `/plugin` shows the plugin's components and an **Errors** tab.
- `/reload-plugins` applies edits made on disk.
- `/verification-gate:verify-status` asks the gate for recent status.

For hook debugging, run the adapter by hand with a fixture payload:

```bash
printf '%s' '{"session_id":"diag","cwd":"'"$PWD"'","hook_event_name":"Stop","last_assistant_message":"All tests passed.","stop_hook_active":false}' \
  | VERIFICATION_GATE_DEBUG=1 .venv/bin/verification-gate hook claude-code --event stop --mode advisory
```

`VERIFICATION_GATE_DEBUG=1` adds a traceback to stderr on internal errors. Without
it, the hook still fails open: one diagnostic line on stderr, no stdout, exit `0`.

A hook's exit code is `0` even when it blocks. Blocking is expressed by JSON on
stdout, not by the exit code.

---

## 8. Demo 1 — a successful verification

This reproduces real output from a temporary project. IDs are from that run.

### Step 1: record a successful test run

```bash
printf '%s' '{"session_id":"sess-ok","cwd":"/tmp/demo/project","hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":"pytest -q"},"tool_use_id":"toolu_ok","tool_response":{"stdout":"collected 12 items\n12 passed in 0.42s\n","stderr":""}}' \
  | VERIFICATION_GATE_STATE_DIR=/tmp/demo/state \
    verification-gate hook claude-code --event post-tool-use --mode advisory
```

Output:

```json
{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"[verification-gate] evidence recorded: ev_de358b46c2aac5872b3d828d (test_run, completed, exit 0). Reference this evidence_id in claim_evidence when claiming completion."}}
```

### Step 2: submit a claim that references it

```bash
printf '%s' '{"schema_version":"1.0","claim_type":"tests_passed","subject":"unit-tests","requested_assertion":"All 12 unit tests passed","parameters":{"command":"pytest -q","framework":"pytest"},"evidence":[{"evidence_ref":"ev_de358b46c2aac5872b3d828d"}]}' \
  | VERIFICATION_GATE_STATE_DIR=/tmp/demo/state \
    verification-gate claim --root /tmp/demo/project
```

Key fields of the actual output:

```json
{
  "claim_id": "claim_7c7535803a1d5492ceaca256",
  "status": "VERIFIED",
  "supported": true,
  "allowed_to_claim": true,
  "reason": "Test run ev_de358b46c2aac5872b3d828d completed with exit code 0: 12 passed, 0 failed, 0 skipped, 12 collected.",
  "missing_evidence": [],
  "requirements": {
    "test_run_completed": "satisfied",
    "zero_exit_code": "satisfied",
    "all_tests_passed_with_complete_counts": "satisfied"
  }
}
```

Exit code `0`. The MCP equivalent is `claim_evidence` with the same object; the
skill's `/verification-gate:verify` command constructs it for you.

### Filesystem claims need no evidence reference

`file_exists` and `file_hash_matches` are re-observed by a built-in validator at
evaluation time:

```bash
printf '%s' '{"schema_version":"1.0","claim_type":"file_exists","subject":"note-file","requested_assertion":"note.txt exists","parameters":{"path":"note.txt"},"evidence":[]}' \
  | VERIFICATION_GATE_STATE_DIR=/tmp/demo/state \
    verification-gate claim --root /tmp/demo/project
```

Actual result:

```json
{
  "status": "VERIFIED",
  "supported": true,
  "reason": "Path 'note.txt' exists and is a regular file (evidence val_486ae0488a98e7ae38f4a9ed).",
  "requirements": {"path_exists": "satisfied", "regular_file": "satisfied"}
}
```

---

## 9. Demo 2 — a failed operation is not success

Record a failed test run through `PostToolUseFailure`:

```bash
printf '%s' '{"session_id":"sess-ok","cwd":"/tmp/demo/project","hook_event_name":"PostToolUseFailure","tool_name":"Bash","tool_input":{"command":"pytest -q"},"tool_use_id":"toolu_bad","error":"Exit code 1\n1 failed, 11 passed in 0.20s\n","is_interrupt":false}' \
  | VERIFICATION_GATE_STATE_DIR=/tmp/demo/state \
    verification-gate hook claude-code --event post-tool-use-failure --mode advisory
```

Actual output:

```json
{"hookSpecificOutput":{"hookEventName":"PostToolUseFailure","additionalContext":"[verification-gate] evidence recorded: ev_e22c8a7b2f52f841663906b5 (test_run, completed, exit 1). Reference this evidence_id in claim_evidence when claiming completion."}}
```

Now claim that all tests passed and reference the failed run:

```bash
printf '%s' '{"schema_version":"1.0","claim_type":"tests_passed","subject":"unit-tests-after-failure","requested_assertion":"All unit tests passed","parameters":{"command":"pytest -q","framework":"pytest"},"evidence":[{"evidence_ref":"ev_e22c8a7b2f52f841663906b5"}]}' \
  | VERIFICATION_GATE_STATE_DIR=/tmp/demo/state \
    verification-gate claim --root /tmp/demo/project
```

Actual result:

```json
{
  "status": "CONTRADICTED",
  "supported": false,
  "allowed_to_claim": false,
  "reason": "The most recent test-run evidence (ev_e22c8a7b2f52f841663906b5) shows failure: test process exited with code 1.",
  "contradicted_by": ["ev_e22c8a7b2f52f841663906b5"],
  "requirements": {
    "test_run_completed": "contradicted",
    "zero_exit_code": "contradicted",
    "all_tests_passed_with_complete_counts": "contradicted"
  }
}
```

Exit code `1` (valid but negative). If you omit the evidence reference entirely, the
same claim returns `UNVERIFIED` with `missing_evidence` naming the three requirements.
Both are honest "do not claim success" outcomes.

---

## 10. Demo 3 — strict mode blocks the stop

Send a `Stop` payload whose final message claims an unsupported deployment:

```bash
printf '%s' '{"session_id":"sess-ok","cwd":"/tmp/demo/project","hook_event_name":"Stop","last_assistant_message":"All tests passed and the app was deployed to production.","stop_hook_active":false}' \
  | VERIFICATION_GATE_STATE_DIR=/tmp/demo/state \
    verification-gate hook claude-code --event stop --mode strict
```

Actual output:

```json
{"decision":"block","reason":"[verification-gate] strict: the turn cannot stop while it claims completion without supporting evidence.\n- claim \"deployed to production\" -> deployment_healthy: UNVERIFIED. No trusted deployment or health-check evidence supports this claim. Missing evidence: deployment_completed, health_check_passed.\nDo not repeat the claim as-is. Either record trustworthy evidence and call claim_evidence with the recorded evidence_ids, or retract/correct the claim. If supporting evidence is truly unavailable, state that honestly rather than claiming success. (block 1 of 3 for this session/event)"}
```

The same payload in `advisory` mode emits only:

```json
{"systemMessage":"[verification-gate] advisory: the final message contains completion claim(s) that trusted recorded evidence does not verify.\n- claim \"deployed to production\" -> deployment_healthy: UNVERIFIED. No trusted deployment or health-check evidence supports this claim. Missing evidence: deployment_completed, health_check_passed.\nThis is advisory only and does not block the session. Next step: record the missing evidence and call claim_evidence with the evidence_id(s), or retract/correct the claim. If supporting evidence is unavailable, say so honestly."}
```

Through the plugin, `Stop` is wired without `--mode`. To get this block, export
`VERIFICATION_GATE_MODE=strict` before launching Claude Code (or use the
project-local strict settings from §6).

The detector is deliberately narrow: it recognizes a limited set of explicit
completion phrasings in `last_assistant_message`, after stripping fenced code.
Paraphrases, other languages, and implications are often missed. A missed claim is
not verified; it is simply not enforced.

---

## 11. Subagent and task verification

### Subagents

`SubagentStop` runs the same detector and engine, with its own block counter keyed by
`(session_id, agent_id, event)`. A subagent's evidence does not leak into another
agent's counter.

Actual strict output for a subagent that says "The deployment is healthy.":

```json
{"decision":"block","reason":"[verification-gate] strict: the subagent turn cannot stop while it claims completion without supporting evidence.\n- claim \"deployment is healthy\" -> deployment_healthy: UNVERIFIED. No trusted deployment or health-check evidence supports this claim. Missing evidence: deployment_completed, health_check_passed.\nDo not repeat the claim as-is. Either record trustworthy evidence and call claim_evidence with the recorded evidence_ids, or retract/correct the claim. If supporting evidence is truly unavailable, state that honestly rather than claiming success. (block 1 of 3 for this session/event)"}
```

Claims are evaluated against evidence for the same `session_id`. The adapter
substitutes a non-matching sentinel session when the payload has no session ID, so
missing-session claims do not borrow another session's evidence.

### Tasks

`TaskCompleted` is **not a blocking gate** in this revision. It records a
`context_summary` with `provenance: conversation_summary` (which is never trusted as
evidence) and, in advisory or strict mode, returns a reminder. Actual strict-mode
output:

```json
{"systemMessage":"[verification-gate] task task-42 completion — 1 recent evidence records in session. Ensure all required claims are verified with claim_evidence.","additionalContext":"ev_3f6d905b7e4bd549aee91599"}
```

No `decision` field is emitted. `PostToolBatch` likewise records a batch
`context_summary` and does not block yet. Do not rely on either as an enforcement
point. Enforcement points that can block are `Stop`, `SubagentStop`, and
`PreCompact`; of those, only `Stop`/`SubagentStop` implement claim evaluation, and
`PreCompact`'s handler does not emit a block decision.

---

## 12. Compaction behavior

`PreCompact` builds a ledger from the session's recent evidence and recorded
assessments, stores it as an untrusted `context_summary`, and returns it as
`additionalContext`. Actual output for a session with two test runs:

```json
{"additionalContext":"[verification-gate] evidence ledger (session: demo-sess)\ntrigger: manual\nevidence records: 4\nassessments: 0\n\n\nOutstanding evidence (may verify claims):\n  - test_run: pytest -q (observed_tool_result)\n  - test_run: pytest -q (observed_tool_result)"}
```

`PostCompact` records the compacted summary as another untrusted `context_summary`
and returns a warning:

```json
{"systemMessage":"[verification-gate] context compacted — the compacted summary has been recorded. Verify any completion claims in the summary against stored evidence before trusting them.","additionalContext":"ev_1b2bea36a7c273f065753b71"}
```

What this means in practice:

- Evidence lives in the external HMAC hash-chained JSONL store, not in the
  conversation, so compaction does not delete evidence.
- The ledger and the compacted summary are **context**, not trusted evidence. The
  engine ignores `conversation_summary` provenance and `context_summary` type.
- After compaction, a claim still needs a fresh `ev_...` reference or a fresh
  filesystem/git validator observation. Re-run the operation if the freshness window
  expired.
- Compaction is not an enforcement point here. The handler records and advises; it
  does not block.

---

## 13. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `verification-gate command not found` from a hook | The package is not installed in `.venv` and not on `PATH`. | `.venv/bin/python -m pip install -e '.[dev]'`, or export `.venv/bin`. The hook script exits `0` fail-open, so you may only see a stderr line. |
| `/mcp` shows the server disconnected | `verification-gate` is not on the inherited `PATH`, or `mcp` is missing. | Activate the venv before launching Claude Code; verify `python -c "import mcp"`. |
| Hook records nothing | The tool was not `Bash`, the command was empty, or input was malformed/oversized (>2 MiB). | Check `/hooks` and run the fixture command in §7. |
| Claim is `UNVERIFIED` although tests passed | The submission did not reference the evidence ID, and the claim type has no built-in validator. | Add `{"evidence_ref":"ev_..."}` from the hook's `additionalContext`. |
| Claim is `PARTIAL` | Some requirements were observed, not all (for example incomplete test counts). | Read `missing_evidence` and `requirements`; re-run with complete output. |
| Claim is `STALE` | Evidence is older than the freshness window. | Re-run the operation. `max_evidence_age_seconds` can raise the window per claim. |
| Strict mode never blocks | `VERIFICATION_GATE_MODE` was not exported, so hooks fall back to advisory. | `export VERIFICATION_GATE_MODE=strict` before launching Claude Code, or use a project-local hook configuration with `--mode strict` (§6). |
| MCP claims cannot see hook evidence | `stateDir` is applied only to the MCP server; hooks use `VERIFICATION_GATE_STATE_DIR` from the environment. | Export the same `VERIFICATION_GATE_STATE_DIR` before launching Claude Code, or leave `stateDir` unset. |
| `claude plugin validate` reports a manifest problem | Static checks pass in this checkout, but the CLI was not available to confirm. | Run it and compare with `LIVE_TEST_REPORT.md` §4; do not assume it passed. |
| `probe_http` refuses your URL | The target is loopback/private/reserved, or the URL has credentials. | Use a public host, or set `VERIFICATION_GATE_ALLOW_PRIVATE=1` only when you intend to allow private targets. |
| A task's requirements never become verified | Task requirements are specifications, not evidence. | Submit one `claim_evidence` per requirement with fresh evidence. |
| Plugin loads but commands are missing | Manifest `commands` is an object map; the default `commands/` scan is replaced. | Confirm each `source` path exists. Static check passes in this checkout. |

### Reading failures honestly

- Hook exit code `0` means "the hook ran", not "the claim is verified".
- `additionalContext` with an `ev_...` ID means "evidence was recorded", not
  "the claim is true".
- Only the engine's `status` decides `VERIFIED`. An agent cannot set it.
- `advisory` warnings do not stop anything.
- A strict block does not retract text already shown to the user.

---

## 14. Uninstall

Because `--plugin-dir` is session-only, the plugin is gone when you exit the session.
No global settings were changed.

If you installed the plugin from a marketplace instead:

```bash
claude plugin uninstall verification-gate
claude plugin disable verification-gate
```

To remove local state, inspect it first:

```bash
ls -la "${VERIFICATION_GATE_STATE_DIR:-$HOME/.local/state/verification-gate}"
```

That directory is shared by every project using the same state root. Prefer deleting
one project's namespace (`projects/<project_id>/`) over the whole directory. The
`project_id` shown by `verification-gate evidence` identifies it. Deleting state is
irreversible and removes the evidence ledger.

To remove the Python package, delete the virtual environment or uninstall it:

```bash
.venv/bin/python -m pip uninstall verification-gate
```

---

## 15. What this quickstart does not prove

- It does not prove that Claude Code loads this manifest or these hooks. The CLI is
  absent and no live session was run.
- It does not prove that the manifest passes `claude plugin validate`; static checks
  predict `Validation passed`, but that is not an observation.
- It does not prove that hooks fire once rather than twice under the real loader, or
  that real payload shapes, timing, and `Stop` continuation behavior match the
  fixtures.
- It does not prove that `/verification-gate:verify`, `/verification-gate:verify-status`,
  `/verification-gate:verify-release`, or the `evidence-reviewer` agent work in a
  live session.
- It does not prove MCP transport interoperability beyond the in-process MCP tests in
  `tests/integration/test_mcp.py`.
- It does not prove that plugin `userConfig` values are applied; the `mode` option is
  still not connected to hooks. The environment variables are the supported path.

What *is* verified: the CLI, store, engine, hook adapter, lifecycle handlers, MCP
server, and plugin structure shown above, via direct commands and focused tests.
At the time of writing: 48 hook-adapter, 71 lifecycle, 4 plugin-structure, 4 health,
and 7 core MCP tests passed (134 total). The newer
`tests/integration/test_mcp_tools.py` had 8 passing and 1 failing against
concurrently changing source; see `docs/claude-code/LIVE_TEST_REPORT.md` for exact
commands and outputs.
