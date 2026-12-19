---
name: verify
description: Submit a completion claim for verification
---

# /verification-gate:verify — Submit a Completion Claim

This command helps you submit a structured claim for verification by the verification-gate engine.

## Usage

```
/verification-gate:verify <claim_type> <subject> <assertion> [parameters...]
```

## Claim Types

| Type | Description | Required Parameters |
|---|---|---|
| `command_succeeded` | Process completed with exit code 0 | `command` (optional) |
| `tests_passed` | Test run completed, all tests passed | `command` (optional), `framework` (optional) |
| `file_exists` | Path exists and is a regular file | `path` (or `scope.target`) |
| `file_hash_matches` | File exists and SHA-256 matches | `path`, `sha256` |
| `git_commit_exists` | Commit object exists in repository | `commit` (7-64 hex), `repo` (optional) |
| `git_changes_committed` | Worktree clean, commit on branch | `repo` (optional), `commit` (optional) |
| `git_changes_pushed` | Push confirmed, tracking ref matches | `remote` (default "origin"), `branch` (optional), `repo` (optional) |
| `http_endpoint_ok` | HTTP GET completed, 2xx status | `url` |
| `deployment_healthy` | Deploy completed + health check passed | `url`, `deploy_command` (optional), `environment` (optional) |
| `release_published` | Release published to registry | `registry` (optional), `release` (optional) |

## Examples

### Verify test completion
```
/verification-gate:verify tests_passed "unit-tests" "All unit tests passed" command="pytest -q" framework="pytest"
```

### Verify file creation
```
/verification-gate:verify file_exists "config-file" "Configuration file created" path="config.yaml"
```

### Verify git push
```
/verification-gate:verify git_changes_pushed "main-branch" "Changes pushed to origin/main" remote="origin" branch="main"
```

### Verify deployment
```
/verification-gate:verify deployment_healthy "production-deploy" "Application deployed and healthy" url="https://app.example.com/health" deploy_command="./deploy.sh production" environment="production"
```

## What Happens

1. The command constructs a claim submission with the provided parameters
2. It calls the `claim_evidence` MCP tool (or CLI if MCP unavailable)
3. The engine evaluates the claim against stored evidence and fresh validators
4. You receive a structured assessment with:
   - `status`: VERIFIED / PARTIAL / UNVERIFIED / CONTRADICTED / STALE
   - `supported`: true only if VERIFIED
   - `reason`: Human-readable explanation
   - `requirements`: Which requirements were satisfied/missing
   - `missing_evidence`: What evidence is needed
   - `evidence_considered`: What evidence was used

## Tips

- **Reference evidence by ID** — The hook adapter automatically records evidence from your tool usage. Use the `evidence_ref` from the hook's `additionalContext` output.
- **Don't include inline evidence** — It's always ignored. Only reference stored evidence.
- **Be specific** — The engine checks exactly what you claim, not what you meant.
- **Use fresh evidence** — Default freshness is 10 minutes (configurable).

## If Status is Not VERIFIED

| Status | What to Do |
|---|---|
| `PARTIAL` | Check `missing_evidence`; re-run operation if needed |
| `UNVERIFIED` | No evidence found; run the operation first |
| `CONTRADICTED` | Evidence shows claim is false; investigate |
| `STALE` | Evidence too old; re-run operation |

## Related Commands

- `/verification-gate:verify-status` — Check recent verification status
- `/verification-gate:verify-release` — Verify a release publication