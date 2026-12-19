# verification-gate × Claude Code Compatibility Record

**Access date:** 2026-12-18 (UTC) — Updated from original research  
**Documentation URLs:**
- Hooks reference: https://code.claude.com/docs/en/hooks (accessed 2026-12-18)
- Hooks guide: https://code.claude.com/docs/en/hooks-guide (accessed 2026-12-18)
- Plugins: https://code.claude.com/docs/en/plugins/overview (accessed 2026-12-18)
- Create plugin: https://code.claude.com/docs/en/plugins/create (accessed 2026-12-18)
- Manifest reference: https://code.claude.com/docs/en/plugins/manifest-reference (accessed 2026-12-18)
- Components: https://code.claude.com/docs/en/plugins/components (accessed 2026-12-18)
- MCP: https://code.claude.com/docs/en/mcp (accessed 2026-12-18)
- MCP quickstart: https://code.claude.com/docs/en/mcp-quickstart (accessed 2026-12-18)

---

## 1. Current Official Hook Event List (35 events)

| Event | Category | Can Block? | Notes |
|---|---|---|---|
| `SessionStart` | Session | Yes | Context-only for command/mcp_tool; can persist env vars |
| `Setup` | Session | Yes | Runs before session starts |
| `UserPromptSubmit` | Turn | Yes | Before Claude processes prompt; `decision:"block"` + `reason` |
| `UserPromptExpansion` | Turn | Yes | After prompt expansion |
| `PreSkillShellCommand` | Tool | Yes | Before skill shell command |
| `PreToolUse` | Tool | Yes | Before tool execution; `updatedInput` can modify |
| `PermissionRequest` | Tool | Yes | When permission needed |
| `PermissionDenied` | Tool | Yes | When permission denied |
| `PostToolUse` | Tool | No* | After tool succeeds; `decision:"block"` only adds reason; `updatedToolOutput` changes what Claude sees |
| `PostToolUseFailure` | Tool | No* | After tool that started fails; exit 2 shows stderr |
| `PostToolBatch` | Tool batch | Yes | After parallel batch; before next model call; stops agentic loop |
| `Notification` | Other | No | Display notification |
| `MessageDisplay` | Other | No | Display-only; `displayContent` replaces on-screen text |
| `SubagentStart` | Subagent | No | Context-only |
| `SubagentStop` | Subagent | Yes | Prevents subagent stopping; same as Stop |
| `TaskCreated` | Task | Yes | When task created; `decision:"block"` |
| `TaskCompleted` | Task | Yes | When task completes; `decision:"block"` |
| `Stop` | Turn | Yes | Main agent finishes; 8-continuation cap; `decision:"block"` + `reason` |
| `StopFailure` | Turn | No | On stop failure; ignores output except `terminalSequence` |
| `Interrupt` | Turn | No | User interrupt; ignores output except `terminalSequence` |
| `TeammateIdle` | Other | No | Teammate idle |
| `InstructionsLoaded` | Config | Yes | When instructions loaded |
| `ConfigChange` | Config | Yes | Config change; `decision:"block"` |
| `CwdChanged` | FS | No | Working directory changed |
| `DirectoryAdded` | FS | No | Directory added to project |
| `FileChanged` | FS | No | File changed |
| `WorktreeCreate` | Git | No | Worktree created |
| `WorktreeRemove` | Git | No | Worktree removed |
| `PreCompact` | Context | Yes | Before compaction; non-blocking stdout = compaction instructions |
| `PostCompact` | Context | No | After compaction; informational |
| `PreModelSwitch` | Model | Yes | Before model switch |
| `PostModelSwitch` | Model | No | After model switch |
| `Elicitation` | Other | — | Elicitation |
| `ElicitationResult` | Other | — | Elicitation result |
| `SessionEnd` | Session | No | Session terminates; 1.5s shared budget |

* `PostToolUse`/`PostToolUseFailure` cannot block/undo the tool call — they only add context or feedback.

---

## 2. Hook Configuration (Current Official)

### Configuration Locations (merge precedence)
1. Managed policy settings (organization)
2. `~/.claude/settings.json` (user, all projects)
3. `.claude/settings.json` (project, committable)
4. `.claude/settings.local.json` (project, local)
5. Plugin `hooks/hooks.json`
6. Skill/subagent frontmatter

### Hook Event Configuration Structure
```json
{
  "hooks": {
    "<event_name>": [
      {
        "matcher": "<pattern>",
        "hooks": [
          {
            "type": "command|http|mcp_tool|prompt|agent",
            "command": "...",
            "args": [...],
            "async": false,
            "asyncRewake": false,
            "shell": "bash|powershell",
            "timeout": 600,
            "onFailure": "continue|block"
          }
        ]
      }
    ]
  }
}
```

### Matcher Patterns
- `"*"` or `""` or omitted → matches all
- Plain string with `,` or `|` → exact list
- Other string → unanchored JS regex
- Tool events: match tool name
- `SubagentStop`: matches agent type
- `PreCompact`/`PostCompact`: match `manual`/`auto`
- `SessionEnd`: matches exit reason
- No matcher support: `UserPromptSubmit`, `PostToolBatch`, `Stop`, `TeammateIdle`, `TaskCreated`, `TaskCompleted`, `WorktreeCreate`, `WorktreeRemove`, `MessageDisplay`

### Command Hook Fields
- `command` (required)
- `args` (exec form when present; otherwise shell form)
- `async` / `asyncRewake`
- `shell`: `bash` / `powershell`
- `timeout` (default 600s for command/http/mcp_tool)
- `onFailure`: `"continue"` or `"block"` (requires v2.1.295+; mcp_tool v2.1.328+; no effect on Stop/SubagentStop/TaskCompleted/TeammateIdle/background async)

### Common stdin fields
`session_id`, `transcript_path`, `cwd`, `permission_mode`, `hook_event_name`, `prompt_id`, `agent_id`, `agent_type`, `effort.level`, `scratchpad_dir` (v2.1.257+)

### Exit Codes
- `0` = success; JSON on stdout parsed if single object
- `2` = blocking error on events that can block; stderr = reason
- Other = non-blocking; proceeds unless `onFailure: "block"`
- On Stop/SubagentStop/TaskCompleted/TeammateIdle/plugin UserPromptSubmit: blank stdout + stderr with "No such file"/"can't open" → exit 2 non-blocking (missing-script heuristic)

### JSON Output Fields
- `continue` (default `true`; `false` ends turn after hook)
- `stopReason`
- `suppressOutput` (no effect)
- `systemMessage`
- `terminalSequence`
- `additionalContext` → system reminder
- `additionalContext`/`systemMessage`/`initialUserMessage`/stdout capped at 10,000 chars
- `decision: "block"` + `reason` for blocking events
- `MessageDisplay`: `hookSpecificOutput.displayContent`

### Timeouts
- `command`/`http`/`mcp_tool`: 600s default
- `prompt`: 30s, `agent`: 60s
- `UserPromptSubmit`/`Interrupt`/`PreModelSwitch`/`PostModelSwitch`: 30s
- `MessageDisplay`: 10s
- `SessionEnd`: 1.5s shared budget (per-hook timeout raises up to 60s; `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS`)

---

## 3. Events Implemented in verification-gate v0.1.0

| Event | Implemented | Purpose |
|---|---|---|
| `PostToolUse` (Bash) | ✅ | Collect `process`/`test_run` evidence; return `additionalContext` with evidence ID |
| `PostToolUseFailure` (Bash) | ✅ | Record completion/exit status; parse test counts from error text |
| `Stop` | ✅ | Scan `last_assistant_message`; evaluate claims; advisory/strict/disabled modes |
| `SubagentStop` | ✅ | Same as Stop; per-(session,agent) block counter (default 3) |

---

## 4. Events NOT Yet Implemented (Priority Order)

| Event | Priority | Implementation Plan |
|---|---|---|
| `PostToolBatch` | **Critical** | Batch-level evidence reconciliation; detect contradictions; block before next model call |
| `SessionStart` | **High** | Initialize session-scoped state; check store integrity; inject verification guidance |
| `UserPromptSubmit` | **High** | Provide verification context before Claude responds; surface incomplete claims |
| `TaskCompleted` | **High** | Task-level verification gates; evaluate mandatory requirements before completion |
| `TeammateIdle` / `SubagentStop` | **High** | Multi-agent evidence isolation; parent-child task relationships |
| `PreCompact` / `PostCompact` | **High** | Evidence ledger generation; summary audit |
| `Interrupt` / `StopFailure` / `SessionEnd` | **Medium** | Lifecycle accounting; mark interrupted operations |
| `CwdChanged` / `DirectoryAdded` / `WorktreeCreate` / `WorktreeRemove` | **Medium** | Project namespace management |
| `PreToolUse` | **Low** | Could block tool execution (out of scope for evidence contract) |
| `PermissionRequest` / `PermissionDenied` | **Low** | Not relevant to evidence collection |
| `MessageDisplay` | **None** | Display-only; cannot block |
| `Notification` / `InstructionsLoaded` / `ConfigChange` / `PreModelSwitch` / `PostModelSwitch` / `Elicitation` / `ElicitationResult` / `SubagentStart` / `Setup` | **None** | Not relevant to verification contract |

---

## 5. Plugin Architecture (Official)

### Plugin Structure
```
<plugin-root>/
├── .claude-plugin/
│   └── plugin.json          # Manifest (optional but recommended)
├── skills/
│   └── <name>/
│       └── SKILL.md
├── agents/
│   └── <name>.md
├── commands/
│   └── <name>.md
├── hooks/
│   └── hooks.json
├── monitors/
│   └── monitors.json
├── output-styles/
│   └── <name>.md
├── themes/
│   └── <name>.json
├── workflows/
│   └── <name>.js
├── bin/
│   └── <executable>
├── scripts/
│   └── <script>
├── .mcp.json                # MCP server definitions
├── .lsp.json                # LSP server configurations
```

### Manifest (plugin.json) Key Fields
```json
{
  "name": "verification-gate",
  "displayName": "Verification Gate",
  "version": "0.2.0",
  "description": "Evidence-first verification for AI agent completion claims",
  "author": { "name": "MHK-ctrl" },
  "defaultEnabled": true,
  "skills": ["./skills/"],
  "commands": { "verify": { "source": "./commands/verify.md", "description": "..." } },
  "agents": ["./agents/evidence-reviewer.md"],
  "hooks": "./hooks/hooks.json",
  "mcpServers": { "verification-gate": { "command": "verification-gate", "args": ["mcp"], "alwaysLoad": true } },
  "userConfig": {
    "mode": { "type": "string", "title": "Verification Mode", "description": "advisory|strict|disabled", "default": "advisory" },
    "stateDir": { "type": "string", "title": "State Directory", "description": "Override default state directory" }
  }
}
```

### Environment Variables Available to Plugin Components
- `${CLAUDE_PLUGIN_ROOT}` — plugin install directory (version-specific)
- `${CLAUDE_PLUGIN_DATA}` — persistent data directory (`~/.claude/plugins/data/<id>/`)
- `${CLAUDE_PROJECT_DIR}` — project directory
- `${user_config.<key>}` — user configuration values (not in monitors)

### Hook Configuration in Plugin
In `hooks/hooks.json`:
```json
{
  "hooks": {
    "PostToolUse": [
      { "matcher": "Bash", "hooks": [{ "type": "command", "command": "${CLAUDE_PLUGIN_ROOT}/bin/verification-gate-hook", "args": ["post-tool-use"], "timeout": 10 }] }
    ],
    "PostToolUseFailure": [...],
    "PostToolBatch": [...],
    "SessionStart": [...],
    "UserPromptSubmit": [...],
    "TaskCompleted": [...],
    "Stop": [...],
    "SubagentStop": [...],
    "PreCompact": [...],
    "PostCompact": [...],
    "Interrupt": [...],
    "StopFailure": [...],
    "SessionEnd": [...],
    "CwdChanged": [...],
    "DirectoryAdded": [...],
    "WorktreeCreate": [...],
    "WorktreeRemove": [...]
  }
}
```

### Plugin Loading
- `claude --plugin-dir ./my-plugin` — load for one session (development)
- `/plugin` in session — install from marketplace
- `claude plugin install <name>@<marketplace>` — CLI install
- Settings layer determines scope: user/project/local

### MCP Server in Plugin
In `.mcp.json`:
```json
{
  "mcpServers": {
    "verification-gate": {
      "type": "stdio",
      "command": "verification-gate",
      "args": ["mcp"],
      "alwaysLoad": true,
      "env": { "VERIFICATION_GATE_STATE_DIR": "${user_config.stateDir}" }
    }
  }
}
```

---

## 6. Skills (Official)

### Skill Structure
```
skills/
└── verification-gate/
    └── SKILL.md
```

### Skill Frontmatter
```markdown
---
name: verification-gate
description: Evidence-first verification for AI agent completion claims
---
# Verification Gate Skill

...
```

### Skill Invocation
- `/verification-gate:verify` — run skill as command
- `/verification-gate:verify-status` — check verification status
- `/verification-gate:verify-release` — verify release publication

### Skill Auto-invocation
- `control` field: `auto` (default), `never`, `always`
- Skills with `auto` load into context when relevant

---

## 7. Compatibility Requirements for verification-gate

### Minimum Claude Code Version
Based on feature usage:
- Core hooks: v2.1.0+
- `PostToolBatch`: v2.1.0+ (available)
- `onFailure`: v2.1.295+ (mcp_tool v2.1.328+)
- `asyncRewake`: v2.1.0+
- `scratchpad_dir`: v2.1.257+
- Plugin system: v2.1.0+
- `TaskCreated`/`TaskCompleted`: v2.1.0+
- `WorktreeCreate`/`WorktreeRemove`: v2.1.0+
- `PreCompact`/`PostCompact`: v2.1.0+

**Target minimum:** v2.1.0 (widely available as of 2026-12-18)

### Pin Tested Version
Will be determined during live testing (Phase 10). Current development environment has no `claude` CLI.

---

## 8. Discrepancies from v0.1.0 Research

| # | v0.1.0 Assumption | Updated Finding |
|---|---|---|
| 1 | 35 events documented | Confirmed — full list above |
| 2 | `PostToolBatch` can block | Confirmed — stops agentic loop before next model call |
| 3 | `TaskCreated`/`TaskCompleted` exist | Confirmed — both support `decision:"block"` |
| 4 | `WorktreeCreate`/`WorktreeRemove` exist | Confirmed — no decision control |
| 5 | `PreCompact` can block compaction | Confirmed — non-blocking stdout = compaction instructions |
| 6 | Plugin system uses `.claude-plugin/plugin.json` | Confirmed — optional manifest |
| 7 | MCP servers in plugin via `.mcp.json` | Confirmed — supports `alwaysLoad` |
| 8 | `${CLAUDE_PLUGIN_ROOT}`/`${CLAUDE_PLUGIN_DATA}` available | Confirmed — substituted in hooks, skills, MCP config |
| 9 | `userConfig` in manifest for user prompts | Confirmed — stored in credential store if `sensitive: true` |
| 10 | Skills get plugin prefix (e.g., `/my-plugin:skill`) | Confirmed — avoids collisions |
| 11 | Plugin hooks merge with settings (hooks run twice if both) | Confirmed — need cleanup after migration |
| 12 | `async` hooks have constraints | Confirmed — separate process; JSON response waits if idle |

---

## 9. Implementation Roadmap

### Phase 1: Plugin Foundation (Agent 1+2)
- [ ] Create `.claude-plugin/plugin.json` manifest
- [ ] Create `hooks/hooks.json` with all lifecycle events
- [ ] Create `skills/verification-gate/SKILL.md`
- [ ] Create `agents/evidence-reviewer.md`
- [ ] Create `commands/verify.md`, `verify-status.md`, `verify-release.md`
- [ ] Create `.mcp.json` with `alwaysLoad: true`
- [ ] Add `userConfig` for mode/stateDir

### Phase 2: Full Hook Implementation (Agent 3)
- [ ] `PostToolBatch` — batch reconciliation, contradiction detection
- [ ] `SessionStart` — session init, integrity check, guidance injection
- [ ] `UserPromptSubmit` — verification context injection
- [ ] `TaskCompleted` — task-level verification gates
- [ ] `PreCompact` — evidence ledger generation
- [ ] `PostCompact` — summary audit
- [ ] `Interrupt`/`StopFailure`/`SessionEnd` — lifecycle accounting
- [ ] `CwdChanged`/`DirectoryAdded`/`WorktreeCreate`/`WorktreeRemove` — namespace management

### Phase 3: Detection & Task Contracts (Agent 4+5)
- [ ] Layered detection (structured claims + improved heuristic + optional LLM)
- [ ] `verification-gate.toml` policy mechanism
- [ ] Task lifecycle API (`begin_task`, `register_requirements`, `evaluate_claim`, `complete_task`)

### Phase 4: Validators & Storage (Agent 6)
- [ ] Git `ls-remote` for remote verification
- [ ] Release registry probes (GitHub Releases, PyPI, npm)
- [ ] HTTP probe improvements (auth, network policy)
- [ ] Cross-platform locking
- [ ] Segmented storage with checkpoints

### Phase 5: MCP Tools (Agent 7)
- [ ] `verify_filesystem`, `verify_git`, `verify_git_remote`
- [ ] `probe_http` (with restrictions)
- [ ] `begin_task`, `get_task`, `register_requirements`
- [ ] `get_session_status`, `get_verification_report`

### Phase 6: Testing & Review (Agent 8)
- [ ] Expanded benchmark (75+ cases)
- [ ] Adversarial tests
- [ ] Independent review
- [ ] Live Claude Code testing (if available)