# Release Audit Baseline

Date: 2026-12-19 (UTC).

## Repository integrity

| Field | Value |
|---|---|
| Repository | `github.com/MHK-ctrl/verification-gate` |
| Audit branch | `v0.3/final-release-readiness-audit` (created from standalone branch) |
| Expected & actual starting HEAD | `35c961feeb6f90225f112741347e989922a92037` |
| `v0.3/standalone-release-readiness` | `35c961feeb6f90225f112741347e989922a92037` (untouched base) |
| `v0.3/claude-code-runtime-validation` | `612f1069053b5b347ca6a43f067998dfd9936af9` (untouched) |
| `main` | `9203ff44ac434934a5ea5ad5a67d2bef9e71d765` (unchanged, v0.2.0) |
| Remote | `origin https://github.com/MHK-ctrl/verification-gate.git` |
| Tags | none |
| Working tree | clean |
| Version metadata | pyproject `0.3.0`; `models.ENGINE_VERSION` `0.3.0`; plugin manifest `0.3.0`; claim-assessment schema engine const `0.3.0`; contract schema `1.0` |

## Baseline structural checks run by lead

```text
$ .venv/bin/verification-gate version
verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
$ .venv/bin/verification-gate schema --check schemas
{"ok": true, "schemas": ["claim-submission", "evidence-record", "claim-assessment"]}
```

- Documentation `.md` path references scanned: none broken.
- Standalone core import inspection (previous audits + this audit): no `integrations.claude_code`
  or `mcp` imports in engine/evidence/tasks/policy/validators; `cli.py` imports the hook
  adapter lazily only for `hook claude-code`; `mcp` import in `health` is optional and handled.
- No Docker/VM/cloud/database/Bedrock/Anthropic auth dependency in `pyproject.toml`
  (`dependencies = ["jsonschema>=4.23,<5"]`, `mcp` optional extra).
- No release tags, GitHub releases, or PyPI publication authorized or performed.

## Audit inputs inspected

- Source: `src/verification_gate/{cli,policy,tasks,evidence,engine,schema,models,probe,locking}.py`,
  `validators/*`, `mcp/server.py`, `integrations/*`.
- Tests: `tests/unit`, `tests/integration`, `tests/adversarial`, `tests/standalone`.
- Packaging: `pyproject.toml`, `schemas/`, plugin dirs, `.github/workflows/ci.yml`.
- Docs: README, CHANGELOG, SECURITY, CONTRIBUTING, docs/standalone/*, docs/v0.3/*,
  docs/ARCHITECTURE/INTEGRATIONS/LIMITATIONS/EVIDENCE_CONTRACT/THREAT_MODEL.
