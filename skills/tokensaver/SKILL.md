---
name: tokensaver
description: Recover exact originals after L1/L2 compaction, or run the consent-first self-optimization flow (adopt -> approve -> apply -> verify).
---

# tokensaver

## Compaction retrieval
Large tool outputs may be replaced by a compact summary starting with `[tokensaver]` and a local file path.
Read that exact file with `read` + `offset`/`limit` or `shell` `sed -n 'START,ENDp'`; never guess omitted lines.
Summaries keep byte size, line count, sha256, first/last lines and error/assertion lines with original numbers.
Code/diffs, structured JSON/YAML, secret-bearing output and free-tier sessions are not compacted.

## Self-optimization
To audit this agent's own token usage, follow the repository root `SKILL.md`:
`tokensaver adopt --agent auto` (read-only) -> show plan -> get explicit item approvals -> `apply-plan --yes`
-> `verify-plan` -> `rollback-plan` on failure. Never remove MCP/skills without user consent; unknown usage is
never treated as unused; never read or print credentials.

For bounded light/public tasks, prefer the configured free helper subagent; never send private code/secrets to
free/contributor models; escalate once with full context on failure.
