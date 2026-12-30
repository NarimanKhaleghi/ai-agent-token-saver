# Security policy

## Secrets

- tokensaver never prints, logs or persists provider credentials. `quota.py` reads the active OpenCode
  credential directly from the local SQLite database into memory for one HTTPS request; error strings contain
  only exception type names.
- Installer/CLI never copy `auth.json`, `service.json` or `service.json.bak` contents anywhere public. Backups
  are owner-only directories (0700) with files 0600/0700 and are excluded from git.
- Compaction is skipped whenever secret-like patterns are detected, and the content is not copied into the
  local retrieval store.

## Reporting a vulnerability

Open an issue with a minimal synthetic reproduction (no real keys/tokens). For sensitive reports, use GitHub's
private vulnerability reporting on the repository.

## Privacy defaults for public users

- Default profile `observe`: no modification of prompts, tool output, model, MCP, skills or `AGENTS.md`.
- `allow_training = "off"` by default. Models whose metadata says prompts/completions may be used for training
  are excluded; models with unknown data-use terms are restricted to `public-only` use at most.
- `limited_regions` models are excluded and region restrictions are never bypassed (no VPN/proxy/header tricks).
- No automatic privacy/training setting changes and no enabling of `Use balance`.
- Report data and local profiles stay under the user's XDG data/config directories (700/600) and are never
  pushed to GitHub.
- Free/unknown-data-use helper agents (`tokensaver-*`) are configured with file-tool permissions denied and
  guarded by a fail-closed public-packet gate in the plugin: requests containing secrets, private filesystem
  paths, emails/personal identifiers, code fences/diffs, structured code-like payloads or opaque encoded blobs
  are replaced before reaching the provider with a safe refusal (escalate to a paid/private agent); system text
  is path/secret/email-redacted for these helpers. This is deliberately conservative and heuristic, not a formal
  proof of semantic publicness: prose can still contain private business context, so never paste private prose.
  `freepool --probe` only sends synthetic public strings.
- Guard/tombstone archive and compaction originals are stored under private 0700 directories with 0600 files;
  old originals expire via `store_retention_hours`. Redact/rotate credentials before sharing any log/report.

## Coordinator/administrator notes

Keep OmniRoute or any local gateway bound to `127.0.0.1`, require an API key/dashboard auth even locally, pin
tested releases, and never commit provider keys into JSON files, screenshots, logs or reports. Check log
retention and redaction before routing traffic through a gateway.
