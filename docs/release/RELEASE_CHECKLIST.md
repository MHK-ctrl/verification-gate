# v0.3 Release Checklist

Status legend: **DONE** (verified), **OWNER** (requires explicit owner authorization/action),
**BLOCKED** (cannot be done in this environment), **N/A**.

This checklist separates pre-release validation (done in the audit) from publication
(not authorized; not performed).

## 1. Version and metadata consistency — DONE

- [x] `pyproject.toml` version `0.3.0`; `models.ENGINE_VERSION` `0.3.0`; plugin manifest `0.3.0`.
- [x] `schemas/claim-assessment.schema.json` engine const `0.3.0`; schema contract `1.0`.
- [x] `verification-gate schema --check schemas` → ok.
- [x] CHANGELOG has `0.3.0` section and `0.2.0`/`0.1.0` history.
- [ ] CHANGELOG `[0.3.0]` link targets/release date — OWNER (final release commit/tag not yet created).

## 2. Tests and static checks — DONE (audit branch)

- [x] Full pytest: 973 passed, 3 skipped (opt-in live endpoint tests; not standalone blockers).
- [x] Standalone suite: 14/14 passed offline, no Claude Code.
- [x] Ruff: clean.
- [x] Mypy: clean (23 source files).
- [x] Synthetic benchmark: 111/111 PASS.
- [x] MCP real-stdio workflow: 14 tools; begin → add_task_evidence → evaluate_task → report.
- [x] Test regression check: no tests weakened vs baseline `35c961f`.
- [x] Plugin structure validation: `scripts/validate_plugin.py` OK.
- [x] Strict plugin validation: `claude plugin validate . --strict` pass with isolated CLI 2.1.353.
- [ ] CI on audit branch — BLOCKED/OWNER (would require push; not authorized). v0.2 CI matrix passed on `main`.

## 3. Security disposition — OWNER ACCEPTANCE REQUIRED

- [x] Security audit performed; findings classified in `SECURITY_RISK_DISPOSITION.md`.
- [x] SEC-01 same-user trust boundary explicitly disclosed in README/LIMITATIONS/QUICKSTART/SECURITY_REVIEW.
- [ ] Owner explicitly accepts SEC-01 and other listed accepted risks — **OWNER**.
- [x] No BLOCKER. No HIGH finding claimed as fixed when it is an accepted same-user boundary.
- [x] Temp-dir adversarial checks pass (store tamper/truncation, path/SSRF, forged status, task isolation).

## 4. Documentation — DONE except release notes finalization

- [x] README standalone-first; Claude Code marked optional.
- [x] `docs/standalone/QUICKSTART.md`, `CLI_WORKFLOW.md`, `ARCHITECTURE.md`, `INTEGRATION_CONTRACT.md`.
- [x] Test reports: `END_TO_END_TEST_REPORT.md`, `MCP_INDEPENDENT_VALIDATION.md`, `FINAL_TEST_REPORT.md`.
- [x] Security reports: `SECURITY_REVIEW.md`, `docs/release/SECURITY_RISK_DISPOSITION.md`.
- [x] Independent review completed (`docs/standalone/INDEPENDENT_REVIEW.md`,
  `docs/release/FINAL_INDEPENDENT_RELEASE_REVIEW.md`).
- [x] Version/flag/tool-count/test-count consistency issues found by audit corrected.
- [ ] Release notes (GitHub release text) drafted — OWNER before publication.

## 5. Package artifacts — DONE (local)

- [x] Wheel built: `verification_gate-0.3.0-py3-none-any.whl` (136,635 bytes; SHA-256
  `d6a94c38df4980004c8d8daadd4d2e2ddefbc9b1cdf90f01c76c9401237bd647`).
- [x] Sdist built: `verification_gate-0.3.0.tar.gz` (463,364 bytes; SHA-256
  `21456221d26fa22d105e7dff4b23f2531bb3beb4af70c33078f2668c88b9e070`).
- [x] Wheel/sdist contents inspected: plugin bundled; no caches/secrets/keys/personal paths.
- [x] Fresh core-only venv smoke: version, health (`mcp.importable: false`), CLI file task
  VERIFIED/complete, `evidence --verify` ok.
- [x] Fresh MCP-enabled venv smoke: server starts, 14 tools, evaluates standalone task.
- [x] Sdist fresh venv install smoke.
- [ ] Build from clean checkout / reproducible build hash check — OWNER optional; archive
  timestamps make byte-identical rebuild unlikely without SOURCE_DATE_EPOCH.

## 6. Git state — DONE (local)

- [x] Audit branch `v0.3/final-release-readiness-audit` based on `35c961f`.
- [x] `main` unchanged `9203ff44ac434934a5ea5ad5a67d2bef9e71d765`.
- [x] Original standalone branch unchanged `35c961f`.
- [x] Claude Code validation branch unchanged `612f106`.
- [x] Audit docs committed; working tree clean.
- [ ] No push performed — **OWNER authorization required**.
- [ ] No merge to main — **OWNER authorization required**.

## 7. Publication (NOT AUTHORIZED — OWNER ONLY)

- [ ] Owner authorization for push (branch or merge).
- [ ] Merge audit/standalone branch into `main`.
- [ ] Create annotated tag `v0.3.0` on approved commit.
- [ ] Push commits and tag to `https://github.com/MHK-ctrl/verification-gate`.
- [ ] Create GitHub release with release notes from CHANGELOG.
- [ ] Publish package to PyPI (optional; not currently planned/authorized) and verify install.
- [ ] Post-release: verify GitHub release/assets, tag commit equals tested commit, CI green
  on merged main, public README/docs reflect release, install from clean environment.

## 8. Known accepted limitations (must be visible in release notes)

See `SECURITY_RISK_DISPOSITION.md`. None is represented as a solved guarantee.
