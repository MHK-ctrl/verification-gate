# Release Artifact Manifest — verification-gate v0.3.0

**Release Version**: 0.3.0  
**Release Commit**: `2ea398e` (branch `release/v0.3.0`, based on audit commit `47354b2`)  
**Build Date**: 2026-12-19 (UTC)  
**Builder**: Local `.venv/bin/python -m build` (no CI/CD pipeline)

---

## Artifacts

| Artifact | Size (bytes) | SHA-256 |
|---|---:|---|
| `verification_gate-0.3.0-py3-none-any.whl` | 136,635 | `d6a94c38df4980004c8d8daadd4d2e2ddefbc9b1cdf90f01c76c9401237bd647` |
| `verification_gate-0.3.0.tar.gz` | 466,799 | `b4f6e259749695ca84a50d1b18931964c467a1fcacc9ec69914256394d2ffad1` |

---

## Content Verification

### Wheel (`verification_gate-0.3.0-py3-none-any.whl`)
- **Files**: 40 entries
- **Contents**: 
  - Package code: `verification_gate/` (all modules)
  - Bundled plugin: `verification_gate/plugin/` (`.claude-plugin/`, `hooks/`, `skills/`, `agents/`, `commands/`, `bin/`, `.mcp.json`)
  - Metadata: `verification_gate-0.3.0.dist-info/`
- **Excluded**: No `__pycache__`, `.venv`, `.env`, `signing.key`, `.DS_Store`, `.git`, `graphify-out/`, `AGENTS.md`, `.github/`, caches, or personal paths

### Source Distribution (`verification_gate-0.3.0.tar.gz`)
- **Files**: 255 entries (non-directories)
- **Contents**: Full source tree including `src/`, `schemas/`, `benchmarks/`, `tests/`, `docs/`, `examples/`, `scripts/`, plugin dirs, `README.md`, `LICENSE`, `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, `pyproject.toml`, release docs
- **Excluded**: No caches, state, keys, `graphify-out/`, `.venv/`, or personal paths
- **Note**: Includes `.gitignore` (standard for sdist)

---

## Installation Verification

### Core-only (no MCP extra)
```bash
python3 -m venv venv-core && venv-core/bin/pip install verification_gate-0.3.0-py3-none-any.whl
venv-core/bin/verification-gate version
# verification-gate 0.3.0 (engine 0.3.0, schema 1.0)

venv-core/bin/verification-gate health --root /tmp/proj --state-dir /tmp/state
# enforcement: ACTIVE, mcp.importable: false

# Full task workflow
venv-core/bin/verification-gate task begin t1 --requirements-json '[{"claim_type":"file_exists","parameters":{"path":"hello.txt"}}]' --root /tmp/proj --state-dir /tmp/state
venv-core/bin/verification-gate task evaluate t1 --root /tmp/proj --state-dir /tmp/state
venv-core/bin/verification-gate task complete t1 --root /tmp/proj --state-dir /tmp/state
venv-core/bin/verification-gate evidence --verify --root /tmp/proj --state-dir /tmp/state
# All commands succeed
```

### MCP-enabled
```bash
python3 -m venv venv-mcp && venv-mcp/bin/pip install verification_gate-0.3.0-py3-none-any.whl 'mcp>=2.3,<3'
venv-mcp/bin/verification-gate mcp  # starts stdio server

# Official MCP SDK client test
# 14 tools discovered: claim_evidence, get_claim, list_evidence, verify_filesystem, verify_git, verify_git_remote, probe_http, begin_task, get_task, register_requirements, add_task_evidence, evaluate_task, get_session_status, get_verification_report
# begin_task → add_task_evidence → evaluate_task(complete=true) → get_session_status workflow verified
```

### Source distribution
```bash
venv-sdist/bin/pip install verification_gate-0.3.0.tar.gz
venv-sdist/bin/verification-gate version
# verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
# Plugin files present in installed package
```

---

## Version Consistency

| Location | Value |
|---|---|
| `pyproject.toml` | `0.3.0` |
| `src/verification_gate/models.py` `ENGINE_VERSION` | `0.3.0` |
| `.claude-plugin/plugin.json` | `0.3.0` |
| `schemas/claim-assessment.schema.json` engine const | `0.3.0` |
| Schema contract version | `1.0` |
| `verification-gate version` output | `verification-gate 0.3.0 (engine 0.3.0, schema 1.0)` |

---

## Test Results (Release Branch)

| Suite | Result |
|---|---|
| Full pytest | 973 passed, 3 skipped |
| Standalone tests | 14 passed |
| Ruff | Clean |
| Mypy (23 files) | Clean |
| Synthetic benchmark | 111/111 PASS |
| Plugin structure | OK |
| Core-only install | PASS |
| MCP-enabled install | PASS |
| Sdist install | PASS |

---

## Security Notes

- No secrets, credentials, API keys, or signing keys in artifacts
- No local paths (`/Users/...`, `/home/...`, `/tmp/...`) in artifacts
- No development caches (`.venv`, `__pycache__`, `.pytest_cache`)
- No `graphify-out/` directory
- All accepted risks documented in `SECURITY_RISK_DISPOSITION.md` and `OWNER_RISK_ACCEPTANCE.md`