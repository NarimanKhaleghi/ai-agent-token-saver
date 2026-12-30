# Public benchmark notes (synthetic, reproducible)

These numbers come from the synthetic `log_canary` task built into `tokensaver bench`; they contain no
private code, paths or prompts from real repositories. Run them yourself with `python3 -m tokensaver bench`.

## Setup

- `log_canary`: 6,000-line synthetic log (~650 KB) with two exact canary values: one mid-file (line 3210),
  one at the end (line 6000). The agent must run a full-dump shell command (no pre-filtering) and answer with
  both exact values; the grader requires the exact strings.
- Isolated temporary HOME (`opencode --standalone`, fresh config copy, no MCP servers, temp DB copy removed
  after the run). Profiles: `observe` (pass-through plugin) vs `balanced` (L1 shaping enabled).
- Token counts are from OpenCode's JSON event stream (`step_finish.tokens`), summed over all steps:
  `input` = uncached input, `cache_read` = cached input; both are reported separately because providers price
  them differently. Monetary `cost` is 0 under subscription plans, so raw tokens and provider usage counters are
  the meaningful comparison.

## Exploratory single run — OpenCode 2.7.0, `opencode-go/deepseek-v4.1-flash#low`, 30 Dec 2026

| Profile | Exact pass | Steps | Uncached input | Cache read | Output | Reasoning | Total input (uncached+cache) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `observe` | yes | 3 | 23,291 | 34,304 | 189 | 54 | **57,595** |
| `balanced` | yes | 3 | 12,539 | 15,616 | 200 | 35 | **28,155** |

- This exploratory run showed **-51.1%** total input (`balanced` vs `observe`), with identical correctness and
  step count. It is not a repeated-result guarantee: see `docs/RESULTS.md` for the three-pair validation pass
  and its variance (two pairs ~51%, one pair ~31% with an extra step).
- Plug-in recorded `msg_chars` after the tool step: **54,163 -> 14,492 chars** (~73% smaller message payload).
- Original full output remained byte-exact in the retrieval store; the exact answer was produced in both
  profiles.
- Earlier run with the pre-fix plugin (OpenCode's `result.content` shape was `{type:"text"}` array, not a
  string) showed **no** shaping (msg_chars 44,340 vs 44,161) — this is why the plugin now reads both V2 result
  shapes and prefers `result.output.fullOutputPath` for the complete original. Do not regress this.

## Correctness / privacy checks in this repo

- Unit tests cover: JSONC comment/format preservation, round-trip uninstall byte stability, user-modified key
  preservation, repair re-add, plugin shaping, free-model bypass, secret/code/diff skip, deterministic L2
  replacement, reasoning/tool-call/cache untouched, original retrieval.
- The L1 summary keeps full-line count, byte count, sha256, path, first lines, tail lines and up to
  `max_error_lines` error/assertion lines with original line numbers. Exit status is supplied by OpenCode's
  tool-result metadata/pipeline, not parsed by the plugin; the full original remains retrievable.

## Not yet claimed

- No universal quality claim across all models or tasks; results are for this synthetic task and version.
- Real-repository multi-file tasks and long-session compaction tests are listed as next steps in the plan and
  should be run in isolated worktrees before promoting thresholds for a specific workflow.

## Second task — small TypeScript/Bun regression fix (anonymized real repo)

A clean 49-test TypeScript/Bun plugin repository (copy, no private paths recorded) with one synthetic one-line
regression in a key-normalization function. Prompt: run tests, find root cause, fix source with minimal change,
do not modify tests, re-run tests. Isolated HOME, profile `balanced`, OpenCode 2.7.0, 30 Dec 2026.

| Model | Solved | Steps | Uncached input | Cache read | Output | Reasoning |
|---|---:|---:|---:|---:|---:|---:|
| `opencode-go/deepseek-v4.1-flash#low` | yes | 5 | 6,074 | 31,232 | 364 | 44 |
| `opencode-go/kimi-k3.2-flash#low` | yes | 5 | 7,097 | 26,176 | 390 | 20 |
| `opencode-go/hy4-flash#high` | yes | 8 | 10,375 | 61,952 | 411 | 184 |

All three left tests unmodified and reached 49 pass / 0 fail. `hy4-flash#high` needed more steps and ~2x input
tokens, so it is not preferred for multi-step coding despite its low per-token price. `deepseek-v4.1-flash`
matched the quality reference on this task with much lower allowance-per-token than `kimi-k3.2-flash`; keep
`kimi-k3.2-flash` as the quality-first override for risky tasks.

## Attribution: observe vs L1-only vs balanced (log_canary, 31 Dec 2026)

Same task/model (`opencode-go/deepseek-v4.1-flash#low`, isolated HOME, OpenCode 2.7.0):

| Profile | Exact pass | Steps | Uncached input | Cache read | Total input | Answer | msg chars after tool step |
|---|---:|---:|---:|---:|---:|---|---:|
| `observe` | yes | 3 | 23,543 | 34,304 | 57,847 | exact | 54,435 |
| `l1-only` | yes | 3 | 12,433 | 15,872 | 28,305 | exact | 14,634 |
| `balanced` | yes | 3 | 8,624 | 19,712 | 28,336 | exact | 14,628 |

Attribution: in that single run, essentially the entire saving came from **L1 new-output shaping**. An earlier
attempt and multiple exploratory runs showed material variance, so this table is historical, not a promotion
gate. A repeated validation pass (three independent `observe`/`l1-only` pairs on 31 Dec 2026) is recorded in
`docs/RESULTS.md`: observe was stable at ~57.9k total input; l1-only was ~28.4k in two pairs and 39.8k in one
pair (4 steps). Median reduction was ~50.9%, with all canary answers exact. `balanced` does not exercise L2
until older large results are re-sent in later turns; L2 behavior is unit-tested deterministically.

## L2 history CCR multi-turn test (observe vs l2-only, 31 Dec 2026)

`opencode-go/deepseek-v4.1-flash#low`, isolated HOME, 3-turn session on a 1,800-line synthetic data file (read
with the read tool in turn 1; exact middle-line canary requested in turn 3). Three independent pairs:

| Pair | Profile | Exact canary | Steps (3 turns) | Turn-1 input | Turn-2 input | Turn-3 input | Total input |
|---|---|---|---:|---:|---:|---:|---:|
| 1 | observe | yes | 5 | 74,480 | 44,424 | 44,471 | 163,375 |
| 1 | l2-only | yes | 7 | 119,704 | 45,287 | 14,641 | 179,632 |
| 2 | observe | yes | 5 | 30,737 | 24,970 | 50,200 | 105,907 |
| 2 | l2-only | yes | 8 | 164,122 | 45,572 | 15,129 | 224,823 |
| 3 | observe | yes | 5 | 30,739 | 24,848 | 50,123 | 105,710 |
| 3 | l2-only | yes | 5 | 30,788 | 24,829 | 13,772 | 69,389 |

Interpretation: every run passed exact canary retrieval, and in the turn where L2 is active (turn 3) input fell
consistently to 13.8k–15.1k vs 44.5k–50.2k observe (-67% to -73%). However, end-to-end token totals are noisy
because turn-1 model trajectories vary (one L2 pair took 3 extra steps before L2 could act); median total input
across the three pairs is worse for l2-only (179,632 vs 105,907), so **L2 is not proven as a universal default
promotion**. It remains opt-in/available (profile `l2-only` or `balanced`) and L2 pointer text is deterministic
per content hash (unit-tested). Any promotion must use paired per-turn evaluation and cost/cache weighting.

## Real-repository 15-task suite (31 Dec 2026)

`benchmarks/real_repos.json` has 15 read-only exact-answer tasks across `opencode-hotkeys`, `research-os` and
`tinyasr-obsidian-plugin` (5 each), run in disposable copies/HOMEs with `observe` and `l1-only`, paid
`deepseek-v4.1-flash#low`. Result: **15/15 pass in both profiles** (all three repos 5/5 each); total input
211,104 (`observe`) vs 218,078 (`l1-only`) — no meaningful saving expected because these QA tasks read small
files and do not trigger L1's large-output threshold; rolling quota stayed 11% before/after. This suite checks
correctness and the fail-closed benchmark path; shell-output-heavy coding work is covered by `log_canary` and
the exploratory real-repo bugfix run.
