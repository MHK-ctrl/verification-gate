# Packaging Verification (Release Audit)

Date: 2026-12-19 (UTC). Audit branch `v0.3/final-release-readiness-audit` @ base
`35c961feeb6f90225f112741347e989922a92037`. Builds written only under `/tmp/...`; nothing
uploaded or published.

## Artifacts (reproducible build command)

```bash
.venv/bin/python -m build --outdir /tmp/vg-release-audit-dist
# Successfully built verification_gate-0.3.0.tar.gz and verification_gate-0.3.0-py3-none-any.whl
```

| Artifact | Size (bytes) | SHA-256 |
|---|---:|---|
| `verification_gate-0.3.0-py3-none-any.whl` | 135,389 | `64fef6d35f5ee247b06b15242bd49fb267bd8a8b95bdbb03bc8c552e1dca6756` |
| `verification_gate-0.3.0.tar.gz` | 449,142 | `46014d346a1373f0aa34fe0bf9af04901ed96d50b35174edc05440ef73f938f7` |

(Note: Python wheel/sdist timestamps are embedded in archives; byte hashes can vary on
rebuild. Recorded hashes identify the audited build.)

## Contents inspection

- **Wheel:** 40 files, top-level `verification_gate/` + `verification_gate-0.3.0.dist-info/`;
  plugin assets bundled under `verification_gate/plugin/` (`.claude-plugin/plugin.json` +
  `icon.png`, `hooks/hooks.json`, `skills/`, `agents/`, `commands/`, `bin/`, `.mcp.json`).
  No `.venv`, `__pycache__`, caches, `.env`, `signing.key`, `.git`, or `.DS_Store`.
  Metadata: `Name: verification-gate`, `Version: 0.3.0`, Python `Requires-Python >=3.11`,
  core dependency `jsonschema>=4.23,<5`; MCP only under optional extra.
- **Sdist:** 251 files; includes `src`, `schemas`, `benchmarks`, `tests`, `docs`, `examples`,
  `scripts`, plugin dirs, `README`, `LICENSE`, `CHANGELOG`, `CONTRIBUTING`, `SECURITY`,
  `pyproject.toml`. No caches, state, keys, or `graphify-out/`.

## Fresh-environment installation — core only (no MCP extra)

```text
python3 -m venv /tmp/vg-audit-core
pip install wheel
verification-gate version  -> verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
verification-gate health --root ... --state-dir ...
  -> enforcement ACTIVE, mcp.importable False, exit 0 (does not crash without mcp)
verification-gate task begin core-task --requirements-file reqs.json ...
verification-gate task evaluate core-task ...
  -> status complete, requirements[0].assessment_status VERIFIED
verification-gate evidence --verify ...
  -> {"ok": true, "records": 0, "errors": []}
```

## Fresh-environment installation — MCP enabled

```text
python3 -m venv /tmp/vg-audit-mcp
pip install wheel && pip install 'mcp>=2.3,<3'
MCP stdio client (official mcp SDK) against installed package:
  initialize -> server_info.version 0.3.0
  list_tools -> 14 tools
  evaluate_task(core-task) -> status complete
```

## Sdist install smoke (previous run / isolated venv)

`pip install verification_gate-0.3.0.tar.gz` in fresh venv → `verification-gate 0.3.0
(engine 0.3.0, schema 1.0)`; plugin files present in installed package.

## Version/metadata consistency

- `pyproject.toml` `0.3.0`; `models.ENGINE_VERSION` `0.3.0`; `.claude-plugin/plugin.json`
  `0.3.0`; `schemas/claim-assessment.schema.json` engine const `0.3.0`; schema contract
  remains `1.0`. `verification-gate schema --check schemas` → ok.
- PyPI publication has **not** occurred; README/QUICKSTART state install from source/wheel.

## Outstanding

- No build reproducibility test (bit-identical rebuild) performed; archive byte hashes will
  differ across rebuild timestamps. Functional build verified twice (lead + packaging audit).
- No code-signing/SBOM/provenance attestation generated; out of scope for v0.3.
