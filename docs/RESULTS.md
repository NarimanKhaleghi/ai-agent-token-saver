# Validation results — 31 Dec 2026 (sanitized)

Environment: OpenCode v2.7.0, Linux, synthetic fixtures in disposable `HOME`s; no private repository code or
credentials are included here. Paid-model runs were against a Go account with a fail-closed rolling-window
circuit breaker (default +35 percentage points, hard 90% rolling / 85% weekly).

## Automated checks

- `python3 -m unittest discover -s tests`: 57 tests pass (JSONC, managed install/uninstall/repair, profiles,
  free-pool privacy/region/selection, guard safety, pre-existing ownership, fail-closed breaker, privacy scan,
  15-task real-repo manifest invariants, admission gate/quarantine/policies/review cache, pricing estimates,
  lazy capabilities skill index + ephemeral stdio MCP client).
- `cd plugin && bun test ../tests/plugin_probe.test.ts`: 11 tests pass (metrics, L1 shaping for
  shell/execute/read/webfetch, free bypass, secret/code/YAML/HTML/line-numbered-code protection,
  fail-closed public-helper privacy gate including tool-result pass-through, deterministic L2 + exact retrieval,
  L2 budget protection inside a single long turn, lossless code pointerization with exact original retrieval,
  hard permission Admission hook + approved-hash preservation + cross-language hash parity + tamper denial,
  budget stop on multiple huge results).
- `python3 scripts/check_privacy.py .`: clean.
- All six built-in profiles + local profile validate; rolled install → delete runtime/config → `repair` →
  `uninstall` round-trip preserves user keys, comments and JSONC object equality on a disposable HOME.

## Live configuration verification (31 Dec 2026 hardening pass)

- Default new session model verified in isolation as `opencode-go/deepseek-v4.1-flash` **variant `low`** by
  overriding the built-in `build` agent model (the V2 root `model` field drops `#variant`). Existing sessions keep
  their stored model by design. The earlier `quality` agent was removed as redundant (model is selected by the
  user/current model selector; no unique behavior was provided).
- Admission Gate: `admission sync-policies --yes` wrote 15 allowlist statements (`mcp.use`/`skill.use`/`plugin.use`
  deny-all + baseline/approved allows); isolated OpenCode smoke with the same allowlist loaded the tokensaver
  plugin and passed; `doctor` reports `admission_policies` and `admission_policy_synced` as OK.
- Helper `tokensaver-light` measured in isolation: `system_chars=6481` (core/skill 1254, core/codemode 3303),
  only 3 tool schemas (2074 chars), free-model bypass active; privacy gate passed public prose+URL and blocked
  private path/secret cases. The local `web-search` skill now documents a webfetch-only SearXNG JSON fallback
  for shell-denied helpers.
- Local profile retention raised to 168h and L1 extended to non-code `read`/`webfetch` outputs; code (including
  line-numbered code) remains protected by tests.

## Final hardening pass (31 Dec 2026)

- Removed the redundant `quality` agent/CLI and OmniRoute references from the active package/config; only
  OpenCode + OpenCode Go (plus native free models/helper) remain. Legacy token files are untouched per owner
  request. Admission review model is decoupled via `review_model`.
- Admission Gate completed its MCP/plugin sandbox path: local stdio MCP servers are probed in a scrubbed temp
  HOME for real `tools/list`, schema chars, instructions and tool count; local plugins get an isolated
  free-model smoke. Oversized/unknown MCP/plugin remain pending and policy-blocked. Tests cover allow/deny,
  review cache, MCP sandbox and plugin smoke.
- Aggressive concise instructions pilot (paired, 2 runs, same `calc.py` bugfix task, paid `deepseek#low`):
  both variants passed tests and left tests unmodified; output tokens balanced 422/702 (mean 562) vs aggressive
  455/334 (mean 394.5, ~-30%); instructions file also shrank 2267 -> 1269 chars (fixed input saved every
  request). Adopted the aggressive variant because quality was preserved; pilot n=2 is directional, not proof.
- Free helper smoke while free-tier quota was exhausted returned provider.free-limit (429) and did not fall
  back to a paid model (fail-closed/no-hidden-fallback verified); retryAfter ~71 min. Earlier helper smoke
  (before the limit) measured 6481 system chars, 3 tool schemas (2074 chars), free bypass and privacy gate pass.
- L2/warming/compaction decisions unchanged: no blind warming/background changes without provider TTL and A/B
  evidence; L2 remains documented as provisional/cache-aware.

## Universal agent self-optimization toolkit (final pass)

- Added root `SKILL.md` (agent self-optimization protocol with strict guardrails), universal prompt in
  `integrations/README.md`, and `pyproject.toml` (`pipx install .` exposes `tokensaver`).
- Added adapters: OpenCode (full read/write + SQLite usage), Claude Code and Codex CLI (read-only scan + JSONL
  usage), OpenClaw/Hermes/ZCode/Zed discovery, generic root scanner. Read-only adapters are fail-closed for
  writes: plans are advisory only.
- Added read-only `adopt`/`scan`/`propose` → explicit per-item `approve-plan` → `apply-plan` (backup/quarantine)
  → `verify-plan` → `rollback-plan` flow. Plan integrity is SHA-256 checked; unapproved items are skipped;
  unsafe/unknown writes are refused. Usage-unavailable items are labelled `review_unused`, **never auto-quarantined**
  (explicit `--include-quarantine` is required for quarantine actions).
- Added `skills audit` for skill description/body footprint + usage recommendations.
- Tests: 72 Python (71 runnable everywhere + 1 isolated OpenCode server e2e auto-skipped when binary absent) +
  11 Bun (universal flow, Claude/Codex/generic/OpenClaw apply+verify+rollback, Claude/Codex hook command protocol
  via real `sh -c`, project-scope admission, name-collision/hash-tamper guard, loud policy-sync errors, guard timer
  unit sync, and real isolated OpenCode server permission/skill policy e2e that also asserts live config/registry
  hashes unchanged), plus 7 data-safety/recovery tests (no-write preview rollback, post-backup file preservation,
  rollback-of-rollback, manifest/file tamper pre-abort, post-apply drift refusal + safety copy + idempotency, guard
  restore no-overwrite + checksum refusal, runtime-only update on noop config, secret-free audit log, bulk-approve gate, missing-config fresh install apply/uninstall).
  Docs: full bilingual README (EN/FA), single-page bilingual GitHub Pages site `docs/index.html` (self-contained,
  theme/lang switch, real numbers, caveats), `docs/ADMISSION_GATE.md`.

## Privacy gate checks

- Public-helper (`tokensaver-*`) requests are fail-closed: secrets, private filesystem paths (`/home/...`,
  `~/...`), emails, code fences/diffs, structured code-like payloads and opaque encoded blobs replace the
  whole request with a safe refusal; helper system text is secret/path/email sanitized. Public prose + URL is
  allowed. Unit tests cover secret, private-path and allowed-public cases.

## Free-model qualification (isolated public probes, $0)

`freepool --probe` runs three public probes per model: exact text, canary extraction from a synthetic log line,
and tool-write (`probe.txt` content check). Results are stored in the private `free-probes.json` with timestamps.

- Healthy native `opencode/*` models observed: `deepseek-v4.1-flash-free`, `flint-v1.1-free`, `hy4-flash-free`,
  `mimo-v2.6-flash-free`, `nemotron-3.5-lightning-free`, `big-pickle`, `iceman-free`.
- Failed/unavailable in the current catalog probe: `crux-alpha-free`, `muse-ember-1.1-free`,
  `nemotron-3.5-super-vl-free`.
- `beam-contributor` remains excluded (limited region, never bypassed). `iceman-contributor-free` remains
  unprobed/public-only by policy; native lane is preferred for helper selection.

## `log_canary` repeated L1 benchmark

Same model (`opencode-go/deepseek-v4.1-flash#low`), OpenCode 2.7.0, isolated HOME, `observe` vs `l1-only`:
three independent pairs on 31 Dec 2026.

| Pair | observe total input (uncached + cache) | observe steps | l1-only total input | l1-only steps | exact pass | change |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 57,884 | 3 | 39,817 | 4 | yes / yes | -31.2% |
| 2 | 58,275 | 3 | 28,454 | 3 | yes / yes | -51.2% |
| 3 | 57,835 | 3 | 28,379 | 3 | yes / yes | -50.9% |

Interpretation: observe is stable (~57.9k); l1-only saved ~51% in two of three pairs and ~31% in one pair where
the model took an extra step. No single-run number should be treated as a guarantee; the median l1-only total
input is 28,454 (-50.9% vs median observe 57,884). All outputs were byte-exact on the canary and the original
retrieval store verified. These are synthetic results; real-repo quality gates still require the multi-task
suite described in `experiments/README.md`.

## `l2_multiturn` repeated check (3 pairs)

Same model, 3-turn isolated session; exact canary retrieval passed in all six runs. L2 becomes active in turn 3.
Turn-3 input (uncached + cache read) was 44,471 / 50,200 / 50,123 for `observe` vs 14,641 / 15,129 / 13,772 for
`l2-only` (-67% to -73% on the active turn). End-to-end totals were noisy because turn-1 model trajectories
varied (166–179k vs 69–225k; median worse for l2-only), so L2 is **not proven as a universal default**; full
table and caveats are in `docs/BENCHMARKS.md`. The live local profile may keep L2 enabled for long sessions, but
promotion evidence requires paired per-turn cost/cache evaluation.

## Prior single-run context (historical, not a promotion gate)

Earlier exploratory runs (kept in private reports) showed the same direction but with variance: `observe`
57,595 vs `l1-only`/`balanced` ~28,155, and one earlier attribution run where observe/l1-only failed before
retry. The public docs treat those as exploratory, not as a repeated-result claim.

## Real-repository 15-task suite (isolated copies, paid deepseek#low)

Manifest: `benchmarks/real_repos.json` (5 read-only exact-answer navigation/extraction tasks per repo across
`opencode-hotkeys`, `research-os`, `tinyasr-obsidian-plugin`). Each task ran in a disposable repo copy and a
disposable HOME; repositories and tests were not modified. Quota rolling remained 11% before/after.

| Profile | Passed | opencode-hotkeys | research-os | tinyasr | Total input (uncached + cache) |
|---|---:|---:|---:|---:|---:|
| `observe` | 15/15 | 5/5 (66,090) | 5/5 (70,181) | 5/5 (74,833) | 211,104 |
| `l1-only` | 15/15 | 5/5 (64,813) | 5/5 (78,149) | 5/5 (75,116) | 218,078 |

Quality parity: both profiles solved every task. These QA tasks mostly read small files (no >12KB shell output
above the L1 threshold), so L1 was not expected to save tokens here; the suite validates correctness and the
fail-closed benchmark/breaker path, not a token promotion. Shell-output-heavy/multi-step coding tasks remain a
separate workload class (see the exploratory hotkeys bugfix report).

## External candidates (isolated checks)

- **Headroom 0.46.0** (venv): compressed a synthetic 35,040-token log to 116 tokens (~99.7%) with
  `router:log`, retaining the exact error line and a retrieval hash. Not installed live (proxy hop, extra
  dependency; native L1 covers the reversible output shaping use case).
- **DCP V2 fork 4.0.2**: required peer `@opencode-ai/plugin@0.0.0-beta-18992` separate from V2's
  `@opencode/plugin`; loaded and answered a smoke prompt in isolated OpenCode 2.7.0 (rc 0). Not installed live
  (AGPL-3.0-or-later, duplicate pruning layer, peer-version coupling).
- **Sleev**: closed-source; excluded without install/testing.
## Notes / limitations

- L2 multi-turn result is measured separately in private reports; because turn-1 model trajectory can differ
  between profiles, only paired/repeated runs count as promotion evidence.
- Paid runs consume Go allowance; never run them against the live service. No benchmark was run on the live
  service.
