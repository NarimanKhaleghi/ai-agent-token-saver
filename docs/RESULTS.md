# Validation results — 31 Dec 2026 (sanitized)

Environment: OpenCode v2.7.0, Linux, synthetic fixtures in disposable `HOME`s; no private repository code or
credentials are included here. Paid-model runs were against a Go account with a fail-closed rolling-window
circuit breaker (default +35 percentage points, hard 90% rolling / 85% weekly).

## Automated checks

- `python3 -m unittest discover -s tests`: 36 tests pass (JSONC, managed install/uninstall/repair, profiles,
  free-pool privacy/region/selection, guard safety, pre-existing ownership, fail-closed breaker, privacy scan).
- `cd plugin && bun test ../tests/plugin_probe.test.ts`: 7 tests pass (metrics, L1 shaping, free bypass,
  secret/code/YAML/HTML skip, public-helper secret redaction, deterministic L2 + exact retrieval).
- `python3 scripts/check_privacy.py .`: clean.
- All six built-in profiles + local profile validate; rolled install → delete runtime/config → `repair` →
  `uninstall` round-trip preserves user keys, comments and JSONC object equality on a disposable HOME.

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

## Notes / limitations

- L2 multi-turn result is measured separately in private reports; because turn-1 model trajectory can differ
  between profiles, only paired/repeated runs count as promotion evidence.
- Paid runs consume Go allowance; never run them against the live service. No benchmark was run on the live
  service.
