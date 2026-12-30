# opencode-tokensaver

Safe, reversible context and allowance optimization for [OpenCode](https://opencode.ai) V2.

It reduces wasted prompt/tool-output tokens for paid API usage, gives free-model helper agents bounded light work,
and keeps every change surgical, backed up and one command away from rollback. It never overwrites your
`AGENTS.md`, model choices, MCP servers or skills unless you explicitly opt into a profile.

## Safety model (what install does NOT do)

- **Dry-run by default.** Without `--yes`, `install.py` only prints a diff.
- **Default profile is `observe`.** It registers a pass-through plugin that records local size metrics only:
  no prompt, message, tool result, model, MCP, skill or instruction file is changed.
- **Never touches your `AGENTS.md`.** Its own short hints live in a separate file referenced through the
  official `instructions` array.
- **Surgical JSONC edits.** Comments, formatting and unrelated keys in `opencode.json(c)` are preserved
  byte-for-byte. A `managed-state.json` records what was added and the previous value of each changed key.
  `uninstall` only reverts entries that are still exactly what tokensaver wrote; if you later change a value
  yourself, it is preserved and reported.
- **No overwrite of collisions.** Plugins, instruction files, skills and agents use unique names
  (`tokensaver`, `tokensaver-light`, a dedicated runtime directory). Existing IDs are not replaced.
- **Contributor/training models are off by default** (`free_pool.allow_training = "off"`). Region-limited
  models are never routed and region restrictions are never bypassed.
- **Reversible by design.** Before every apply it takes a private snapshot; `./rollback.sh` restores it.
  `rollback.sh --target-prefix /tmp/x` lets you rehearse a restore on a copy first.

## Requirements

- OpenCode **V2** (tested with 2.7.0; the plugin checks the hook API and becomes a silent pass-through on
  incompatible versions instead of breaking requests).
- Python **3.9+** (standard library only — no pip packages).
- Bun is needed only for running the plugin unit tests.

## Quick start

```bash
git clone <your-fork-url> opencode-tokensaver
cd opencode-tokensaver

# 1) preview (dry-run: changes nothing)
python3 install.py --profile observe

# 2) opt in to low-risk optimization
python3 install.py --profile conservative --yes

# 3) later, if benchmarks on your workloads pass
python3 install.py --profile balanced --yes

# status / quota / audit
python3 -m tokensaver status
python3 -m tokensaver quota
python3 -m tokensaver audit
```

Other entry points:

```bash
./bin/tokensaver <cmd> ...        # status, doctor, quota, audit, freepool, models, bench, bypass, tune, upgrade-opencode, admission, capabilities, ...
./rollback.sh                     # restore the latest snapshot
python3 uninstall.py              # dry-run removal (add --yes to remove)
python3 uninstall.py --yes --purge-data   # also remove reports/backups (explicit)
```

## Profiles

| Profile | Plugin | Tool-result shaping (L1) | History CCR (L2) | Config overrides | Free pool |
|---|---|---|---|---|---|
| `observe` (default) | on, pass-through | off | off | `update: notify` only | off |
| `conservative` | on | new huge shell/execute output for paid models only; exact original saved | off | `compaction.keep.tokens=24000` | off |
| `balanced` | on | same, lower threshold | old large tool results replaced by deterministic pointer | + `compaction.buffer="20%"`, smaller `tool_output` caps | off |
| `l1-only` | on | balanced thresholds | off | none (`null`) | off |
| `l2-only` | on | off | on (deterministic history CCR) | none (`null`) | off |
| `lab` | on | aggressive thresholds | aggressive | aggressive | on (`public-only`) |

**Free models bypass L1 and L2 by default** (`free_models_bypass: true`): sessions on free-tier models get the
complete, uncompacted context. Compaction applies only to paid models.

### What L1 and L2 actually do

Large `shell`/`execute` results (which OpenCode may already truncate and save locally) are replaced, for paid
models only, by a compact summary containing:

- exact original byte size, line count, sha256 and the path of the byte-exact original in
  `~/.local/share/opencode-tokensaver/runtime/store/tool-results/<sha256>.txt`;
- the first N lines, last M lines, and up to K lines matching error/assertion/test patterns with original line
  numbers;
- a hard summary size cap.

The original is always the complete output (when OpenCode exposes `fullOutputPath`, the plugin reads from there,
so lines beyond OpenCode's own truncation window remain retrievable). Storage is atomic and hash-verified before
a pointer is emitted; if the exact original cannot be written and verified, the plugin leaves the output
untouched. Old originals are cleaned up after `store_retention_hours` (default 72h, also checked hourly while the
plugin is active). The model retrieves missing details with its existing `read` tool (`offset`/`limit`) or
`sed -n`; **no new tool schema is added**.

L2 runs in the `context` hook on old tool results only (outside the protected recent-turn window). The
replacement is a pure function of the original content hash, so identical history always produces identical
bytes. Note that replacing a message in the middle of a conversation can still invalidate a provider cache from
that point onward once; cost/cache effects must be measured on real multi-turn sessions (see docs/BENCHMARKS.md).

Hard protections: no shaping of code, `diff --git`, valid JSON, YAML/TOML/CSS/HTML/XML, reasoning blocks,
tool-call pairs, cache hints, or anything matching secret patterns (API keys, tokens, private key headers). Any
internal error is caught and the original request/result is left untouched (fail-open); the privacy/secret check
skips compaction (fail-safe).

## Durability across OpenCode upgrades and reinstall

- Runtime files live in `~/.local/share/opencode-tokensaver/runtime/`, outside OpenCode's own package and
  config directories. OpenCode only gets one plugin entry, one instructions path and one skills path (plus the
  profile's optional keys).
- Profiles set `update: "notify"` (unless your profile says otherwise) so OpenCode does not silently upgrade
  itself mid-workflow. `python3 -m tokensaver upgrade-opencode` is a backup-first wrapper around the official
  `opencode upgrade` command with an isolated post-upgrade config probe; `python3 -m tokensaver repair --yes`
  restores missing runtime files and managed config entries (including from the newest snapshot if the config
  file disappeared). `python3 -m tokensaver doctor` reports health checks.
- The plugin checks hook availability in `setup()`. On a missing future API it prints a warning and becomes a
  no-op pass-through; all handlers are fail-open and requests are never blocked.
- After deleting and reinstalling OpenCode, reinstall tokensaver with one command:
  `python3 install.py --profile balanced --yes`, `python3 install.py --from-saved-profile --yes`, or
  `python3 -m tokensaver apply-local --yes` for a private local profile stored outside the repo.
- `python3 -m tokensaver bypass on|off --yes` temporarily switches between the optimized local profile and the
  pass-through observe profile; `tune --propose` prints deterministic threshold proposals without applying them.

## Tombstone guard and diagnostics

- `python3 -m tokensaver diagnostics` ranks real token bottlenecks from local OpenCode history (server-recorded
  token/cache totals, compaction counts, tool-result footprint) without external services.
- For private deployments that removed heavy components, `python3 -m tokensaver guard --enforce` keeps a
  `tombstones.json` list enforced: removed MCP servers/providers/skills/paths cannot silently reappear through
  auto-sync or updates. It only touches named tombstone items: newly added MCP servers and user-created skills
  are preserved, shared directories are never deleted wholesale, and mutated configs/removed items are copied
  into a private `guard-archive/` first. Explicit restoration remains a manual decision. A sample user timer can
  run it every 10 minutes (`maintenance/tokensaver-guard.*`). Opt-in templates for weekly free-model probes and
  read-only update checks live in `maintenance/` too (never auto-apply or install anything).

## Output discipline and minimal changes

The managed instructions include always-on (cache-stable) rules for concise answers without dropping required
detail, minimal correct patches reusing existing/stdlib/native code, focused verification, and batching
independent tools. Evidence and tradeoffs are documented in `docs/RESEARCH.md` and `docs/RESULTS.md`; existing
QA benchmarks pass unchanged. Rules are instructions, not a guarantee: re-run your own paired A/B before
claiming savings for your workload.

## Capability Admission Gate and lazy activation

- `python3 -m tokensaver admit skill <path>` quarantines, statically scans, measures description/body
  footprint, optionally runs a cached strong-model review in an isolated HOME, and records a manifest.
  `--yes` installs an approved-candidate skill with backup; long descriptions/missing references become
  `pending` with optimization hints. Local stdio MCP servers are sandbox-probed for real tools/schema chars;
  local plugins get a static scan + isolated free-model smoke; oversized/unknown items stay pending.
- `python3 -m tokensaver admission sync-policies --yes` writes an OpenCode `policies` allowlist
  (`mcp.use`, `skill.use`, `plugin.use`: deny all, then allow baseline built-ins/installed items and approved
  registry entries). Requires OpenCode >= 2.2.3; denied items are removed/not loaded even if configured.
  `guard` keeps the generated allowlist in sync; `doctor` checks it. This is a workflow guardrail, not an OS
  security boundary (a user with shell/config access can edit policies; use `/etc/opencode` managed config for
  stronger enforcement). See `docs/ADMISSION_GATE.md`.
- Progressive/lazy capabilities: `capabilities search "<need>"` / `show <name>` search installed + hub skills
  compactly; `capabilities mcp-list|inspect|call --command "..."` runs an ephemeral stdio MCP session
  (initialize → call → terminate) so tool schemas never sit in every request and no idle process remains.
- `bench` and `diagnostics` now attach catalog-price cost estimates (including worst-case multiplier) next to
  token/cache counts. `models` shows variant multipliers.

## Optional read-only panel

`python3 -m tokensaver panel` serves a stdlib-only dashboard on `127.0.0.1:47800` with a random token stored
in `$XDG_DATA_HOME/opencode-tokensaver/panel-token` (`0600`): shows status, Go quota percentages, free-pool
counts and fixed-context sizes. It does not expose prompts/secrets, has no mutation endpoints and rejects
non-loopback hosts. Use Ctrl+C to stop; nothing runs in the background.

## Free-model pool and helpful subagents

`python3 -m tokensaver freepool` fetches the live catalog (`https://opencode.ai/inference/go/v1/models` for
Go accounts and the local `opencode models` listing), classifies each free model by:

- tool support and context size,
- `training` / `zdr` metadata when available (unknown data-use terms are treated as `public-only`),
- `limited_regions` (restricted models are excluded and never bypassed),
- health/cooldowns from isolated probes (`freepool --probe` runs public text, canary-extraction and tool-write
  probes and stores evidence in `free-probes.json`; failed/rate-limited models get a cooldown).

A private profile can add agents such as `tokensaver-light` (see `profiles/` and
`config/project-snippets/`) to delegate bounded light/public work to a healthy free model. `allow_training`
can be `off` (default), `public-only`, or `all`; the last option must only be chosen after reviewing the
provider's current data-use terms. `freepool --apply` updates the helper agent only when a healthy model exists
and re-applies via the normal managed path (backup + dry-run-capable). Free-tier agents are intended only for
public/bounded packets; never paste private code or secrets into them.

## Benchmarking

`python3 -m tokensaver bench` runs isolated `opencode --standalone` sessions in a throw-away HOME (mode 0700,
deleted afterwards) and records token usage from the JSON event stream. It enforces a Go-allowance circuit
breaker before every paid-model run (default: stop when the 5-hour rolling window rises more than 35 percentage
points from the benchmark start, or reaches 90%; weekly 85%). Free runs do not consume Go allowance.

Built-in synthetic task `log_canary`: a 6,000-line log with exact canary values in the middle and at the end,
forcing a full-output command. It checks both profiles on exactness and reports token/cache deltas.

Real-repository suite: `python3 -m tokensaver bench --task real_repo_suite --manifest benchmarks/real_repos.json
--repo opencode-hotkeys=/path/to/opencode-hotkeys --repo research-os=/path/to/research-os
--repo tinyasr-obsidian-plugin=/path/to/tinyasr-obsidian-plugin --model ... --profile observe,l1-only --save out.json`
runs 15 read-only exact-answer tasks across the three repos in disposable copies (no repository is modified).

## Publishing / CI

- `python3 -m unittest discover -s tests` — JSONC editor, managed install/uninstall/repair, profiles, free-pool
  classification.
- `cd plugin && bun test ../tests/plugin_probe.test.ts` — plugin hooks, shaping, free bypass, protections,
  deterministic history CCR, secret/code skips.
- `.github/workflows/ci.yml` runs both plus `scripts/check_privacy.py`, which rejects personal paths, emails,
  credential patterns or private-local files before anything can be pushed.

## Layout

```text
tokensaver/            Python package (stdlib only): jsonc, managed, profiles, installer, backup, audit, freepool, bench, quota, admission, capabilities, pricing, doctor, tune, upgrade
plugin/                OpenCode V2 plugin (TypeScript): metrics, L1 shaping, L2 history CCR
profiles/              observe, conservative, balanced, lab
config/schema/         JSON Schema for profiles
config/project-snippets/  opt-in per-project MCP snippets (e.g. Figma)
instructions/          generic operating hints added via `instructions`
skills/tokensaver/     package-owned skill explaining compaction markers/retrieval
scripts/               rollback.py, check_privacy.py
tests/                 Python unittest suite + Bun plugin tests
docs/                  architecture, invariants, security, research notes, benchmarks
```

MIT licensed. See `LICENSE`.
