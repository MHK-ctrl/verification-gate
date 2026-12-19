# v0.3 Release Readiness Report

**Decision: RELEASE READY WITH EXPLICITLY ACCEPTED RISKS**

Date: 2026-12-19 (UTC). Audit branch: `v0.3/final-release-readiness-audit`, based on
`v0.3/standalone-release-readiness` @ `35c961feeb6f90225f112741347e989922a92037`.
Published `main` untouched at `9203ff44ac434934a5ea5ad5a67d2bef9e71d765`. Nothing pushed,
merged, tagged, released, or published.

The standalone core is technically release-ready for independent review and owner
release authorization, **provided the owner explicitly accepts the risks in
`SECURITY_RISK_DISPOSITION.md`** (principally SEC-01 same-user trust boundary and
policy/evidence-scope limitations). No BLOCKER remains; one HIGH boundary (SEC-01) is
irreducible for a local same-user verification tool and is expressly not claimed solved.

## 1. What was independently verified (six audit subagents + lead)

| Audit area | Result |
|---|---|
| Security & threat model (subagent) | No blocker beyond accepted same-user boundary; 1 HIGH (SEC-01, prior accepted), 6+ MEDIUM findings assessed; fixes applied where safe (see §3). |
| Core engine + CLI (subagent) | Core works without Claude Code/mcp imports; all five statuses reproduced via CLI (`VERIFIED`, `PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`); task workflow, policy mismatch, tamper detection, local HTTP/git validated. Found F-01..F-05; F-01/F-02/F-04 fixed, F-03/F-05 documented. |
| MCP protocol (subagent) | Real stdio + official MCP SDK: 14 tools, workflow, validation, clean shutdown. Found MCP-01..05; MCP-01/MCP-03/MCP-04/MCP-05 fixed; MCP-02 documented/recommended Python callers pass policy. |
| Packaging (subagent) | Wheel/sdist build offline reproducibly from clean git archive; core-only and `[mcp]` fresh venv installs pass full CLI/MCP workflows; plugin bundled; no secrets/caches/personal paths; PKG-02/03 docs/wrapper fixed; pre-existing repo `dist/` must not be used (rebuilt). |
| Documentation consistency (subagent) | Found D-01..D-18 stale/contradictory statements; material ones fixed across README, SECURITY, LIMITATIONS, ARCHITECTURE, INTEGRATIONS, THREAT_MODEL, standalone docs, CHANGELOG. |
| Test reproducibility (subagent) | Full pytest 973 passed / 3 skipped (opt-in live endpoints, not standalone blockers); standalone 14/14; ruff/mypy/benchmark/plugin checks pass; no tests weakened vs `35c961f`. |
| Independent final reviewer | Separate agent; see `FINAL_INDEPENDENT_RELEASE_REVIEW.md` (or explicit status if not returned). |

## 2. Final code changes made during the audit (all tested)

- `cli.py`: `task status`/`report` now catch invalid task ids → exit 2 (F-01); explicit
  `--policy` `policy_source` resolves realpath (F-04); `hook --event` choices remove
  unsupported `session-end`; `policy check` reports `materialized_task_fields` /
  `not_materialized_in_0_3`; policy template excludes non-materialized fields.
- `tasks.py`: `complete_task` checks already-completed before evaluating (F-02); `begin_task`
  rejects conflicting duplicate requirement IDs (TASK-01).
- `adapter.py`: `TaskCompleted` loads project policy / shared default and passes it to
  `evaluate_task` (SEC-05-R fixed).
- `validators/git.py`: `_host_is_blocked` normalizes trailing dots and legacy numeric IPv4
  forms via `inet_aton` (NET-01 partial).
- `mcp/server.py`: `claim_evidence`/`get_claim`/`list_evidence` reject unknown outer
  arguments (MCP-03); `verify_git_remote` annotation title/`open_world_hint` corrected
  (MCP-04); `evaluate_task` rejects non-boolean raw `complete` (MCP-05); `begin_task`
  materializes policy requirements when `requirements` is omitted (MCP-01).
- `evidence.py`: missing `.head` for non-empty log is now an integrity error; POSIX key
  mode must be 0600 or access fails; `get`/`get_assessment` return None on integrity errors
  (EVID-01/SEC-03 hardening).
- `bin/verification-gate-hook`: fallback checks module import before exec and otherwise
  exits 0 fail-open with diagnostic (PKG-02).
- Docs: stale version/tool counts/test counts/claims corrected; see §5.

## 3. Audit findings disposition summary

Full matrix: `SECURITY_RISK_DISPOSITION.md`.

**Fixed during audit:** F-01, F-02, F-04, TASK-01, SEC-05-R hook policy, MCP-01, MCP-03,
MCP-04, MCP-05, EVID-01 (missing head/key mode/prefix reads), PKG-02, PKG-03 doc,
D-01..D-14/D-16/D-17 doc issues, `session-end` CLI choice.

**Mitigated/documented, owner acceptance required:**

- **SEC-01 HIGH (accepted boundary):** same-user shell/CLI can forge trusted-format evidence
  or read signing key; README/LIMITATIONS/QUICKSTART/SECURITY_REVIEW disclose explicitly;
  not a solved guarantee. Owner must accept.
- **POL-01 (policy fields not materialized):** only `required_claims`/`required_test_commands`
  (+ `max_evidence_age_seconds`) become task requirements; other schema-valid fields are
  validated metadata (not enforced). `policy check` reports this; template/example updated.
- **POL-02 (explicit requirements override policy-derived requirements):** documented;
  fingerprint still detects later policy edits; MCP omission behavior matched CLI.
- **CLAIM-01/SEC-02 wildcard claims:** omitted `command`/`registry`/`release` matches any
  relevant evidence; documented; use explicit identifiers in requirements.
- **SEC-01-B PostToolUse exit inference:** missing `Exit code N` marker inferred as 0 from
  successful event; documented; PostToolUseFailure parses error text.
- **NET-01 git remote:** file:// outside project root, unresolved DNS hostnames, and
  direct read-only MCP `verify_git_remote` remain; SECURITY.md containment claim qualified;
  literal private/legacy IP forms blocked; do not expose MCP to untrusted clients.
- **Complete-task check/lock race** (SEC-05 residual) remains documented narrow concurrency risk.
- **SEC-03/04/06/08/09** accepted/documented; **key rotation/retention/segmentation** not
  implemented.
- **Claude Code authenticated runtime** not validated; plugin structural validation/load
  verified with isolated CLI 2.1.353; optional and not a standalone blocker.

## 4. Security verdict

- No BLOCKER.
- Accepted HIGH: SEC-01 (same-user trust boundary) — irreducible without external isolation/
  authentication; must be presented as an accepted local-tool risk, never as protection
  against a compromised same-user agent.
- No finding was silently downgraded; prior SEC-05 “Mitigated” was corrected with hook fix
  and documented residual race.

## 5. Documentation consistency

Corrected: SECURITY.md (`0.2.x`→current/0.3 wording, 12→14 tools, containment carve-out,
same-user note); README (Limitations counts 16 mitigated/11 irreducible, TaskCompleted
enforcement, roadmap, standalone testing mention, schema --check caveat); LIMITATIONS
(v0.3 intro, L4/L24/L28/L29, new policy/wildcard/exit/git/benchmark notes); ARCHITECTURE
(14 tools, network/probe statements, task tools); INTEGRATIONS (env mode, TaskCompleted,
relative report path); INTEGRATION_CONTRACT (stable task surfaces, policy semantics);
SECURITY_REVIEW (medium count, bare path); CHANGELOG (branch/header/link); QUICKSTART
(CI wording/CLI absence wording); MCP_INDEPENDENT_VALIDATION (backtick/network wording);
THREAT_MODEL (v0.3 audit banner + key contradictions + checklist updated). Remaining:
THREAT_MODEL retains older v0.2 narrative outside updated sections and is labelled
historical; release notes should point to newer security reports.

## 6. Final test results (audit tree)

```text
pytest -o addopts="" -q                 973 passed, 3 skipped in 56.37s (test auditor 57.49s)
tests/standalone -o addopts="" -q       14 passed
ruff check .                            All checks passed!
mypy                                    Success: no issues found in 23 source files
benchmarks/runner.py --format text      111/111 PASS (synthetic)
scripts/validate_plugin.py              plugin structure: OK
claude plugin validate . --strict       exit 0, ✔ Validation passed (isolated CLI 2.1.353)
```
3 skipped = `tests/integration/test_live_endpoints.py` opt-in live checks
(`VERIFICATION_GATE_LIVE_HTTP=1`), not required for standalone release.

Packaging artifacts rebuilt from audit tree; see `PACKAGING_VERIFICATION.md` for hashes and
fresh-venv results (core-only without mcp, and MCP-enabled 14-tool workflow).

## 7. Owner authorization required before publication

1. Explicit acceptance of risks in `SECURITY_RISK_DISPOSITION.md` (especially SEC-01,
   POL-01/POL-02, CLAIM-01, NET-01, key rotation/retention, Claude Code runtime).
2. Authorize push and merge of the chosen branch into `main`.
3. Authorize tag `v0.3.0` and GitHub release (release notes from CHANGELOG).
4. Approve PyPI/npm publication if desired (not authorized, not required).
5. After publication: verify tag commit equals tested commit, CI green on merged main,
   install wheel/sdist from clean env, update docs links.

No publication, push, merge, tag, or release was performed by this audit.
