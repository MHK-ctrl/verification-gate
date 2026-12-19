# Load verification-gate as a Claude Code plugin

This example loads the plugin from this repository with `--plugin-dir`. It is
session-only and writes **no global settings**, no marketplace entry, and no project
configuration.

For the full guide, see `docs/claude-code/QUICKSTART.md`. For what is and is not
verified, see `docs/claude-code/LIVE_TEST_REPORT.md`.

---

## Minimal steps

1. **Install the Python side once.**

   ```bash
   cd /absolute/path/to/verification-gate
   python3 -m venv .venv
   .venv/bin/python -m pip install -e '.[dev]'
   .venv/bin/verification-gate version
   ```

2. **Start Claude Code in your project with the plugin loaded.**

   ```bash
   export PATH="/absolute/path/to/verification-gate/.venv/bin:$PATH"
   cd /absolute/path/to/your/project
   claude --plugin-dir /absolute/path/to/verification-gate
   ```

   The `PATH` export is required for the MCP server, whose command is the bare
   `verification-gate`. Hooks are more forgiving: `bin/verification-gate-hook`
   self-resolves the repository's `.venv/bin`.

   Or use the launcher:

   ```bash
   cd /absolute/path/to/your/project
   /absolute/path/to/verification-gate/examples/plugin/load-plugin.sh
   ```

3. **Check what loaded.**

   Inside the session:

   ```text
   /plugin
   /hooks
   /mcp
   ```

   `/plugin` should list the `verification-gate` plugin and its skill, commands,
   agent, hooks, and MCP server. `/mcp` should show `verification-gate` connected.

4. **Check the install and plugin from the shell (no Claude session needed).**

   ```bash
   verification-gate plugin path
   verification-gate plugin show
   verification-gate health --root /absolute/path/to/your/project
   verification-gate schema --check /absolute/path/to/verification-gate/schemas
   ```

   `health` reports the effective mode (`VERIFICATION_GATE_MODE` or `advisory`),
   store integrity, bundled plugin presence, and MCP importability. `schema --check`
   exits `0` when the checked-in schemas match the engine.

5. **Verify a real operation.**

   Ask Claude to run a harmless test command (for example `pytest -q` in a scratch
   project), then inspect evidence outside the session:

   ```bash
   verification-gate evidence --root /absolute/path/to/your/project --limit 5
   ```

   A `PostToolUse` hook should have recorded a `test_run` or `process` record with an
   `ev_...` ID and `provenance: observed_tool_result`.

6. **Exit the session.**

   The plugin unloads. Nothing was installed globally. If you edited plugin files
   during the session, `/reload-plugins` applies them without restarting.

---

## Status and caveats

Read these before treating the plugin path as proven end to end.

### The manifest is fixed but not validated live

`claude plugin validate` is the authoritative check:

```bash
claude plugin validate /absolute/path/to/verification-gate
claude plugin validate /absolute/path/to/verification-gate --strict
```

Static inspection now passes: `userConfig` uses `options`, `type: "number"`, and
`min`/`max`; the duplicate top-level `hooks` key is gone; 16 events are configured
and all 16 are implemented. Validation is expected to pass. It was **not** observed
because `claude` is not installed in this environment.

### Use the environment for strict mode

`hooks/hooks.json` invokes the hook script with an event but no `--mode`. The CLI's
`--mode` default is `$VERIFICATION_GATE_MODE`, so export it before launching:

```bash
export VERIFICATION_GATE_MODE=strict
claude --plugin-dir /absolute/path/to/verification-gate
```

The manifest's `mode` user option is valid but not connected: the hook script does
not map `CLAUDE_PLUGIN_OPTION_MODE` to `VERIFICATION_GATE_MODE`. `/plugin configure`
alone does not change enforcement. `strictBlockLimit` and
`evidenceFreshnessMinutes` are also valid but not read; the block cap remains 3.

### MCP state and hook state can diverge

`stateDir` is passed only to the MCP server via
`VERIFICATION_GATE_STATE_DIR=${user_config.stateDir}`. Hooks read
`VERIFICATION_GATE_STATE_DIR` from their own environment. Export the same path before
launching if you set a custom directory; otherwise leave `stateDir` unset.

### The MCP server exposes twelve tools

`claim_evidence`, `get_claim`, `list_evidence`, `verify_filesystem`, `verify_git`,
`verify_git_remote`, `probe_http`, `begin_task`, `get_task`,
`register_requirements`, `get_session_status`, and `get_verification_report`.
`probe_http` refuses private/loopback targets unless
`VERIFICATION_GATE_ALLOW_PRIVATE=1` is set.

---

## Fallback: project-local hooks

If you prefer not to rely on the plugin loader or the environment, use the same
adapter through a project-local hook configuration. This does not touch global
settings either.

```bash
cd /absolute/path/to/your/project
mkdir -p .claude
cp /absolute/path/to/verification-gate/examples/claude-code/settings.json .claude/settings.json
```

For enforcement, use the strict example instead:

```bash
cp /absolute/path/to/verification-gate/examples/claude-code/settings.strict.example.json .claude/settings.json
```

These files invoke `verification-gate hook claude-code --mode ...`, so the venv must
be on `PATH`:

```bash
export PATH="/absolute/path/to/verification-gate/.venv/bin:$PATH"
```

Do not run the plugin and the project-local hooks at the same time; the same event
would run twice. This fallback was validated at the adapter level:

```console
$ .venv/bin/pytest -o addopts= -q tests/integration/test_claude_code_hooks.py
................................................                         [100%]
48 passed in 0.16s
```

---

## Files

| File | Purpose |
|---|---|
| `load-plugin.sh` | Resolves the plugin root, puts `.venv/bin` on `PATH`, and execs `claude --plugin-dir <repo>`. No writes. |
| `README.md` | This guide. |

Nothing in this directory edits `~/.claude/settings.json`, `~/.claude.json`, or
`<project>/.claude/settings.json`.

---

## Uninstall

Nothing was installed globally:

- Exit the Claude Code session; the session-only plugin is gone.
- Optionally delete local evidence state after inspecting it:
  `ls "${VERIFICATION_GATE_STATE_DIR:-$HOME/.local/state/verification-gate}"`.
- Remove `.venv` if you no longer need the CLI.

If you installed the plugin from a marketplace instead, use
`claude plugin uninstall verification-gate`.
