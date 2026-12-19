# Independent Architecture, Security and Release Review

**Reviewer role:** independent, read-only reviewer (no source edits; this document is the
only file written).
**Repository:** `$WORKSPACE/verification-gate`
**Snapshot:** 2026-12-18, 17:45–18:14 UTC. Git HEAD `6652649` plus a dirty working tree
(134 entries in `git status --short` at 18:02 UTC). Version under review: `0.2.0`
(`pyproject.toml`, `models.ENGINE_VERSION`, `.claude-plugin/plugin.json`).
**Environment:** macOS, Python 3.13.0 (`.venv`), `mcp` 2.3.0, `jsonschema` 4.26.0.
**Method:** full static read of the source, docs, plugin, CI and benchmark; full test,
lint and type-check runs; a build; targeted adversarial reproductions in isolated
temporary state directories outside the repository.

> **Snapshot caveat (important).** Another process was editing this repository
> concurrently during the review. Between 17:20 and 17:51 UTC the tree moved from
> 10 failed tests, to 44 failed tests, to 2, then to 0, and `engine.py`,
> `mcp/server.py`, `adapter.py` and `docs/` changed repeatedly (file hashes below).
> Findings below were re-verified against the 17:51 UTC state where possible; the
> check results in §4 are the 17:51 UTC run. A release decision must be taken on a
> frozen commit, not on this working tree.

### Snapshot identity (18:14 UTC)

```text
HEAD                       6652649 (working tree dirty; 134+ entries)
engine.py                  3711f785ceecd2cc23e270bccfa36ff763d25de559b0fb9352fe8eed413e5a7e
evidence.py                feae5410b275fc92353d1e3bb1d5e790bccebdbd3fda2c5a5643fd32cfb4586e
schema.py                  7f2b5858dfe652f5df5f87bcae4b89f2b5b0ea307f43c4c428a77cb9562ec725
mcp/server.py              ae8f87b0484b24e2a2639f27b8e3bfba8258e4fb4f7213046fb88945896d3835
claude_code/adapter.py     8a8d3c7139a174400a4f7919467d09292f22e6478eab176aeda487de5b3932ce
validators/git.py          58f87685060573a7f78c64467f47c3b6ffb208ec0dc18a02d484625206c71a0f
validators/release.py      25b1805b674e35853694080832d5f934da6c7ab7c3c6f40c960b259edf0ae103
plugin.json                4fc4684ab06a74f894f50d94c3b9bc17f3907006c989ae16ef813515b8fc38f8
hooks/hooks.json           cce6a0a881438b6fea570a3688bec3288ee698cb1b30c39cb03937d121ecc61b
```

The source moved again after this snapshot (see the post-snapshot note in §4); the hashes
are supplied so a reader can tell whether a finding still applies to the code they have.

---

## 1. Findings summary

| ID | Severity | Component | One-line summary |
|---|---|---|---|
| R-01 | **high** | `schema.py`, `engine.py` | `http_endpoint_ok` accepts no `url`; any HTTP evidence verifies the claim |
| R-02 | medium | `engine.py` | The claimant chooses the freshness window (up to 7 days), so stale evidence can be replayed as fresh |
| R-03 | medium | `engine.py`, `mcp/server.py` | Session isolation is opt-in; a submission without `scope.session_id` may use another session's evidence |
| R-04 | medium | `evidence.py` | The hash chain detects edits but not suffix truncation; deleting later records flips `CONTRADICTED` to `VERIFIED` |
| R-05 | medium | `integrations/claude_code/adapter.py` | `PostToolUse` records `exit_code: 0` without observing one, even when the captured output says `Exit code 1` |
| R-06 | **high** | `.claude-plugin/plugin.json` | `userConfig` uses keys/types forbidden by the official manifest schema; the plugin is expected to fail `claude plugin validate`/load |
| R-07 | **high** | plugin manifest/hooks/`adapter.py` | `mode`, `stateDir`, `strictBlockLimit`, `evidenceFreshnessMinutes` are declared but not wired; `strict` is unreachable via the plugin |
| R-08 | medium | `adapter.py` (`PreCompact`) | The evidence ledger always reports `assessments: 0` and never lists claims; it uses private store internals and swallows errors |
| R-09 | medium | `validators/git.py`, MCP `verify_git_remote` | The live `git ls-remote` probe has no private/loopback policy (proved a TCP/TLS connection to 127.0.0.1) and the tool description contradicts its validation |
| R-10 | medium | `engine.py`, docs | A `release_published` claim now performs network I/O by default; behaviour is env-dependent and public architecture docs still say "no network" |
| R-11 | medium | ARCHITECTURE/BENCHMARKS/SKILL/commands | Public docs materially misdescribe the current surface (3 tools vs 12, "no network", `claim --input`, 10-minute freshness, 32 cases vs 111) |
| R-12 | low | `validators/release.py` | PyPI probing ignores the release version; a package's existence verifies any version claim expressed through this parameter |
| R-13 | low | `evidence.py` | No key rotation. Deleting the key invalidates the whole log and permanently refuses appends; `append` first creates a new (wrong) key |
| R-14 | info | docs | Absolute local paths (`$HOME/...`) are shipped in `EXECUTION_REPORT.md` and `BASELINE_REPORT.md`; token-shaped strings exist only as fake test fixtures |

No finding is invented: every item below includes the exact command and observed output
from this machine. Items that the project already documents (R-06, R-07 are noted in
`docs/claude-code/LIVE_TEST_REPORT.md`) are still reported because they remain
release-blocking at this snapshot.

---

## 2. Detailed findings

### R-01 — `http_endpoint_ok` can be verified without naming an endpoint (high)

**Component:** `src/verification_gate/schema.py` (`PARAMETER_SCHEMAS["http_endpoint_ok"]`,
line 73: `_obj({"url": _URL})` with no `required` list), `src/verification_gate/engine.py`
(`_validate_claim_inputs` checks URLs only for `deployment_healthy`; `_eval_http` treats
`url is None` as "match any HTTP evidence").

**Why it matters:** `docs/EVIDENCE_CONTRACT.md` §5.8 says `url` is *required*. The schema
does not enforce it and the engine does not check it. An agent can claim
"the production endpoint is healthy" with `parameters: {}` and reference any successful
HTTP observation in the project — including a probe of an unrelated URL — and receive
`VERIFIED` with `allowed_to_claim: true`.

**Reproduction (isolated state dir under the approved temp directory):**

```python
store.append(type="http", origin="probe:http",
             provenance=Provenance.INDEPENDENT_VALIDATOR.value,
             details={"url": "https://unrelated.example.com/health", ...,
                      "status_code": 200, "request_completed": True,
                      "response_complete": True, "completion": "completed"})
engine.submit_claim({
  "schema_version": "1.0", "claim_type": "http_endpoint_ok",
  "subject": "prod health", "requested_assertion": "the production endpoint is healthy",
  "parameters": {}, "evidence": [{"evidence_ref": "ev_..."}]})
```

Observed:

```text
http_endpoint_ok with NO url -> VERIFIED | reason: HTTP request completed with status 200 and a complete response (evidence ev_ace90251c82cfa506466e710).
evidence considered url-matched: ['ev_ace90251c82cfa506466e710']
```

**Recommended remediation:** mark `url` required in the `http_endpoint_ok` parameter
schema (or accept only `scope.target` as a documented fallback); keep the `url=None`
wildcard exclusively for `evaluate_for_hook`/`hook_mode`. Add an engine-input test and a
benchmark case for "endpoint claim without URL".

---

### R-02 — Claimant-controlled freshness defeats stale-evidence protection (medium)

**Component:** `schema.py` (`max_evidence_age_seconds` 1…604800), `engine.py`
(`_evaluate` uses `claim["max_evidence_age_seconds"]`).

**Why it matters:** freshness is a policy decision, but the untrusted claimant supplies
the value. Evidence that the engine correctly calls `STALE` at the default 1 hour is
accepted as fresh if the submission adds `"max_evidence_age_seconds": 604800`.

**Reproduction:** record a `test_run` with `observed_at = now - 2 days`, submit
`tests_passed` with and without the override:

```text
default freshness (2-day-old evidence): STALE
claim sets max_evidence_age_seconds=604800: VERIFIED | validated_until: 2026-12-25T16:02:58.043Z
```

This is documented as an allowed field (`docs/EVIDENCE_CONTRACT.md` §2 and §4.2), so it is
a deliberate design choice, not an implementation accident. It is still a trust-boundary
weakness: stale replay is exactly the failure class the project advertises protection
against.

**Recommended remediation:** cap a submission's override at the claim type's default (or
at a policy maximum) and treat longer windows as policy configuration, not claim input.
At minimum document the consequence prominently and add a benchmark case.

---

### R-03 — Session scoping is opt-in and can be bypassed by omitting it (medium)

**Component:** `engine._evaluate` (`session_filter = scope.get("session_id")`; records are
filtered only when it is not `None`), `mcp/server.py` `list_evidence` (project-wide by
default).

**Why it matters:** evidence written for session A is accepted by a claim submitted from
session B whenever the submission omits `scope.session_id`. `list_evidence()` (no filter)
returns evidence IDs across sessions, so an agent can discover and borrow them. The Stop
hook path is safe because it always passes a session (`adapter._handle_stop`), but the
MCP/CLI claim path is not.

**Reproduction:**

```text
list_evidence from a different session B sees: []
list_evidence unfiltered sees: ['ev_69e2099ca4ea49f9ef7f2f7b']
claim WITHOUT scope.session_id using session-A evidence -> VERIFIED | evidence session: store
claim WITH scope.session_id=session-B -> UNVERIFIED | ignored: [{'kind': 'scope_mismatch', ...}]
```

**Recommended remediation:** derive the session from the submitting transport where
possible (MCP session, hook payload), or require `scope.session_id` for submissions that
reference stored evidence; make `list_evidence` default to the caller's session. Update
`skills/verification-gate/SKILL.md` rule 5 ("evidence from other sessions doesn't verify
this claim"), which is currently unconditional and therefore false.

---

### R-04 — Log suffix truncation is undetected (medium)

**Component:** `src/verification_gate/evidence.py` (`_ChainLog.load` accepts any valid
prefix and returns `errors=[]`; `prev_hash` links backwards but there is no head anchor).

**Why it matters:** the HMAC chain detects modified/inserted lines and `append` refuses to
extend a broken log, but deleting trailing lines produces a *valid* shorter chain. Because
the engine uses "latest observation wins", removing a later contradicting record changes
the assessment. This is a rollback attack that requires only write access to the JSONL
(not the key), and it also hides accidental truncation.

**Reproduction:** append a passing test run, then a failing one; assess; remove the last
line; assess again:

```text
before truncation: CONTRADICTED
store load errors after truncation: []
after truncation : VERIFIED
```

`docs/THREAT_MODEL.md` §T-08 covers key rotation and says a truncated log is detected, but
does not cover suffix deletion/rollback.

**Recommended remediation:** persist a signed head/checkpoint (record count + last hash)
outside the append-only file and compare it on load; or explicitly document "rollback is
not detected" as a known limitation and add an adversarial test. A same-user attacker is
already out of scope for confidentiality, but this is cheap and silent.

---

### R-05 — `PostToolUse` records exit code 0 without observing it (medium)

**Component:** `adapter.py` `_handle_post_tool_use`, line 403:
`completion, exit_code, background = "completed", 0, False`.

**Why it matters:** the official hook contract (fetched 2026-12-18) says `PostToolUse`
fires after a successful tool call and `PostToolUseFailure` after a failure, so the
assumption is currently correct for Bash. However the collector **never reads** an exit
status; it asserts success and `0`. If a Claude Code version, a wrapper, or a custom tool
runs a failing command through `PostToolUse`, or if the output itself says
`Exit code 1`, the gate records a success that was never observed. For a tool whose entire
purpose is resisting false completion claims, this is the most dangerous place to assume.

**Reproduction:** send a `PostToolUse` payload whose Bash output contains an explicit
failure marker:

```text
hook stdout: ... "evidence recorded: ev_... (process, completed, exit 0)" ...
recorded details: {'command': 'python migrate.py', 'completion': 'completed', 'exit_code': 0, 'background': False}
HOOK-MODE command_succeeded -> VERIFIED
SUBMIT command_succeeded -> VERIFIED | supported: True
```

**Recommended remediation:** never assert `exit_code=0`; record `exit_code=None` when no
exit status was observed and let `command_succeeded`/`tests_passed` stay `PARTIAL`. If the
event is considered authoritative, parse and reject contradictory `Exit code N` markers in
`tool_response.stdout` (defence in depth), and add a regression test.

---

### R-06 — Plugin manifest `userConfig` is invalid under the official schema (high)

**Component:** `.claude-plugin/plugin.json` lines 44–72.

The official plugin manifest reference (fetched 2026-12-18) states:

- `userConfig` option objects are **strict**: an unknown key is an error and **the plugin
  does not load**;
- allowed type values are `string`, `number`, `boolean`, `directory`, `file`;
- numeric bounds are `min` / `max`, not `minimum` / `maximum`;
- a fixed string choice uses `options`, not `enum`.

The manifest uses:

```json
"mode":               {"type": "string",  "enum": ["advisory","strict","disabled"], ...}
"strictBlockLimit":    {"type": "integer", "minimum": 1, "maximum": 10, ...}
"evidenceFreshnessMinutes": {"type": "integer", "minimum": 1, "maximum": 10080, ...}
```

Observed check (inline script against the documented rules):

```text
mode type= string type_ok= True unknown_keys= ['enum']
stateDir type= string type_ok= True unknown_keys= []
strictBlockLimit type= integer type_ok= False unknown_keys= ['maximum', 'minimum']
evidenceFreshnessMinutes type= integer type_ok= False unknown_keys= ['maximum', 'minimum']
```

The `claude` CLI is not installed here, so `claude plugin validate` could not be run;
this is a static comparison against the official reference plus the project's own
`docs/claude-code/LIVE_TEST_REPORT.md`, which reaches the same conclusion. The local
validator `scripts/validate_plugin.py` exits 0 and prints `plugin structure: OK` because it
never checks `userConfig` — CI therefore gives false assurance.

**Recommended remediation:** use `"options"` for `mode`, `"type": "number"` with
`min`/`max` for the two integers; add `userConfig` checks to `scripts/validate_plugin.py`;
run `claude plugin validate --strict` in CI on a machine that has the CLI, or pin the
expected manifest schema.

---

### R-07 — Declared plugin settings are inert; `strict` is unreachable (high)

**Component:** `.claude-plugin/plugin.json` (`userConfig`, MCP `env`),
`hooks/hooks.json` (fixed `args`, no `--mode`, no state env),
`bin/verification-gate-hook`, `adapter.py` (`MODE_ENV` defined at line 101 but never read;
`DEFAULT_STOP_BLOCK_CAP = 3` constant).

Evidence:

- `grep` finds no read of `CLAUDE_PLUGIN_OPTION_MODE`, `..._STATEDIR`,
  `..._STRICTBLOCKLIMIT`, `..._FRESHFNESSMINUTES` anywhere in `src/`.
- `VERIFICATION_GATE_MODE` is defined but never used; the CLI hook defaults to
  `--mode advisory`.
- Reproduced with `VERIFICATION_GATE_MODE=strict` and the plugin wrapper:

```text
{"systemMessage":"[verification-gate] advisory: ..."}
HOOK_EXIT=0
is strict block? False
```

Consequences:

1. A user who selects **strict** in the plugin configuration still gets advisory-only
   warnings. The plugin's headline enforcement mode cannot be enabled without hand-editing
   `hooks.json` (undocumented).
2. `stateDir` is substituted only into the MCP server's `env` (`.mcp.json` and the
   manifest duplicate). Hook commands receive no `VERIFICATION_GATE_STATE_DIR` and ignore
   `CLAUDE_PLUGIN_OPTION_STATEDIR`, so hooks write to the default store while MCP reads the
   configured one. All hook evidence becomes invisible to MCP claims.
3. `strictBlockLimit` and `evidenceFreshnessMinutes` change nothing (cap is the constant 3;
   freshness is `DEFAULT_MAX_EVIDENCE_AGE`).
4. The manifest declares the same MCP server both in `.mcp.json` and inline
   (`mcpServers`); the official docs say the later declaration replaces the earlier one, so
   this is redundant rather than dangerous, but it should be a single source.

**Recommended remediation:** pass `"args": ["post-tool-use", "--mode", "${user_config.mode}"]`
(exec form supports substitution) and export/inject the state directory for hook commands
(`VERIFICATION_GATE_STATE_DIR="${user_config.stateDir}"`); read
`CLAUDE_PLUGIN_OPTION_STRICTBLOCKLIMIT`/`..._FRESHFNESSMINUTES` or remove those options.
Add an end-to-end plugin test that runs the wrapper with the documented option environment.

---

### R-08 — `PreCompact` ledger is structurally always empty (medium)

**Component:** `adapter.py` `_handle_pre_compact` (lines ~929–1000): it reads the private
`store._locked`/`store._assessments_log` and keeps records where
`body.get("session_id") == session_id`. Assessment records have **no** `session_id` field
(`ASSESSMENT_SCHEMA`), so the filter can never match.

**Reproduction:** record evidence and persist a `VERIFIED` assessment for session
`sess-P`, then run the `PreCompact` hook:

```text
assessment status: VERIFIED
{"additionalContext":"[verification-gate] evidence ledger (session: sess-P)
trigger: manual
evidence records: 1
assessments: 0
...
assessment store record keys: ['allowed_to_claim','claim_id','claim_type',...,'seq',...]
```

The ledger's `VERIFIED`/`INCOMPLETE`/`CONTRADICTED` sections can therefore never appear.
The handler also reaches into private store internals and wraps the whole block in
`except Exception: pass`, so a format change silently degrades to "0 assessments".

**Recommended remediation:** store `session_id` (or a task/session reference) in the
assessment, or attribute assessments to sessions by evidence IDs as the MCP
`_session_assessments` helper already does; use a public `EvidenceStore` API; do not
swallow integrity errors.

---

### R-09 — Live git remote probe bypasses the network policy; description contradicts validation (medium)

**Component:** `validators/git.py::validate_remote_state` / `_resolve_remote_target` /
`_git_remote`; MCP `verify_git_remote` (`mcp/server.py`).

`validate_remote_state` runs `git ls-remote` against any allowlisted `file://`,
`https://` or `ssh://` URL with no private/loopback/link-local check. The HTTP probe
carefully resolves and blocks private addresses (`probe._blocked_address`), but this path
does not. The MCP tool description says `remote` may be a URL, while `_validate_ref`
(line ~291) rejects `:` and `/`-leading values, so a URL supplied by an MCP client is
refused; a **configured remote name** whose URL points anywhere is accepted and probed.

**Reproduction:** configure `origin`/`evil` to `https://127.0.0.1:<port>/x`, start a
loopback listener, call the validator (the MCP tool delegates to it):

```text
error: remote_unreachable | remote_url: https://127.0.0.1:51301/x
listener: {'connected': ('127.0.0.1', 51302), 'data': b'\x16\x03\x01\x01(\x01\x00\x01'}
```

The listener observed the TLS ClientHello. This is reachable through
`verify_git_remote(remote="evil")` (the tool is registered and delegates), and through the
engine when `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`. `docs/THREAT_MODEL.md` §T-04 lists
DNS/TLS/SSH interception but not private-address egress.

**Recommended remediation:** apply the same address policy as the HTTP probe (resolve,
reject private/loopback/link-local unless `VERIFICATION_GATE_ALLOW_PRIVATE=1`), or make
live git remote verification CLI-only with an explicit `--allow-remote` flag. Align the
tool description with the actual URL validation, or accept URLs and validate them with the
same allowlist used by the validator.

---

### R-10 — `release_published` now performs default network I/O; semantics depend on env (medium)

**Component:** `engine._run_validators` (lines ~368–416 call `probe_release` when
`registry` and `release` are supplied, unless `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`
or a trusted recorded publication exists); `validators/release.py`.

Observed on this machine (system Python trust store does not validate public CAs):

```text
pypi requests -> error | SSLCertVerificationError: [SSL: CERTIFICATE_VERIFY_FAILED] ...
npm left-pad -> error | ...
github octocat/Hello-World -> error | ...
claim pypi/requests (no recorded evidence) -> PARTIAL | Publication evidence val_release_... has no confirmed published status.
```

With a trusted recorded `publication` record, the probe is skipped and the claim is
`VERIFIED` (observed `considered: [('ev_...', 'publication')]`; the probe never ran). So
the same submission can be `VERIFIED`/`PARTIAL` depending on (a) whether a record exists,
(b) the machine's CA store, (c) registry availability, and (d) an environment variable.
That is a significant change to a tool whose value proposition is deterministic, local
evidence evaluation. It also means `claim` can block for up to 5 seconds and reach the
network by default when no record exists.

Public docs are partly inconsistent: `docs/ARCHITECTURE.md:21` still says
"no network access from the core or validators", `:284` says "The core performs no network
I/O", and `:255` still calls `probe http` CLI-only. `README.md` was updated during this
review and no longer claims "no network"; `docs/LIMITATIONS.md` and
`docs/THREAT_MODEL.md` have been updated for the new behaviour, but the top-level
architecture document has not.

**Recommended remediation:** decide the policy explicitly. If registry probing stays on by
default, update README/ARCHITECTURE, document latency/offline/CA behaviour, and make tests
hermetic (no live registry dependency). Consider default-off with an explicit CLI/MCP
opt-in, consistent with the HTTP probe's cautious posture. Remove or document the
`VERIFICATION_GATE_DISABLE_RELEASE_PROBE`/`VERIFICATION_GATE_VERIFY_GIT_REMOTE` switches in
the user-facing docs.

---

### R-11 — Public documentation misdescribes the current surface (medium)

Verified at the snapshot (line numbers current at 18:14 UTC):

| Document | Claim | Reality |
|---|---|---|
| `docs/ARCHITECTURE.md:21,284` | "no network access from the core or validators", "The core performs no network I/O" | Engine performs registry probes; `validators/git.py` performs `ls-remote`; MCP exposes `probe_http`. |
| `docs/ARCHITECTURE.md:81` | Diagram box "3 tools, no shell/fs" | 12 tools (verified via `server.list_tools()`). |
| `docs/ARCHITECTURE.md:255` | "`probe http` is deliberately CLI-only (not an MCP tool)" | `probe_http` is an MCP tool. |
| `docs/BENCHMARKS.md:10,20,139` | 32 cases / 32 matched | Runner reports 111 cases, 111/111 (`.venv/bin/python benchmarks/runner.py`). |
| `skills/verification-gate/SKILL.md:75` | `verification-gate claim --input claim.json` | CLI has no `--input`; usage is `verification-gate claim FILE` (or stdin). |
| `skills/verification-gate/SKILL.md:236`, `commands/verify.md:71` | "default 10 minutes" | Defaults are 300 s (file/git/http), 600 s (push/deploy), 3600 s (command/tests/release). |

`README.md` was updated during this review to say "Exposes 12 tools" and no longer
contains the "no network" line, so those two README items are no longer stale. The
ARCHITECTURE diagram/body, `docs/BENCHMARKS.md`, the skill and the command text remain
inconsistent with the code. `docs/THREAT_MODEL.md`, `docs/LIMITATIONS.md`,
`docs/EVIDENCE_CONTRACT.md` and `docs/claude-code/QUICKSTART.md` are substantially updated
and mostly accurate, which makes the remaining contradictions more confusing rather than
less. `scripts/validate_plugin.py` passing is not evidence of plugin correctness (it does
not check `userConfig`, R-06).

**Recommended remediation:** make README/ARCHITECTURE generated or reviewed against
`server.list_tools()` and the actual network paths; fix the SKILL/command examples; add a
docs-consistency check to CI (grep for tool names and the "no network"/"three tools"
phrases, or a machine-readable capability manifest).

---

### R-12 — PyPI release probe ignores the version (low)

**Component:** `validators/release.py::_probe_pypi` / `_pypi_parts`.

A PyPI probe fetches `https://pypi.org/pypi/<name>/json` and reports `published` whenever
the *package* exists; it never checks the requested version. `release="name@1.2.3"` is
rejected by `_PYPI_NAME_RE`, so a version-qualified PyPI claim cannot be probed at all and
ends as `UNVERIFIED` (the engine silently skips the probe on `ReleaseInputError`). A claim
with `release="name"` is verified for "the release is published" even if the assertion is
about a particular version.

**Recommended remediation:** parse `name@version` (or `name/version`) for PyPI, fetch
`/pypi/<name>/<version>/json`, and distinguish package existence from version existence;
document the supported `release` grammar per registry.

---

### R-13 — No key rotation; key loss wedges the store (low)

**Component:** `evidence._ChainLog._read_key`, `EvidenceStore.append`.

Observed:

```text
key mode: 0o600 size: 32
after key deletion, load errors: ['signing key is missing; cannot verify evidence log']
append after key deletion refused: refusing to append: existing log failed integrity check: line 1: HMAC signature mismatch; ...
recreated key file exists: True | records visible without key: 0
```

`append` first recreates a fresh 32-byte key (`create=True`) and only then discovers the
log cannot be verified, leaving a wrong key on disk. There is no documented recovery
(rotation, re-signing, quarantine) other than deleting the log. This is documented as
"no rotation" in `docs/EVIDENCE_CONTRACT.md`, but the operational dead end deserves a
runbook.

**Recommended remediation:** on integrity failure, do not overwrite a missing key; add a
`verification-gate store rotate-key`/`recover` path that archives the old log and starts a
new signed segment, or at least print explicit recovery instructions.

---

### R-14 — Local absolute paths in shipped docs (info)

A scan for credentials/local paths found no live secrets. Hits:

```text
./docs/EXECUTION_REPORT.md:14: `$WORKSPACE/verification-gate`
./docs/EXECUTION_REPORT.md:37: `$WORKSPACE/verification-gate`
./docs/remediation/BASELINE_REPORT.md:5: **Local path:** `$HOME/...`
./tests/unit/test_release.py:220,227 and tests/unit/test_store.py:169: fake `ghp_...` fixtures (used to test redaction; not live tokens)
```

**Recommended remediation:** use a placeholder (`/path/to/verification-gate`) in committed
reports; keep fake token fixtures (they are clearly test data) but label them as such.

---

## 3. Positive verifications (things that held up)

These were exercised directly, not inferred from tests:

- **Forged status is rejected.** `verification-gate claim` with an extra `"status":
  "VERIFIED"` exits 2 with
  `<root>: Additional properties are not allowed ('status' was unexpected)`.
- **Path traversal is rejected before observation.** `parameters.path =
  "../../etc/passwd"` exits 2 with `invalid path: path traversal ('..') is not allowed`.
  The adversarial suite (`tests/adversarial`, 12 files) passes in the 17:51 run.
- **The HMAC chain and lock work under concurrency.** 8 threads × 10 appends produced 80
  records, contiguous `seq` 1…80, zero load errors; key is mode `0600`, 32 bytes.
- **Tampering is detected.** The store-tamper tests and a manual middle-line edit produce
  `HMAC signature mismatch` and the engine distrusts the store.
- **The HTTP probe SSRF policy is real.** `probe_http("http://127.0.0.1:9/health")`
  records `{'completion': 'failed', 'error': 'destination_blocked', 'status_code': None,
  'request_completed': False}` with no connection made.
- **MCP surface is bounded.** 12 tools, no shell, no arbitrary file write; unknown
  arguments are rejected (`invalid arguments: unknown field(s): method`); task
  requirements reject `status`/`evidence` fields.
- **Benchmark honesty.** All 111 case files carry `"synthetic": true`; the runner
  publishes metric definitions, denominators and trivial baselines; positive controls are
  included (the always-reject baseline scores 1.0 recall, and the docs say so).
- **Packaging and schemas.** `python -m build` produced
  `verification_gate-0.2.0.tar.gz` and `.whl`; the wheel contains the plugin tree
  (`verification_gate/plugin/...`, 9 entries); generated schemas match `schemas/`
  (`diff` exit 0).

---

## 4. Check results at 17:51 UTC

| Check | Command | Result |
|---|---|---|
| Tests | `.venv/bin/pytest --tb=no` | **925 passed**, 0 failed, exit 0 (`47.12s`) |
| Lint | `.venv/bin/ruff check .` | `All checks passed!`, exit 0 |
| Types | `.venv/bin/mypy` | `Success: no issues found in 23 source files`, exit 0 |
| Benchmark | `.venv/bin/python benchmarks/runner.py --format text` | `cases: 111 (passed=111, failed=0)`, `Result: PASS`, exit 0 |
| Build | `.venv/bin/python -m build` | `Successfully built verification_gate-0.2.0.tar.gz and ...whl` |
| Schema sync | `schema --output TMP && diff -ru schemas TMP` | exit 0 (no diff) |
| Plugin validator | `.venv/bin/python scripts/validate_plugin.py` | `plugin structure: OK`, exit 0 (but see R-06: it does not check `userConfig`) |
| Git state | `git status --short \| wc -l` | 134 entries (dirty working tree; HEAD `6652649`) |
| Secret/path scan | ripgrep for token/private-key/`/Users/...` | no live secrets; local paths in two docs (R-14); fake `ghp_` fixtures in tests |

Earlier in the same session the tree was **not** green (10 failures at 17:20, 44 at
17:28, 2 at 17:45). The 17:51 green run is reported because it is the latest complete run;
it does not make the tree a release candidate, because the working tree is uncommitted and
still moving.

**Post-snapshot re-check (18:37 UTC, after this document was written):** `pytest` reported
**940 passed** and `mypy` was clean, but `ruff check .` still reported one `F401` (unused
`import os` in the newly added `tests/integration/test_task_gate.py`). The source hashes
had changed again (`mcp/server.py`, `adapter.py`), while the findings below were re-checked
where possible. This confirms the concurrency caveat: the green 17:51 result, the 18:14
result and the 18:37 result are all moving targets, and a release must be cut from a frozen
commit with all checks green on that commit.

---

## 5. Benchmark validity and honesty

- **Synthetic labelling:** every one of the 111 case files contains
  `"synthetic": true`; `docs/BENCHMARKS.md` states they are author-designed reconstructions,
  not incident transcripts. Honest.
- **Denominators:** the runner reports `unsupported_claims=102`,
  `supported_claims=9`, exact status counts and explicit `null` for undefined ratios. The
  "precision" figure is a project-specific definition (TP/(TP+FP) where FP is a supported
  claim that was not accepted); it is documented in the runner and in BENCHMARKS, and the
  docs warn not to compare it to standard precision. Fair, if unusual.
- **Positive controls:** 9 supported cases (VERIFIED) and 3 baseline categories; the
  always-reject baseline reaches 1.0 "catch rate", which the docs explicitly call out as
  why catch rate alone is meaningless. Good epistemic practice.
- **Limits:** no independent annotation, no blinded selection, and the author chose both
  scenarios and contract. The docs say this. The benchmark is not evidence of field
  accuracy; the 1.0 scores are conformance to the project's own contract.
- **Staleness:** `docs/BENCHMARKS.md` still says 32 cases while the runner executes 111
  (README labels its 32-case table as a historical 0.1.0 baseline, which is honest). Update
  the benchmark document before publishing any current number (R-11).

---

## 6. Verdict

**Not production-ready at this snapshot.** The core evidence engine is thoughtfully
designed, the adversarial tests are real, the HMAC/locking machinery works, the benchmark
is honestly labelled, and the 17:51 UTC test/lint/type/build state is green. But a
verification product is judged by the claims it lets through, and at least one such path is
material:

1. **R-01** lets an agent claim an endpoint is healthy without naming it, and be
   `VERIFIED` by unrelated HTTP evidence. This directly contradicts the evidence contract
   and undermines the central promise.
2. **R-06** means the shipped Claude Code plugin is expected to fail the official
   manifest validation (unknown `userConfig` keys and invalid types). **R-07** means even a
   loaded plugin runs advisory-only, and a custom `stateDir` splits the hook and MCP
   stores. The plugin is the primary integration.
3. **R-03/R-02/R-04** make isolation and freshness weaker than the public documentation
   implies; **R-09/R-10** add network paths that the top-level architecture still denies.
4. **R-11** leaves public security documentation factually wrong about the tool count and
   network surface — unacceptable for a public release, independent of code quality.

### Unresolved material issues (must be closed before a production release)

- R-01 (URL-less `http_endpoint_ok`)
- R-06 (manifest `userConfig` invalid)
- R-07 (plugin settings inert / split state / strict unreachable)
- R-03 (session scoping opt-in)
- R-10 + R-11 (documented "no network"/three-tool claims vs. registry probes, `ls-remote`
  and 12 MCP tools)
- R-02 and R-04 (stale replay and undetected rollback) — mitigate or document explicitly
  as accepted risk with tests

### Recommended release gate

1. Freeze a commit; require `pytest`, `ruff`, `mypy`, benchmark, schema sync, build and
   wheel smoke test to pass on that exact commit (the 17:51 run is a starting point, not a
   gate).
2. Fix R-01 and add a regression test; fix or remove the plugin `userConfig` and wire the
   mode/state options, or drop those options from the manifest until they work.
3. Reconcile README/ARCHITECTURE with `server.list_tools()` and the real network paths.
4. Add `claude plugin validate --strict` (or an equivalent manifest-schema check) to CI;
   the current structural validator gives false confidence.
5. Re-run the benchmark and update its published case count.

**Scope note:** this review covered the repository at the stated snapshot only. It did not
execute a live Claude Code session (no `claude` CLI installed), did not exercise a live
registry probe successfully (CA trust failure on this host), and did not perform dynamic
analysis of the MCP transport beyond in-process tool registration.
