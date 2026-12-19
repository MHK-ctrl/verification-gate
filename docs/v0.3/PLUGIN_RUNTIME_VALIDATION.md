# Plugin Runtime Validation (v0.3)

Scope: what could be validated with a real Claude Code CLI without user authentication.
Date: 2026-12-19. CLI: `@anthropic-ai/claude-code@2.1.353` (isolated `/tmp` install,
`HOME=/tmp/vg-claude-home`). User configuration was not modified.

## Results

| Step | Command | Result |
|---|---|---|
| Locate CLI | `command -v claude` (user PATH) | **absent** |
| Obtain non-global CLI | `npm install --prefix /tmp/vg-claude-code @anthropic-ai/claude-code@2.1.353` | **installed, version 2.1.353** |
| Version | isolated `claude --version` | `2.1.353 (Claude Code)` |
| Connectivity | `claude doctor` | api.anthropic.com reachable (HTTP 200); **not signed in**; keychain not writable |
| Auth | `claude auth status` | `{"loggedIn": false, "authMethod": "none"}` |
| Manifest validation | `claude plugin validate .` | **pass, exit 0** (1 advisory: `bin/` not usable for claude.ai; Claude Code loads it) |
| Manifest validation strict | `claude plugin validate . --strict` | **pass, exit 0** after adding `.claude-plugin/icon.png`; only the claude.ai `bin/` note remains |
| Load without install | `claude --plugin-dir <repo> plugin details verification-gate` | **pass**: Skills 1, Agents 1, Hooks 16, MCP `verification-gate` loaded; ~89 always-on tokens projected |
| Install from marketplace | not executed | would write plugin state; not needed for this check; no marketplace provided |
| Authenticated session (`claude -p` / interactive) | **NOT RUN** | no credentials; no user authorization to log in |
| Hook execution by Claude Code | **NOT OBSERVED** | requires an authenticated session |
| MCP handshake from Claude Code | **NOT OBSERVED** | requires an authenticated session |
| Tools/slash commands/agent visibility in session | **NOT OBSERVED** | requires an authenticated session |

## What the load test did prove

1. The plugin directory is accepted by the 2.1.353 loader (`--plugin-dir`).
2. The manifest, hooks file, skills, agents, commands and MCP declaration are parsed
   and enumerated consistently with the repository layout.
3. The hook event names match the loader's known set (no "unknown event" errors).
4. No writes to `~/.claude` occurred during validation (isolated `HOME`).

## What it did not prove

1. That any of the 16 hooks fire in a real turn.
2. That Claude Code interprets `decision: "block"` at `Stop`/`TaskCompleted` as expected.
3. That MCP tools are callable and return engine output to the model.
4. That skill instructions alter model behavior.
5. Any behavior on Windows (`.cmd` wrapper untested here).

## Failure modes observed

| Condition | Observed behavior |
|---|---|
| Validation of `bin/` with claude.ai marketplace rules | Advisory only; command exits 0. |
| Missing marketplace icon (earlier snapshot) | Was advisory under `--strict` (exit 0); fixed by adding `.claude-plugin/icon.png`. |
| No credentials | `auth status` reports `loggedIn: false`; any `claude -p` would fail at auth; not attempted (no spend, no credentials). |
| `--bare` / `--strict-mcp-config` | documented escape hatches that disable plugin hooks/MCP; documented, not a defect |

## Reproduce

```bash
npm install --prefix /tmp/vg-claude-code @anthropic-ai/claude-code@2.1.353
export CLAUDE_BIN=/tmp/vg-claude-code/node_modules/.bin/claude
export HOME=/tmp/vg-claude-home
"$CLAUDE_BIN" plugin validate /path/to/verification-gate
"$CLAUDE_BIN" plugin validate /path/to/verification-gate --strict
"$CLAUDE_BIN" --plugin-dir /path/to/verification-gate plugin details verification-gate
"$CLAUDE_BIN" auth status
"$CLAUDE_BIN" doctor
```

To proceed to a real session a user must authenticate (`claude` then log in or set an API
key they are entitled to use), then run the scenarios in `REAL_RUNTIME_TEST_REPORT.md`.
This repository must not contain credentials.
