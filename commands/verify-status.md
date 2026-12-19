---
name: verify-status
description: Check the verification status of recent claims and evidence
---

# /verification-gate:verify-status — Check Verification Status

This command shows the current verification status for your session.

## Usage

```
/verification-gate:verify-status [options]
```

## Options

| Option | Description |
|---|---|
| `--session <id>` | Filter by session ID (default: current session) |
| `--limit <n>` | Number of recent claims/evidence to show (default: 20) |
| `--claim <id>` | Show details for a specific claim ID |
| `--evidence` | Show recent evidence instead of claims |

## Examples

### Show recent claims in current session
```
/verification-gate:verify-status
```

### Show recent evidence
```
/verification-gate:verify-status --evidence
```

### Show specific claim details
```
/verification-gate:verify-status --claim claim_abc123...
```

### Filter by session
```
/verification-gate:verify-status --session sess_xyz...
```

## Output

The command returns a summary of:

### Claims (default)
- Claim ID
- Status (VERIFIED/PARTIAL/UNVERIFIED/CONTRADICTED/STALE)
- Claim type and subject
- Timestamp
- Supported flag

### Evidence (with --evidence)
- Evidence ID
- Type (process, test_run, filesystem, git, http, deployment, publication)
- Provenance (observed_tool_result, independent_validator, agent_reported, conversation_summary)
- Timestamp
- Command/path/URL summary

## Related Commands

- `/verification-gate:verify` — Submit a new claim
- `/verification-gate:verify-release` — Verify a release publication