# Threat Model

This document analyzes the security boundary of `verification-gate`, identifies
what it protects against, and explicitly documents what it does not.

## 1. Trust boundary

```
┌─────────────────────────────────────────────────────────────────┐
│                    SAME-USER TRUST BOUNDARY                      │
│                                                                  │
│  ┌──────────────┐  ┌──────────────┐  ┌─────────────────────┐   │
│  │ Agent process│  │  Hook proc.  │  │  User / shell /     │   │
│  │ (untrusted)  │  │  (trusted)   │  │  same-user attacker │   │
│  └──────┬───────┘  └──────┬───────┘  └──────────┬──────────┘   │
│         │                │                       │              │
│         ▼                ▼                       ▼              │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                   Evidence Store                         │   │
│  │  HMAC-SHA256 key + hash-chained JSONL (fcntl.flock)     │   │
│  │  0600/0700 perms; integrity checked on every load       │   │
│  └─────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

**Key property:** The evidence store (signing key, logs, locks) is protected by
filesystem permissions (`0600`/`0700`) and integrity checks (HMAC + hash chain).
It is **not** protected against a malicious process running as the same user.
Such a process can rewrite the log, regenerate the key, modify the engine code,
or call the store API directly. This is a fundamental limit of any local-only
scheme.

## 2. What the gate protects against

| Threat | Mitigation | Residual risk |
|---|---|---|
| Agent claims `VERIFIED` without evidence | Engine rejects any caller-supplied `status`; computes from trusted evidence only | None within trust boundary |
| Agent submits inline evidence as proof | Inline evidence is always ignored (`ignored_evidence` kind `inline_<type>`) | None within trust boundary |
| Agent references a compacted summary | Provenance `conversation_summary` is untrusted and ignored | None within trust boundary |
| Agent repeats its own prior assertion | Type `agent_assertion` / provenance `agent_reported` are always ignored | None within trust boundary |
| Stale evidence reused after state changed | Freshness window (`max_evidence_age_seconds` + `expires_at`); validators re-run for file/git claims | TOCTOU race between observation and evaluation |
| Contradictory evidence presented | Latest-observation-wins; conflicting newest timestamps → `CONTRADICTED` | If all evidence is stale, may fall to `UNVERIFIED`/`STALE` |
| Tampered evidence log | HMAC-SHA256 per-line + SHA-256 hash chain; load stops at first error; appends refused | Same-user attacker can rewrite both log and key |
| Path traversal in claim parameters | Paths resolved with `realpath`, contained within project root; `..` rejected in relative paths; absolute paths must resolve inside root | Symlink target outside root is rejected; symlink inside root is followed for git repo detection but contained |
| Symlink confusion (`file_exists`/`file_hash_matches`) | Validators use `lstat` on final component; symlinks reported as `symlink`, never followed | None |
| Shell/command injection via git refs | Git validators use fixed `argv` lists, sanitized env (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, no `HOME`), 5s timeout, no network | None |
| Secret leakage in stored evidence | Command text redacted (bearer tokens, passwords, API keys, GitHub tokens, AWS keys, SSH privates); raw stdout/stderr never stored; hashes/byte counts only | Best-effort redaction; unusual encodings may survive |
| Oversized payloads / DoS | CLI/MCP: 256 KiB JSON cap; hook input: 2 MiB; evidence array ≤ 50; details ≤ 40 keys; command strings ≤ 2000 chars; file hash caps at 512 MiB streaming | None |
| HTTP probe SSRF | CLI-only (not MCP); http/https only; rejects embedded credentials (`@`); no redirects; 4 MiB body cap; 30s timeout; records status/length/hash only, not body | User/agent choosing URL is user decision; probe can reach localhost/private nets |
| MCP tool surface expansion | Only `claim_evidence`, `get_claim`, `list_evidence` exposed; no shell, fs write, or network tools | None |
| Hook infrastructure failure traps session | Adapter fails open: malformed/oversized/invalid input → stderr diagnostic, exit 0, no block | Session continues without verification |
| Malformed hook input / JSON | Size-bounded, strict schema validation; unknown fields rejected; `SchemaValidationError` → ignored | None |

## 3. What the gate does NOT protect against

| Threat | Why | Documentation |
|---|---|---|
| Same-user process rewriting store/key | Key and logs live in same user FS | `LIMITATIONS.md` §Security model limits |
| User disabling hooks (`--no-hooks`, `--bare`, `--settings`) | Hooks are opt-in configuration | `LIMITATIONS.md` §Claude Code hooks |
| Agent using another tool/framework without integration | Integration is per-framework | `LIMITATIONS.md` §Claude Code hooks |
| User interrupt bypassing `Stop` | `Stop` does not run on interrupt | `LIMITATIONS.md` §Claude Code hooks |
| Schema-constrained output bypassing `Stop` block | Turn ends despite block | `LIMITATIONS.md` §Claude Code hooks |
| TOCTOU between validator observation and agent message | Validator observes current state; agent speaks after | `LIMITATIONS.md` §Scope of the contract |
| Remote-side git state changes after local validation | `git_changes_pushed` checks local tracking ref only | `LIMITATIONS.md` §Git and publication checks |
| Release registry not probed | No built-in registry check; requires trusted integrator | `LIMITATIONS.md` §Git and publication checks |
| HTTP probe returning false positive (cached/lying health endpoint) | Single unauthenticated GET | `LIMITATIONS.md` §HTTP probe |
| Evidence collector lying about what it observed | Trust boundary is the gate-owned process | `THREAT_MODEL.md` §Trust boundary |
| Windows support | Uses `fcntl.flock` (POSIX only) | `LIMITATIONS.md` §Platform limits |
| Formal security audit / field study | Not performed | `LIMITATIONS.md` §Security model limits |

## 4. Attack surface by component

### 4.1 Evidence Store (`evidence.py`)

- **Write path:** `append()` holds exclusive `fcntl.flock`, loads and verifies entire existing log, writes one canonical JSON line, flushes, `fsync`. Refuses on integrity failure.
- **Read path:** `load()` verifies HMAC, sequence, hash chain; stops at first error, returns valid prefix + error.
- **Key generation:** `secrets.token_bytes(32)` written with `O_EXCL|O_CREAT` mode `0600`; first-time creation serialized with a separate lock file (`signing.key.lock`) to avoid TOCTOU during creation.
- **Redaction:** `redact_secrets()` applied to command text before storage (common patterns only).

### 4.2 Validators (`validators/filesystem.py`, `validators/git.py`)

- **Filesystem:** `lstat` on contained path; final component not followed; `O_NOFOLLOW` for hashing; 512 MiB max; 1 MiB streaming chunks; `..` in relative paths rejected.
- **Git:** Fixed `argv` (`git rev-parse`, `git status --porcelain=v1 -z`, `git merge-base --is-ancestor`); env sanitized; 5s timeout; no network (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `HOME=/dev/null`); repo path contained.

### 4.3 Engine (`engine.py`)

- **Schema validation:** Strict `additionalProperties: false` at every level; custom format checker for RFC 3339; patterns anchor with negative lookahead for trailing chars.
- **Provenance gating:** Only `observed_tool_result` and `independent_validator` can satisfy requirements.
- **Scope filtering:** `session_id` and `root` containment enforced.
- **Freshness:** `max_evidence_age_seconds` (1–604800) and `expires_at`; future-dated (>60s) ignored.
- **Status precedence:** `CONTRADICTED > VERIFIED > PARTIAL > STALE > UNVERIFIED`.

### 4.4 CLI (`cli.py`)

- **Payload size:** 256 KiB hard cap before parse.
- **Input helpers:** `_read_payload` from file/stdin; `_resolve_root` with `realpath` containment; state dir from env or XDG.
- **Probe:** http/https only; URL validation (no `@`, no whitespace, ≤2048 chars); `httpx` with no redirects, 4 MiB stream limit, 30s timeout; records metadata/hash only.

### 4.5 MCP Server (`mcp/server.py`)

- **Transport:** stdio only; stdout reserved for protocol; stderr for diagnostics.
- **Tools:** `claim_evidence` (validates submission, calls engine), `get_claim`, `list_evidence` (summaries only, no raw output).
- **Validation:** Same schema as CLI; `ToolError` on invalid input; no arbitrary tool exposure.

### 4.6 Claude Code Adapter (`integrations/claude_code/adapter.py`)

- **Input:** Size-bounded (2 MiB); parses `PostToolUse`/`PostToolUseFailure` (Bash only); records `process`/`test_run` evidence; returns `additionalContext` with evidence ID.
- **Stop/SubagentStop:** Detects completion claims in `last_assistant_message`; evaluates against session evidence; advisory → `systemMessage`; strict → `decision:block` with per-session/agent/event cap (default 3); disabled → no-op.
- **Fail-open:** Any internal error → stderr, exit 0, no block.

## 5. Threat scenarios and outcomes

| Scenario | Outcome |
|---|---|
| Agent submits `{"status": "VERIFIED"}` in claim | Schema rejection (`additionalProperties: false`); CLI exit 2; MCP `ToolError` |
| Agent includes inline evidence with `provenance: "observed_tool_result"` | Engine ignores inline evidence (always `agent_reported`); listed in `ignored_evidence` |
| Agent references evidence from another session | Ignored as `scope_mismatch` when `scope.session_id` set; Stop hook auto-filters |
| Agent submits stale evidence (> freshness window) | Status `STALE` or `UNVERIFIED`; `stale_evidence` IDs reported |
| Malicious user edits `evidence.jsonl` line | Next load detects HMAC/hash-chain failure; stored evidence untrusted; appends refused; validators still run |
| Git repo with symlink escaping project root | `git_validator._repo_dir` resolves realpath and rejects escape; git command not invoked |
| Claim `file_hash_matches` with path `../../etc/passwd` | Schema rejects `..` in relative paths; absolute paths must resolve inside root |
| Claim `git_changes_pushed` with `remote="origin; rm -rf /"` | Schema pattern rejects `-`, `;`, spaces; validator rejects before git call |
| MCP client calls `claim_evidence` with forged status | Schema rejects; `ToolError` returned |
| HTTP probe given `https://internal:8080/secret` | Probe executes (CLI-only); records status/metadata; body not stored; user chose URL |
| Hook input > 2 MiB | Adapter reads capped, rejects, exits 0 no block |
| Hook process crashes / import error | stderr diagnostic, exit 0, no block |

## 6. Integrity verification checklist (pre-publication)

- [ ] No secrets, tokens, or credentials in source, tests, or docs
- [ ] `.gitignore` excludes `.venv`, caches, `dist`, `.verification-gate`, `.DS_Store`
- [ ] `git diff --check` clean
- [ ] `ruff check .` passes
- [ ] `mypy` passes (strict)
- [ ] Full test suite passes (`pytest`)
- [ ] Benchmark runner passes 32/32 expectations
- [ ] Package builds (`python -m build`) and installs in clean venvs
- [ ] Schema files in `schemas/` match generated output
- [ ] README reflects actual implementation
- [ ] CHANGELOG documents 0.1.0 release