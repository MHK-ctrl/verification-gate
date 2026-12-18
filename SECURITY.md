# Security Policy

## Supported versions

`verification-gate` is pre-1.0 software. Security fixes are provided for the latest
released 0.1.x source on the `main` branch. Older commits and forks are not supported.

## Reporting a vulnerability

Please report suspected security issues privately through GitHub's private
vulnerability reporting:

<https://github.com/MHK-ctrl/verification-gate/security/advisories/new>

Do **not** open a public issue that includes exploit details, credentials, or other
sensitive material.

A useful report includes:

- the affected component (core engine, evidence store, validators, CLI, MCP server,
  Claude Code hook adapter, or HTTP probe);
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

- bugs in this repository's code that let an untrusted completion claim be reported
  as `VERIFIED` without trusted evidence, or otherwise break the documented
  evidence contract;
- path traversal, symlink escape, command/SHELL injection, or unintended network
  access through the validators, CLI, HTTP probe, MCP server, or hook adapter;
- exposure of secrets in recorded evidence, logs, or error messages;
- bypasses of the evidence store's integrity checks, payload limits, or redirect
  and size limits.

Out of scope (documented design boundaries — see `docs/THREAT_MODEL.md` and
`docs/LIMITATIONS.md`):

- a malicious process or user with the same OS privileges and write access to the
  state directory or signing key;
- attacks that require the user to install a modified hook command, MCP server, or
  package;
- the behavior of Claude Code, the MCP SDK, git, Python, or the model provider;
- prompting or model-quality attacks that do not break the deterministic evidence
  contract;
- the fact that `Stop` hooks cannot retract text already streamed to the user.

## Security-relevant design notes

- `verification-gate` never accepts a caller-supplied status; statuses are computed
  from trusted evidence.
- The MCP server exposes no shell, filesystem-writing, or network tools.
- The HTTP probe is exposed only through the CLI, rejects URL credentials, does not
  follow redirects, and has a time limit and a 4 MiB response cap.
- Hook inputs and JSON payloads are size-bounded, and the hook adapter fails open
  (no block) when its own infrastructure fails, so an outage cannot trap a session.
- Command text stored as evidence is truncated and best-effort redacted, and raw
  standard output/error is never stored.
