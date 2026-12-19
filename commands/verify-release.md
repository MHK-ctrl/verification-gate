---
name: verify-release
description: Verify a release publication to a registry
---

# /verification-gate:verify-release — Verify Release Publication

This command verifies that a package/release has been published to a registry.

## Usage

```
/verification-gate:verify-release <registry> <release> [options]
```

## Parameters

| Parameter | Required | Description |
|---|---|---|
| `registry` | Yes | Registry name (e.g., "GitHub Releases", "PyPI", "npm") |
| `release` | Yes | Release identifier (version, tag, or package@version) |

## Options

| Option | Description |
|---|---|
| `--url <url>` | Release URL (if known) |
| `--evidence <id>` | Evidence reference for publication record |

## Examples

### Verify GitHub Release
```
/verification-gate:verify-release "GitHub Releases" "v1.2.0"
```

### Verify PyPI Package
```
/verification-gate:verify-release "PyPI" "verification-gate@0.2.0"
```

### Verify npm Package
```
/verification-gate:verify-release "npm" "@myorg/mypackage@1.0.0"
```

## What Happens

The command submits a `release_published` claim to the engine. The engine checks for:

1. **Publication records** — Trusted collector recorded `publication` evidence with `status: "published"|"released"|"live"`
2. **Registry probes** — For supported registries (GitHub Releases, PyPI, npm), the engine can independently verify the release exists

## Supported Registries

| Registry | Verification Method |
|---|---|
| GitHub Releases | GitHub API (read-only) |
| PyPI | PyPI JSON API |
| npm | npm registry API |
| Other | Requires trusted collector to record `publication` evidence |

## Output

Returns a structured assessment:

```json
{
  "claim_id": "claim_abc123...",
  "status": "VERIFIED",
  "supported": true,
  "reason": "GitHub Release v1.2.0 verified via GitHub API",
  "requirements": {
    "publication_confirmed": "satisfied"
  }
}
```

## If Not Verified

| Status | Likely Cause |
|---|---|
| `UNVERIFIED` | No publication evidence recorded |
| `PARTIAL` | Publication record exists but status not "published"/"released"/"live" |
| `CONTRADICTED` | Publication record shows "draft"/"failed"/"not_found"/"deleted" |
| `STALE` | Evidence exists but is older than freshness window |

## Notes

- The engine **does not** automatically probe all registries — only configured ones
- For unsupported registries, you must have a trusted collector record `publication` evidence
- Agent-created publication records are ignored (provenance `agent_reported`)

## Related Commands

- `/verification-gate:verify` — General claim submission
- `/verification-gate:verify-status` — Check verification status