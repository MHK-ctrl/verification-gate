# Migration Notes: v0.2.x → v0.3.0

- **Plugin `userConfig` removed.** `mode`, `stateDir`, `strictBlockLimit`, and
  `evidenceFreshnessMinutes` are gone from `.claude-plugin/plugin.json`, and `.mcp.json`
  no longer references `${user_config.stateDir}`. `claude plugin validate .` reported an
  error for that unresolved reference once `userConfig` was removed; both were removed together.
- **Environment-based settings (hooks + MCP inherit them):**
  - `VERIFICATION_GATE_MODE=advisory|strict|disabled` (or CLI `--mode`)
  - `VERIFICATION_GATE_STRICT_BLOCK_LIMIT=1..10` (default 3)
  - `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS=1..604800` (default per claim type; a
    claim's own `max_evidence_age_seconds` still wins)
  - `VERIFICATION_GATE_STATE_DIR=/path` shared by hooks and MCP
  Put them in the launching environment or `.claude/settings.json` `env`.
- **Schema unchanged (1.0)**; engine/package version bumped to `0.3.0`.
- **TLS:** probes and registry checks now fall back to known system CA bundles only when
  Python's default trust store is empty (no verification relaxation).
- **Storage format unchanged.** Head checkpoints and portable locking are unchanged; key
  rotation/segmentation/retention remain unimplemented.
- **`[verification] mode` in `verification-gate.toml`** is still not read by hooks; see
  `docs/v0.3/POLICY_ENFORCEMENT_REPORT.md`.
- **Icon added** at `.claude-plugin/icon.png` (removes marketplace icon advisory).
- Plugin validation/loading was verified with Claude Code CLI 2.1.353; authenticated
  runtime behavior remains unvalidated.
