# Changelog

## Unreleased (2026-12-31 hardening pass)

- Plugin: atomic hash-verified original storage; fail-open skip if storage cannot be verified; retention
  cleanup (`store_retention_hours`); expanded code/diff/JSON/YAML/CSS/HTML/XML protection and secret patterns;
  live registry refresh for free-model bypass; structured event tests.
- Managed install: record and restore pre-existing array items (plugins, instructions, skills); preserve
  user-customised items on uninstall; stricter local-profile validation; `install --from-saved-profile`;
  `repair` restores missing runtime files and prefers the newest snapshot's config when opencode.json is gone.
- Guard: only removes named tombstone items; preserves newly added MCP servers and user-created skills;
  archives mutated configs/removed items under `guard-archive/`; special handling for shared `.agents/skills`.
- FreePool: live catalog handling without stale-cache-only drop, cost-based free classification, isolated
  public probes (text, canary extraction, tool-write), cooldown recording, and managed `--apply` helper update.
- Bench: fail-closed quota circuit breaker for paid runs (including L2 multi-turn), guaranteed isolated-home
  cleanup; `models` reports catalog multiplier/worst-case allowance share.
- New commands: `doctor`, `bypass on|off`, `upgrade-opencode`, `tune --propose`.
- Panel: hardened read-only local dashboard (cookie session, CSP, no `innerHTML`, loopback-only Host check).
- Docs/CI: all profiles validated, public results/templates, sanitized benchmark notes.
