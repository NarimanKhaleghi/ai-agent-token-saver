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

## Result — OpenCode 2.7.0, `opencode-go/deepseek-v4.1-flash#low`, 30 Dec 2026

| Profile | Exact pass | Steps | Uncached input | Cache read | Output | Reasoning | Total input (uncached+cache) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `observe` | yes | 3 | 23,291 | 34,304 | 189 | 54 | **57,595** |
| `balanced` | yes | 3 | 12,539 | 15,616 | 200 | 35 | **28,155** |

- Total input tokens: **-51.1%** (`balanced` vs `observe`), with identical correctness and step count.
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
- The L1 summary always keeps exit code / full-line count / byte count / sha256 / path; error/assertion lines
  retain original line numbers.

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

Attribution: essentially the entire **-51.1%** saving came from **L1 new-output shaping** (L1-only = 28,305 vs
observe 57,847). `balanced` matched it on this single-turn task; L2 history CCR is not exercised until older
large results are re-sent in later turns (deterministic pointer behavior covered by unit tests).
Note: two initial `observe`/`l1-only` attempts hit a transient `provider.no-route`/model-unavailable catalog
fetch error in the isolated server and were rerun successfully; both were excluded from the table.

## L2 history CCR multi-turn test (observe vs l2-only, 31 Dec 2026)

`opencode-go/deepseek-v4.1-flash#low`, isolated HOME, 3-turn session on a 1,800-line synthetic data file (read
with the read tool in turn 1; exact middle-line canary requested in turn 3):

| Profile | Exact canary | Turns | Total uncached input | Total cache read | Total input | Turn-3 cache read |
|---|---:|---:|---:|---:|---:|---:|
| `observe` | yes | 3/3 | 49,237 | 213,760 | 262,997 | 47,616 |
| `l2-only` | yes | 3/3 | 44,499 | 128,000 | 172,499 | 6,144 |

- Multiturn input **-34.4%** with exact retrieval; turn-3 cache read dropped **-87.1%** while the answer
  stayed byte-exact (`L2-CANARY-5e2D-71Qa`). L2 pointer text is deterministic per content hash (unit-tested).
