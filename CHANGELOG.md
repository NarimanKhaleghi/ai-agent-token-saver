# Changelog

## Unreleased (2026-12-31 admission/L2 hardening)

- OpenCode hard Admission via `permission.hook("evaluate")`: final deny overrides static `allow` rules for
  unapproved skill reads/edits/shell access and admission-state tampering while keeping hash-verified approved
  skill scripts/references and clean standalone `tokensaver admit` usable. Verified on a real isolated server.
- Admission integrity: `installed_sha256` tree hashes verified in Python and plugin (parity-tested); scope/path
  binding instead of name-only matching; policy sync errors raise loudly (fail-closed policy default); tampered
  skills lose `skill.use` allow and are archived by guard; `save_registry` keeps `.bak`.
- Guard: 2-minute timer (`guard --install-timer --yes`), journal + `guard.log` audit output, no `StandardOutput=null`;
  doctor checks timer/ExecStart, unapproved project skills and approved-skill integrity.
- L2: protects newest tool result unconditionally and older results only within both result/turn bound and token
  budget; `pointerize_code` verified by `scripts/bench_long_turn.ts` (96.5% byte reduction on 7.46 MB fixture,
  31/31 exact originals, deterministic repeat), wired into CI.
- Non-OpenCode: metadata consistent (`support="file-level"`, `full_config_writable` only OpenCode,
  `hooks_supported` on Claude/Codex); consent-gated `install_hooks` planner/apply/verify/rollback action installing
  Claude Code PreToolUse admission + PostToolUse Bash stdout L1 (`hook_runner.py`) and Codex PreToolUse admission;
  file-level apply/rollback tested for Claude Code, Codex, generic and OpenClaw; project instruction targets.
- Data-safety, backup, consent and audit hardening:
  - Snapshot rollback (`scripts/rollback.py`, `tokensaver rollback`, `rollback.sh`) is now PREVIEW-ONLY without
    `--yes`, verifies manifest sidecar + every file/tree hash BEFORE touching any file, creates an undoable
    pre-restore safety snapshot, merges directories instead of `rmtree` (preserving files added after backup) and
    refuses overwriting directories with files or following symlinked subdirectories.
  - `apply_profile` validates JSONC before backup/write and snapshots runtime plugin/instructions/profiles too;
    runtime-only changes now apply/backup correctly even when config text is noop (fixed `noop` skip).
  - `apply-plan` creates a full pre-apply safety backup and aborts on backup failure; `rollback-plan` refuses to
    overwrite post-apply user edits without `--force` and saves a `rollback-safety/` copy even with `--force`; rollback
    is idempotent. `sync_policies` backs up `registry.json` alongside config and validates JSONC before writing.
  - Guard archives record hashes in `moves.jsonl` with `guard --restore` / `--list-archive` (no-overwrite, hash
    verification, dry-run unless `--yes`). `approve-plan --all` requires `--yes`. Added secret-free `audit.py` log.
- Tests: 72 Python + 11 Bun; deterministic long-turn CI gate; privacy scan clean.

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
- Tests: 58 Python + 9 Bun (superseded by the 64 + 11 pass above); privacy scan clean.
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
