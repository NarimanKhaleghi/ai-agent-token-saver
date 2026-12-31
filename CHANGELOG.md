# Changelog

## Unreleased (2026-12-31 enforcement pass)

- L2 history CCR: budget protection by recent tool results (default 6) and recent tokens (default 32k) so
  long single-user agent runs remain compactable; lossless exact-pointer code history (`pointerize_code`,
  enabled in balanced/l2-only/lab, off in conservative); turn protection kept when >=2 user turns exist.
  Metrics now record `msg_chars_after`, `l2_replaced`, `l2_saved_chars`, `l2_code_pointerized`,
  `l2_protected_skipped`, `l1_shaped_total`, `l1_saved_chars_total`.
- Capability Admission Gate: project-scope skills (`admit --scope project --project PATH`), in-place admission
  of existing project skills, automatic policy sync on approval, guard discovers OpenCode project directories
  (read-only SQLite) and archives unapproved `.opencode/skills/*` entries reversibly; doctor reports them;
  always-on instructions forbid direct skill file creation/reading.
- Universal adapters: non-OpenCode agents (Claude Code, Codex, OpenClaw, Hermes, ZCode, Zed, generic) get
  approved file-level skill description shortening and a marked concise-rules instruction block with backup,
  verify and rollback; MCP edits remain advisory/fail-closed.
- Tests: 58 Python + 9 Bun; privacy scan clean.
## Unreleased (2026-12-31 universal self-optimization)

- Root `SKILL.md` protocol + universal prompt + `pyproject.toml`.
- Adapters (OpenCode full, Claude Code/Codex JSONL read-only, OpenClaw/Hermes/ZCode/Zed discovery, generic)
  with usage collection and read-only/advisory fail-closed writes.
- Consent-first plan flow: `adopt`/`scan`/`propose` → `approve-plan` → `apply-plan` → `verify-plan` →
  `rollback-plan`; SHA-256 plan integrity, backups/quarantine, no auto-quarantine without explicit flag.
- `skills audit`, bilingual README (EN/FA), bilingual self-contained GitHub Pages `docs/index.html`.
- Tests: 58 Python + 9 Bun.

## Unreleased (2026-12-31 final pass)

- Removed the redundant `quality` primary agent and its CLI/state; only OpenCode/OpenCode Go and the optional
  native free helper remain. Admission review model is `review_model` (decoupled).
- Removed OmniRoute references from package docs/config; legacy owner token files untouched.
- Admission Gate: added scrubbed-HOME stdio MCP `tools/list`/schema/instructions probe and isolated local
  plugin smoke; MCP/plugin can become approved-candidates when measured, otherwise stay pending/policy-denied.
- Instructions tightened to strict concise/minimal-code rules after paired 2x2 pilot (all tests passed, mean
  output tokens 562 -> 394.5, instructions size 2267 -> 1269 chars).
- Tests: 45 Python + 8 Bun; privacy scan clean; doctor green with 15 policies.

## 2026-12-31 second hardening pass

- Default model variant fixed: `agents.build.model = opencode-go/deepseek-v4.1-flash#low` while root model is
  variant-free; verified new sessions use `variant=low`. The redundant `quality` agent/CLI was removed later;
  models are selected manually and only OpenCode/OpenCode Go providers remain configured.
- Output discipline + minimal-code/planning rules added to the always-on instructions (quality-preserving,
  concise, no hidden failures).
- L1 extended safely to non-code `read`/`webfetch` outputs; line-numbered code is protected; retention in the
  local profile raised to 168h. Pricing estimates (live catalog + multipliers, reasoning priced as output)
  added to bench and diagnostics.
- Capability Admission Gate: `admit` quarantine/static scan/footprint/optional cached strong-model review,
  skill installation with backup, pending MCP/plugin state, registry/manifests, `admission sync-policies`
  OpenCode allowlist (`mcp.use`/`skill.use`/`plugin.use`, >=2.2.3), guard policy re-sync, doctor checks;
  baseline skills/plugins grandfathered once. Live config has 15 policy statements and `doctor` is green.
- Lazy capabilities: `capabilities search/show` over installed+hub skills; ephemeral stdio MCP client
  (`mcp-list|inspect|call`) with no persistent schema/process; approved MCP catalog.
- Helper privacy gate now only blocks user-supplied packets (allows its own public tool results), preventing
  self-blocking on webfetch; local `web-search` skill documents webfetch-only SearXNG fallback for helpers.
- Docs: `docs/ADMISSION_GATE.md`, README updates, dynamic-activation research notes. Tests: 44 Python + 8 Bun.

## 2026-12-31 hardening pass

- Plugin: atomic hash-verified original storage; fail-open skip if storage cannot be verified; retention
  cleanup (`store_retention_hours`); expanded code/diff/JSON/YAML/CSS/HTML/XML protection and secret patterns;
  fail-closed public-helper privacy gate (blocks secrets/private paths/emails/code/opaque payloads and
  redacts helper system text); live registry refresh for free-model bypass; structured event tests.
- Managed install: record and restore pre-existing array items (plugins, instructions, skills); preserve
  user-customised items on uninstall; stricter local-profile validation; `install --from-saved-profile`;
  `repair` restores missing runtime files and prefers the newest snapshot's config when opencode.json is gone.
- Guard: only removes named tombstone items; preserves newly added MCP servers and user-created skills;
  archives mutated configs/removed items under `guard-archive/`; special handling for shared `.agents/skills`.
- FreePool: live catalog handling without stale-cache-only drop, cost-based free classification, isolated
  public probes (text, canary extraction, tool-write), cooldown recording, and managed `--apply` helper update.
- Bench: fail-closed quota circuit breaker for paid runs (including L2 multi-turn and real-repo suite),
  guaranteed isolated-home cleanup; `models` reports catalog multiplier/worst-case allowance share;
  `bench --task real_repo_suite` runs the 15-task manifest in `benchmarks/real_repos.json` on disposable copies.
- New commands: `doctor`, `bypass on|off`, `upgrade-opencode`, `tune --propose`.
- Panel: hardened read-only local dashboard (cookie session, CSP, no `innerHTML`, loopback-only Host check).
- Docs/CI: all profiles validated, public results/templates, sanitized benchmark notes; real-repo 15-task
  suite manifest (`benchmarks/real_repos.json`) and isolated lab checks for Headroom 0.46.0, DCP 4.0.2 and
  Headroom/DCP isolated checks (none enabled live).
