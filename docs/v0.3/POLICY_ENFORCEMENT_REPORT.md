# Policy and Configuration Enforcement Report (v0.3)

This report states exactly which configuration is consumed by which execution path.
"Declared" is not the same as "enforced".

## 1. Authoritative configuration sources

| Setting | Where defined | Consumed by | Precedence / behavior |
|---|---|---|---|
| Enforcement mode | `VERIFICATION_GATE_MODE` env, or CLI `--mode` | Claude Code hook adapter via `verification-gate hook claude-code`; CLI `health` | explicit `--mode` > env > `advisory` default. Invalid mode is rejected by the adapter with a stderr diagnostic and exit 0 (fail-open, visible). |
| Strict block cap | `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` env | Adapter `Stop`/`SubagentStop` and `TaskCompleted` via `_strict_block_limit()` | integer 1..10; invalid/out-of-range falls back to 3. Exposed in block reason ("block N of cap") and cap warning. |
| Default evidence freshness | `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` env | Engine `_default_max_age()` for hook evaluation and claim preparation | explicit claim `max_evidence_age_seconds` > env (valid int 1..604800) > per-claim-type default. Invalid env is ignored. |
| State directory | `VERIFICATION_GATE_STATE_DIR` env | EvidenceStore, TaskStore, MCP server, hooks | inherited from process environment; no manifest indirection. |
| Project requirements, task requirements | `verification-gate.toml` via `policy.py` | `verification-gate policy check`, `task evaluate --policy`, `TaskStore` fingerprint check | strict schema: unknown keys rejected; malformed TOML/invalid value → PolicyError → CLI exit 2; task evaluation with mismatched fingerprint returns `policy_mismatch`. |
| Task requirements | `TaskStore` records (CLI task commands / MCP `begin_task`, `register_requirements`) | `task evaluate`, `TaskCompleted` hook | requirements stored separately from evidence; task-scoped files under project state dir; no cross-task leakage (tested). |
| Plugin `mode`, `strictBlockLimit`, `evidenceFreshnessMinutes`, `stateDir` | removed from `.claude-plugin/plugin.json` in v0.3 | n/a | **Removed** because hooks could not consume them. A failed validation (`${user_config.stateDir}` unresolved in `.mcp.json`) confirmed wired-only-display was misleading. `claude plugin validate . --strict` passes after removal. |

## 2. Important unsupported setting

**`[verification] mode` in `verification-gate.toml` is not read by the hook adapter.**
It is parsed and reported by `verification-gate policy check`, and task evaluation records
the policy fingerprint, but it does not switch hook enforcement between advisory and strict.
Enforcement mode is controlled only by `VERIFICATION_GATE_MODE` / `--mode`.
This is documented as unsupported-to-enforce rather than implied working.

## 3. Failure behavior matrix

| Condition | Behavior | Silent downgrade? |
|---|---|---|
| `VERIFICATION_GATE_MODE` unset | `advisory` (documented default) | No; documented |
| `VERIFICATION_GATE_MODE=strict` | strict blocking at Stop/SubagentStop/TaskCompleted (cap) | — |
| `VERIFICATION_GATE_MODE=bogus` | adapter writes stderr "invalid mode ... failing open", exit 0; CLI `--mode` choices reject explicit values | Visible diagnostic, fail-open |
| `VERIFICATION_GATE_STRICT_BLOCK_LIMIT=bogus/999/0` | falls back to 3 | Documented fallback |
| `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS=bogus/0/-1` | ignored; per-type default used | Documented fallback |
| Malformed `verification-gate.toml` | `policy check` exit 2 with error; `task evaluate --policy` errors | Not silent |
| Unknown key in policy TOML | rejected by strict parser | Not silent |
| Policy fingerprint mismatch in task evaluation | `policy_mismatch` result; requirements not satisfied | Not silent |
| Hook internal error / malformed JSON | stderr diagnostic, exit 0, no block, no VERIFIED | Visible, fail-open (documented) |
| Hook disabled | no collection, no blocking | User choice; `health` reports DISABLED |

## 4. Tests covering these behaviors

- `tests/integration/test_v03_policy_env.py` — freshness env precedence/fallback, strict block limit env/cap/fallback, manifest has no unwired userConfig or `${user_config.*}`.
- `tests/unit/test_policy.py`, `tests/integration/test_policy_cli.py` — TOML parsing, unknown keys, boundary values, fingerprint, init/check.
- `tests/unit/test_tasks.py` / `tests/integration/test_task_gate.py` — task isolation, strict TaskCompleted block then completion after evidence.
- `tests/integration/test_claude_code_hooks.py`, `test_claude_code_lifecycle.py` — mode handling, fail-open diagnostics, hook outputs.
- `tests/integration/test_health.py` — ACTIVE/DISABLED/MISCONFIGURED reporting.

## 5. Clock and timestamp source

Evidence `observed_at` is produced by `models.utcnow()` (UTC, timezone-aware); freshness
comparisons use the same clock in Engine (`self.now()` default `utcnow`), so tests can inject a
fixed clock. Future-dated records (>60 s ahead) are ignored as `future_dated`. External
validator timestamps come from validators at evaluation time. No monotonic-clock guarantee is
claimed across reboots; wall-clock skew is a documented limitation.

## 6. Remaining gaps

1. No manifest-driven runtime config; environment/CLI is authoritative.
2. `[verification] mode` is not enforced by hooks (see §2).
3. Per-project policy `max_evidence_age_seconds` is stored on `RequirementSet` but not
   automatically applied as engine default; env or per-claim value must be used.
4. `health` reads `VERIFICATION_GATE_MODE` but not the strict cap/freshness env values;
   it reports mode/store/plugin/MCP only.


## v0.3 audit addendum (policy enforcement)

- **Materialized task fields:** `TaskStore` converts only `required_claims` and
  `required_test_commands` (plus `max_evidence_age_seconds`) into task requirements.
  `required_branch`, `remote`, `protected_paths`, `environments`, `health_urls`,
  `release_registries` are strictly validated metadata, not enforced task requirements in
  0.3. `verification-gate policy check` now reports `materialized_task_fields` and
  `not_materialized_in_0_3`, and `policy init`/`examples/policy` no longer include inactive
  fields by default.
- **Explicit requirements override policy requirements:** `task begin`/MCP `begin_task`
  with explicit `requirements` define the task's requirements even when a policy file is
  present; the policy fingerprint is still recorded (so later policy edits show
  `policy_mismatch`), but policy `required_claims` are not merged into an explicit task.
  When no explicit requirements are given, both CLI and MCP materialize policy
  `task_requirements` (or `requirements`) if present. Do not let untrusted callers supply
  weaker explicit requirements when policy enforcement is required.
- **Hook TaskCompleted** now loads the project `verification-gate.toml` (or shared default
  policy) and passes it to `evaluate_task`, so policy changes are detected there.
- **Python API:** `TaskStore.evaluate_task(..., policy=None)` skips fingerprint comparison;
  CLI and MCP always load the effective policy. Python callers must pass `policy` to enforce
  the recorded fingerprint.
