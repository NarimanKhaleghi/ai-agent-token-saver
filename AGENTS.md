# AGENTS.md — working on opencode-tokensaver

Audience: coding agents (and humans) improving this repository. Read `ARCHITECTURE.md` and `INVARIANTS.md`
before changing behavior.

## Non-negotiable invariants

1. **Install must be safe on strangers' machines.** Default is dry-run + `observe` profile. Never overwrite
   `AGENTS.md`, existing plugins/skills/agents with colliding IDs, model choices, or unrelated JSONC keys and
   comments. Every managed change must be recorded in `managed-state.json` and revertible only when unchanged.
2. **Files are surgical JSONC edits.** Use `tokensaver/jsonc.py` (`set_object_key`, `array_add_unique`, ...).
   Do not round-trip user config through `json.dump`.
3. **Plugin failures fail open.** Every hook must be wrapped in `try/catch`; an internal error means the
   original request/result goes through untouched. Compatibility guard on `ctx.app.version` / hook presence
   must keep the plugin pass-through on unknown future APIs.
4. **Never compress/protect:** code, `diff --git`, valid JSON/YAML, tool schemas, reasoning blocks, tool-call
   IDs/pairing, `cache` hints, secrets. Secret patterns or protected content cause compaction to be skipped.
5. **Free models bypass compaction** by default. Do not "optimize" free sessions by shrinking their context
   unless a profile explicitly disables the bypass and benchmarks prove no quality loss.
6. **Determinism for L2.** Any rewrite of historical messages must depend only on the original content
   (sha256-keyed) so repeated requests produce identical bytes and prompt-cache prefixes remain valid.
7. **No hidden paid fallback**, no region bypass, no automatic privacy/training opt-in, `Use balance` never
   enabled by this tool. Training/contributor models default to `off`.
8. **Exact originals always retrievable** at the path recorded in the marker; never lose lines beyond
   OpenCode's own truncation window (use `result.output.fullOutputPath` when present).

## Changing profiles/thresholds

Profiles are data (`profiles/*.json`) validated by `tokensaver/profiles.py` and
`config/schema/profile.schema.json`. When proposing threshold changes:

1. Validate: `python3 -m tokensaver validate <profile>` and `python3 -m unittest discover -s tests`.
2. Run plugin tests: `cd plugin && bun test ../tests/plugin_probe.test.ts` (needs `bun`; `plugin/node_modules`
   may be symlinked/installed for type imports only — the runtime does not require it).
3. Benchmark in isolated HOMEs only: `python3 -m tokensaver bench --task log_canary --model <model> --profile
   observe,<candidate> --save <report>`. Never test against the live OpenCode service. Paid-model runs are
   protected by a Go-allowance circuit breaker (rolling window +35 percentage points, hard caps).
4. Promote only when every quality gate passes (exact answer, no lost canary, error/exit-code lines present,
   original fully retrievable) **and** measured input+cache-read tokens decrease. Never promote a scalar
   average that hides one critical failure.

## Adding a new model candidate

1. Resolve the exact live ID from `https://opencode.ai/inference/go/v1/models` (or your provider's catalog);
   check `cost`, `go.monthly_usage`, `go.training`, `go.zdr`, `go.limited_regions`, context and tool support.
2. Never assume a free or big-context model is better; qualification needs a text probe and a tool-call probe.
3. Update `free-probes.json` only with evidence; unknown `training` means `public-only` scope at best.
4. Record results in an experiment folder: profile hashes, OpenCode version, catalog snapshot, token counts
   (input/cache-read/cache-write/output/reasoning separated), quota percentages before/after, gate outcomes.

## Testing commands

```bash
python3 -m unittest discover -s tests -v
(cd plugin && bun test ../tests/plugin_probe.test.ts)
python3 scripts/check_privacy.py .
```

## Release hygiene

Never commit credentials, `local/`, `local-profile.json`, `auth.json`, service secrets, reports with private
paths, or `/home/<user>` absolute paths. `scripts/check_privacy.py` is enforced by CI. Keep the repo MIT
licensed; original code only — do not copy code from other optimizers (Headroom, DCP, Sleev, OmniRoute) into
this package without checking license compatibility and attribution.
