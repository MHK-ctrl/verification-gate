# Limitations

This document lists what `verification-gate` does **not** do, so that its output is
not read as a stronger guarantee than it is. Many of these limits are deliberate:
the project prefers "not verified" over a confident wrong answer.

## Scope of the contract

- **Ten claim types only.** `command_succeeded`, `tests_passed`, `file_exists`,
  `file_hash_matches`, `git_commit_exists`, `git_changes_committed`,
  `git_changes_pushed`, `http_endpoint_ok`, `deployment_healthy`, and
  `release_published`. Work outside these types cannot be verified here; do not
  stretch an unrelated type to fit.
- **Exit status is not correctness.** A successful command exit proves the process
  completed with status 0. It does not prove the command did the right thing, used
  the intended arguments, or produced the intended semantic result.
- **Test counts depend on collectors.** A `tests_passed` claim requires complete,
  internally consistent counts parsed by a collector. Test output formats that the
  parser does not understand leave counts missing and produce `PARTIAL`, not
  `VERIFIED`. Parsers are heuristics over text output.
- **Parameters are taken at face value.** If an agent submits a claim about the
  wrong file, a weaker command, or a narrower test subset than the user asked
  about, the engine checks only the submitted claim. It does not infer the user's
  intent from the conversation.
- **Evidence must be referenced.** Normal submissions consider only referenced
  evidence plus fresh in-process validators. Evidence in the store that is not
  referenced is not discovered automatically (except in the Claude Code Stop hook
  path, which uses same-session evidence).
- **Freshness is time-based, not event-based.** A fresh time window cannot detect
  a change that happens outside the observed paths. File and git claims are
  re-observed when evaluated, which reduces — but cannot eliminate — stale-state
  errors; there is still a race between observation and the agent's statement (see
  below).
- **`validated_until` is informational.** It is the evaluation time plus the
  freshness window. It does not mean the claim remains true until then.

## Integration-specific limits

### Claude Code hooks

- **`PostToolUse` cannot block tool execution or completion.** In the documented
  hook API it runs after a tool succeeds and can only add context or feedback.
  This project therefore uses it as an observation point, not an enforcement
  point.
- **Enforcement happens at `Stop` / `SubagentStop`.** Those hooks can stop the
  assistant from ending a turn (up to Claude Code's 8-consecutive-continuation cap;
  our `strict` mode also caps its own blocks, default 3, per session/agent/event).
  Passing the cap allows the turn to end with a warning.
- **Already-displayed text cannot be retracted.** Hook APIs cannot rewrite or hide
  text already streamed to the user in the same turn. `MessageDisplay` is
  display-only. Blocking a stop continues the turn but does not erase what was
  already said.
- **Claim detection is a narrow language heuristic.** The detector looks for a
  limited set of explicit completion phrasings in `last_assistant_message` (after
  removing fenced code). It is tuned for precision, so:
  - unusual phrasings, other languages, or claims embedded in code fences may be
    missed (false negatives);
  - ambiguous phrases may occasionally be flagged in advisory mode (false
    positives), with no blocking effect in `advisory`;
  - claims about operations outside the ten claim types are not evaluated.
  - The detector is supplementary; it does not understand the full conversation.
- **Hook input parsing depends on documented event shapes.** The collector treats
  `PostToolUse` as a successful tool completion and parses `PostToolUseFailure`
  error text (`Exit code N`, `Command timed out ...`). If Claude Code's payload
  shape changes or a custom tool wrapper lies about status, the recorded
  observation may be wrong or incomplete. Unknown/malformed payloads are not
  recorded.
- **Fail-open on infrastructure errors.** If the hook process crashes, receives
  invalid input, or cannot import dependencies, it emits a stderr diagnostic and
  exits 0 without blocking. A broken installation therefore does not protect
  claims.
- **Hooks can be disabled or bypassed.** Hooks are enabled by project/user
  configuration. Running Claude Code with `--no-hooks` / disabled hooks, editing
  `.claude/settings.json`, or using another tool/framework means no collection
  and no stop check.
- **User interrupts bypass `Stop`.** A turn interrupted by the user does not run
  the Stop enforcement path.
- **No live Claude Code runtime test in this repository's development
  environment.** The `claude` CLI was not installed where the adapter was built.
  Adapter behavior is tested against fixtures constructed from the official hook
  reference (accessed 2026-12-18); it has not been exercised inside a live Claude
  Code session in that environment. See `docs/RESEARCH.md`.
- **No session-boundary provenance.** Evidence is trusted because the gate-owned
  hook process wrote it, not because it is cryptographically bound to a specific
  Claude Code process. Any same-user process that can write the store can append
  records.

### MCP server

- Requires the optional `mcp` extra (`pip install "verification-gate[mcp]"`).
- It exposes no way to probe HTTP, execute commands, or record evidence directly;
  evidence comes from hooks or CLI probes/integrators. Without a collector, tests
  show `UNVERIFIED`/`PARTIAL`, not `VERIFIED`.
- The server is only as available as its client's stdio process management;
  restarting it does not lose evidence because state is on disk.

### HTTP probe and deployment checks

- `probe http` performs a single unauthenticated `GET` with a timeout. It does not
  follow redirects (3xx is reported as non-2xx), does not validate TLS beyond
  Python's defaults, and truncates/does not store response bodies (4 MiB cap,
  only SHA-256 and byte count are recorded for complete responses).
- A passing probe does not prove all endpoints, methods, authenticated flows, or
  backend dependencies work. A health endpoint can be cached or lie.
- URLs with embedded credentials are rejected. Do not put secrets in URLs; the
  probe has no credential-injection facility in 0.1.0.
- The probe can reach localhost and private-network addresses by design. If a
  user or agent can choose arbitrary URLs, this is an SSRF-capable primitive
  (though it returns only status/length/hash, not the body). It is not exposed as
  an MCP tool for this reason.
- `deployment_healthy` requires a fresh, separate successful health check; a
  deployment command exit alone never verifies health.

### Git and publication checks

- `git_changes_pushed` compares local `refs/heads/<branch>` with the local
  remote-tracking ref `refs/remotes/<remote>/<branch>`. The validator never
  contacts the remote. This can miss remote-side changes made elsewhere and can be
  fooled by manually updating the tracking ref or recording a fake push
  observation.
- Git validators are read-only and do not fetch. The repository path must be
  inside the allowed project root (symlinks are resolved and contained).
- `release_published` has **no built-in registry probe** in 0.1.0. It can be
  verified only if a trusted collector records a `publication` observation.
  Without such an integration, agents cannot honestly claim `VERIFIED` for a
  release.
- `filesystem` hashing skips files larger than 512 MiB (reported as partial for
  hash claims).

## Platform and resource limits

- **POSIX only.** The evidence store uses `fcntl.flock`; Windows is not supported.
- Python 3.11–3.13 are the supported and CI-tested versions.
- Max payload lengths: 256 KiB for JSON documents in the CLI/MCP validation
  helpers and 2 MiB for Claude Code hook input; evidence arrays are capped at 50
  entries, `details` at 40 keys, referenced store scans at recent records, and
  process command strings at 2000 characters.
- Evidence/assessment logs grow without automatic pruning in 0.1.0. Large local
  logs make reads linear; prune per-project state manually if needed.
- Best-effort redaction covers common credential patterns in command text. It is
  not a guarantee: unusual encodings, multiline constructs, or secrets passed in
  arguments that do not match the patterns may remain. Prefer environment
  variables/file descriptors over literal secrets on command lines.

## Security model limits

- Integrity protection (HMAC-SHA256 with a local key, SHA-256 hash chain) detects
  casual or partial tampering and corruption. It is **not** remote attestation:
  the key lives in the same user-account filesystem, so a malicious same-user
  process can rewrite the log, key, engine code, or store API. No local-only
  scheme can prevent that.
- The gate does not sandbox the agent, tools, or inspected repository content.
- Time-of-check/time-of-use gaps remain: a file can change between hash
  observation and the agent's message; a remote branch can move after validation.
- The project was developed and tested with automated tests, adversarial tests,
  and a synthetic benchmark. It has not undergone a formal third-party security
  audit or a field study.
- The benchmark corpus consists of 32 author-designed reconstructed scenarios, not
  real incident transcripts, and is not evidence of real-world effectiveness.

See `THREAT_MODEL.md` for the threat-by-threat analysis and `EVIDENCE_CONTRACT.md`
for exact claim semantics.
