# Security Policy

## Supported versions

`verification-gate` is pre-1.0 software. Security fixes are provided for the latest
released `0.3.x` source on the `main` branch once v0.3 is published (v0.2.0 is the current
published source until then). Older commits and forks are not
supported.

## Reporting a vulnerability

Please report suspected security issues privately through GitHub's private
vulnerability reporting:

<https://github.com/MHK-ctrl/verification-gate/security/advisories/new>

Do **not** open a public issue that includes exploit details, credentials, or other
sensitive material.

A useful report includes:

- the affected component (core engine, evidence store, validators, release/git
  remote checks, HTTP probe, CLI, MCP server, Claude Code adapter, or plugin
  manifest/hooks);
- the version or commit;
- minimal reproduction steps or a proof of concept using synthetic data;
- the impact you believe is achievable and the trust boundary it crosses;
- any suggested remediation.

Please redact real secrets, access tokens, and private repository content from
reports. This is a volunteer open-source project, so response times are best effort
and no bounty is offered. Valid reports are handled on a coordinated-disclosure
basis; credit is given on request.

## Scope

In scope:

- bugs that let an untrusted completion claim be reported as `VERIFIED` without
  trusted evidence, or otherwise break the documented evidence contract;
- path traversal, symlink escape, command/shell injection, or unintended network
  access through the validators, CLI, HTTP probe, release probe, live git remote
  check, MCP server, or hook adapter;
- bypasses of the HTTP probe's network policy (private/loopback denial, DNS
  pinning, redirect restrictions), the release-probe host/URL restrictions, or the
  live-git remote URL allowlist and sanitized environment;
- exposure of secrets in recorded evidence, logs, task files, error messages, or
  plugin output;
- integrity bypasses of the evidence store, payload/response caps, or schema
  validation;
- plugin or MCP configuration paths that silently disable enforcement when the
  user reasonably believes it is active (v0.3 removed the previously unwired manifest
  `userConfig`; runtime mode/freshness/cap are environment variables, and TOML
  `[verification] mode` is documented as not read by hooks);
- privilege or containment bugs in the task store or policy loader (path escapes,
  symlink writes, accepting evidence/status fields as requirements).

Out of scope (documented design boundaries — see `docs/THREAT_MODEL.md` and
`docs/LIMITATIONS.md`):

- a malicious process or user with the same OS privileges and write access to the
  state directory, signing key, task files, policy file, plugin configuration, or
  Python installation;
- attacks that require the user to install a modified hook command, MCP server,
  plugin, or package;
- the behavior of Claude Code, the MCP SDK, git, Python, package registries, DNS,
  TLS peers, or the model provider;
- prompting or model-quality attacks that do not break the deterministic evidence
  contract;
- the fact that `Stop` hooks cannot retract text already streamed to the user;
- remote/registry state changing after a successful probe, or a registry/health
  endpoint deliberately returning misleading data;
- the absence of key/log rotation, retention, or a live Claude Code test in a
  particular checkout.

## Security-relevant design notes

- `verification-gate` never accepts a caller-supplied status; statuses are computed
  from trusted evidence.
- Validators confine filesystem/git **local** operations to the project root. The optional
  read-only `git ls-remote` probe (`validate_remote_state`, MCP `verify_git_remote`) accepts
  `file://` URLs outside the project root and does not pre-resolve DNS hostnames to block
  private answers; do not expose the MCP server to untrusted clients. See LIMITATIONS.
- Same-user boundary: a same-user process/agent with shell access can invoke the CLI or
  `EvidenceStore.append` to create trusted-format evidence and can read the signing key;
  local HMAC is tamper-evident, not tamper-proof. Do not run untrusted agents with access
  to the state directory, key, or CLI.
- The MCP server exposes 14 fixed tools: no shell, no arbitrary file write, and no
  unrestricted network tool (14 includes `add_task_evidence` and `evaluate_task`). File/repository access is contained to the project
  root. The only writable state outside the evidence store is the per-project task
  JSON file.
- The HTTP probe is exposed through the CLI and MCP. It rejects URL credentials and
  control characters, resolves the host once and pins the validated address,
  refuses private/loopback/link-local/reserved/unspecified targets unless
  `VERIFICATION_GATE_ALLOW_PRIVATE=1`, does not follow redirects by default, and
  never stores response bodies.
- The release probe contacts only fixed GitHub/PyPI/npm API hosts, quotes release
  values into the URL path, follows no redirects, caps the response and stores only
  metadata. `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1` disables it.
- The live git remote check is opt-in for claims
  (`VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`) and is used by the MCP
  `verify_git_remote` tool when available. It runs one read-only `git ls-remote`
  with a fixed argv, a remote name/URL allowlist, `GIT_CONFIG_GLOBAL=/dev/null`,
  `GIT_CONFIG_NOSYSTEM=1`, `GIT_TERMINAL_PROMPT=0`, an empty credential helper,
  `GIT_SSH_COMMAND="ssh -oBatchMode=yes"`, no `HOME`, and a bounded timeout.
- Hook inputs and JSON payloads are size-bounded, and the hook adapter fails open
  (no block) when its own infrastructure fails, so an outage cannot trap a session.
  `verification-gate health` reports `ACTIVE`/`DEGRADED`/`DISABLED`/
  `MISCONFIGURED`, but it is a manual check.
- Command text stored as evidence is truncated and best-effort redacted, and raw
  standard output/error is never stored. Probe/release/remote observations store
  metadata and hashes, not bodies.
- Task records and `verification-gate.toml` are workspace state, not evidence.
  They are strictly parsed/validated where applicable but are **not**
  cryptographically signed; treat them as same-user-writable.
