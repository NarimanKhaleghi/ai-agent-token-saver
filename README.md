# AI Agent Token Saver

**English** | [فارسی](README.fa.md) · [Interactive overview (GitHub Pages)](https://narimankhaleghi.github.io/ai-agent-token-saver/)

[![CI](https://github.com/NarimanKhaleghi/ai-agent-token-saver/actions/workflows/ci.yml/badge.svg)](https://github.com/NarimanKhaleghi/ai-agent-token-saver/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

**Hand this to your coding agent and let it optimize its own token usage — safely, with your consent, and with
evidence.**

AI Agent Token Saver is a consent-first, agent-executable self-optimization toolkit for AI coding agents. It scans an
agent's own MCP servers, skills, plugins, instructions, agents and usage logs, measures what actually costs
tokens, and proposes step-by-step optimizations. **Nothing is installed, removed or edited without explicit
approval**, and every change is backed up, testable and reversible.

> **Self-optimizing, not just compressing:** you introduce one Skill/prompt to your agent; the agent audits
> itself, explains the tradeoffs, asks you what to approve, applies approved items, verifies quality, and
> reports real numbers.

---

## Why this exists

Most token savers either shrink a prompt blindly or require trusting a proxy/gateway. AI Agent Token Saver instead:

| Principle | What it means in practice |
|---|---|
| **Consent first** | `adopt`/`scan`/`propose` are read-only. `apply-plan` requires approved item IDs; unapproved items stay untouched. |
| **No silent deletion** | Removals are quarantined/archived with backups and a `rollback-plan` path. |
| **Measured, not guessed** | Usage comes from real local logs/DB when available; otherwise the plan says `usage_unavailable` and does not treat unknown as unused. |
| **Quality gate** | Changes are verified; paired A/B results are reported honestly, including noisy/inconclusive runs. |
| **No credential access** | `auth.json`, `.env`, tokens and secrets are never read, printed or copied. |
| **Portable** | One CLI + a standard `SKILL.md`; OpenCode gets L1/L2, policies and a hard `permission.hook("evaluate")` Admission gate; Claude Code/Codex support consent-installed official hooks plus file-level optimization, and OpenClaw/Hermes/ZCode/Zed/generic get safe file-level skill/instruction optimization (all with backup + rollback). |
| **Strong-model advice** | The Skill explicitly tells the agent to use its strongest model and highest reasoning for audit/planning, while daily work can stay cheap. |

---

## Proof in numbers (measured, with caveats)

All rows are real local experiments run in disposable HOMEs. `-X%` is computed against the paired baseline;
full commands and raw methodology are in [`docs/RESULTS.md`](docs/RESULTS.md) and
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

| Scenario (what was actually tested) | Baseline | AI Agent Token Saver result | Change | Quality / caveat |
|---|---:|---:|---:|---|
| **`log_canary`** (6,000-line synthetic log, full-dump required; paid `deepseek-v4.1-flash#low`; 3 paired runs) | observe total input: 57,884 / 58,275 / 57,835 | L1-only total input: 39,817 / 28,454 / 28,379 | **median -50.9%** (pairs: -31.2%, -51.2%, -50.9%) | exact answers 3/3; one outlier took 4 steps instead of 3 |
| **L2 multi-turn** (3-turn session reading a 1,800-line file; canary requested in turn 3; 3 pairs) | turn-3 input 44.5–50.2k | turn-3 input 13.8–15.1k | **turn 3: -67% to -73%** | all 6 runs exact; end-to-end totals were noisy → **not promoted as default** |
| **Long-turn L2 mechanism benchmark** (`scripts/bench_long_turn.ts`; 32 large code `read` outputs, 9 user turns, 7,456,539 B; deterministic, not a model A/B) | 7,456,539 B (~1,864,135 est tokens); `pointerize_code=false` gives 0% reduction | 261,914 B (~65,479 est tokens), 31 pointers | **-96.5% message bytes** | 31/31 byte-exact originals SHA-256 verified; newest result untouched; repeat output byte-identical; early canary recoverable via pointer (not in immediate context) |
| **Concise/minimal-code rules** (2 paired runs, fixing a bug in `calc.py`; test file must stay unmodified) | output tokens mean 562; instructions 2,267 chars | output tokens mean 394.5; instructions 1,269 chars | **output -29.8%**; instructions **-44%** | 2/2 tests pass; small directional pilot |
| **Real-repo 15-task suite** (5 read-only exact-answer tasks each in `opencode-hotkeys`, `research-os`, `tinyasr-obsidian-plugin`) | observe: 15/15, 211,104 total input | L1-only: 15/15, 218,078 total input | parity (no saving expected: small reads) | proves correctness/no regression; not a savings claim |
| **Free helper isolation** | — | `system_chars=6481`, 3 tool schemas = 2,074 chars | — | when free quota hit HTTP 429, **no paid fallback** occurred |
| **Unit/plugin/privacy gates** | — | **71 Python + 11 Bun tests** | — | privacy scan clean; CI green |
| **Fixed context cleanup (historical local measurement)** | old session 52,547 chars/request | fresh session 15,787–15,995 chars/request | **~-70% fixed prompt chars** | from local reports; re-measure with `tokensaver diagnostics` on your setup |

### What the tested scenarios actually are

- **`log_canary`:** synthetic 6,000-line log with two exact canary values; the agent must run a full-dump shell
  command and return both values. Only the L1 reversible output shaping is varied.
- **L2 multi-turn:** read a 1,800-line synthetic file in turn 1, then ask for its middle-line canary in turn 3;
  compares `observe` vs `l2-only`.
- **15-task real-repo suite:** read-only extraction/navigation facts across three real repositories; both
  profiles must answer exactly (see [`benchmarks/real_repos.json`](benchmarks/real_repos.json)).
- **Output-rules pilot:** a small failing `calc.py` regression; both variants fixed it with tests unmodified,
  while the prompt/instructions overhead and output token mean were compared.

> **Not claimed:** a universal percentage, quality preservation on every workload, or that synthetic results
> equal real-repo savings. We rejected tools whose independent numbers were negative (e.g., RTK measured
> +7.6% cost in a public benchmark) and left unverified tools disabled.

---

## How it works (agent-driven loop)

```
You introduce SKILL.md / prompt to your agent
                  │
                  ▼
[1] Read-only scan: tokensaver adopt --agent auto
    inventory: skills, MCP, plugins, instructions, agents, settings, usage
                  │
                  ▼
[2] Plan with evidence: actions, risk, consequence, rollback, estimated impact
                  │
                  ▼
[3] You approve specific item IDs (or choose a tier; no hidden changes)
                  │
                  ▼
[4] Apply: backup + atomic edits + quarantine archive
                  │
                  ▼
[5] Verify + (optional) paired benchmark; rollback on failure
                  │
                  ▼
[6] Report: what changed, evidence, test results, rollback command
```

Start with the [`SKILL.md`](SKILL.md) in this repository. A universal prompt is in
[`integrations/README.md`](integrations/README.md).

---

## Quick start

### Best way: give this URL to your agent

Send your agent this repository URL and this prompt:

> Read `https://raw.githubusercontent.com/NarimanKhaleghi/ai-agent-token-saver/master/SKILL.md` and follow it
> exactly. If you need a local checkout, clone the repo into a private cache and run
> `sh scripts/bootstrap.sh --agent auto --json` (read-only audit only). Show me the inventory, usage evidence,
> proposed actions, risks and consequences. Do not change, remove or install anything until I approve specific
> item IDs. Use your strongest model and highest reasoning; verify after applying and roll back on failure.

The agent bootstraps the CLI itself (git + Python 3.10+, no pip needed), runs the read-only audit, asks for
consent, then applies and verifies. `scripts/bootstrap.sh` never modifies agent config by itself.

### Manual quick start

```bash
git clone https://github.com/NarimanKhaleghi/ai-agent-token-saver.git
cd ai-agent-token-saver

python3 -m tokensaver adapters detect
python3 -m tokensaver adopt --agent auto --days 14 --tier 2     # read-only report + saved plan
python3 -m tokensaver approve-plan <plan.json> --items <id1,id2>
python3 -m tokensaver apply-plan <plan.json> --yes             # backup + apply only approved items
python3 -m tokensaver verify-plan <plan.json> --json
python3 -m tokensaver rollback-plan <plan.json> --yes          # if needed
```

Optional install of the CLI: `pipx install .` exposes `tokensaver` and `ai-agent-token-saver` (Python 3.10+, stdlib only; no dependencies).
OpenCode users can also use the existing reversible profile installer:

```bash
python3 install.py --profile observe          # dry-run diff only
python3 install.py --profile conservative --yes
python3 install.py --profile balanced --yes
```

---

## What it can optimize

| Layer | What AI Agent Token Saver does | Where |
|---|---|---|
| **Output discipline** | Always-on concise + minimal-code/planning rules; preserves exact code/errors/tests. | OpenCode profile instructions; guidance for other agents |
| **Tool output (L1)** | Reversible compaction for large shell/execute/read/webfetch outputs; code/JSON/diff/YAML protected; exact original stored with SHA-256. | OpenCode plugin |
| **History (L2)** | Deterministic SHA-256 pointer replacement for old large tool results; protects the newest result and only budget-bounded recent results so large reads do not stall compaction; lossless code pointerization (`pointerize_code`) in balanced/l2/lab (off in conservative). | OpenCode plugin |
| **Context & compaction** | `compaction` keep/buffer and `tool_output` limits; fixed-context audit; MCP/skill inventory. | OpenCode profiles |
| **Skills** | Description vs body footprint, unused/duplicate review, lazy/on-demand loading, description shortening with explicit approval. | `tokensaver skills audit`, planner |
| **MCP / capabilities / Admission** | Lazy capability catalog, ephemeral stdio MCP sessions, Admission Gate + `policies` allowlist + final `permission.hook("evaluate")` gate + hash integrity + 2-minute guard. | `capabilities`, `admission`, `guard` |
| **Cost / cache visibility** | Catalog-price cost estimates with multipliers, cache hit/cost breakdown, fail-closed quota breaker. | `bench`, `diagnostics`, `models` |
| **Verification** | Unit/integration tests, privacy scan, isolated-HOME benchmarks, paired A/B and rollback. | `tests/`, `bench`, `verify-plan` |

### Optimization tiers

| Tier | Scope | Safety |
|---|---|---|
| **0** | Audit/report only | zero changes |
| **1** | Safe hygiene: concise instructions, `update: notify`, context-safe defaults | no deletions |
| **2** | Skills audit/optimization, MCP/skill review, lazy/quarantine with explicit approval | backup + rollback; unknown ≠ unused |
| **3** | Reversible L1/L2, compaction/cache work, Admission policies, helper routing | adapter write + benchmark gate |
| **4** | Aggressive thresholds/experimental tools | only with isolated A/B + explicit approval; default off |

---

## Supported agents

| Agent | Detection | Usage evidence | Apply | Status |
|---|---|---|---|---|
| **OpenCode** | config + data dirs | local SQLite session/tool DB | full managed apply/rollback + policies | **Full (tested)** |
| **Claude Code** | `~/.claude`, `CLAUDE_CONFIG_DIR`, `~/.claude.json` | JSONL transcripts when present | file-level skill/instruction writes + consent-installed `PreToolUse` admission and `PostToolUse` Bash L1 hooks (`updatedToolOutput`) | Command-protocol tests + fixture apply/rollback (live `claude` binary not run here) |
| **Codex CLI** | `~/.codex`, `CODEX_HOME` | JSONL logs when present | file-level skill/instruction writes + consent-installed `PreToolUse` admission hook (`hooks.json`; Codex user hook-trust review required) | Command-protocol tests + fixture apply/rollback (live `codex` binary not run here) |
| **OpenClaw / Hermes / ZCode / Zed** | env/path discovery or `--root` | JSONL logs if present | file-level skill/instruction writes with backup/rollback; MCP advisory | OpenClaw fixture apply/rollback; discovery fixtures |
| **Generic** | `--root PATH` | unavailable unless logs found | file-level skills/instruction block with backup/rollback | Always available |

**Honesty note:** every adapter supports safe **file-level** writes for approved skill description
shortening and marked concise-rules instruction blocks (with backups and `rollback-plan`). Claude Code can
also install consent-gated `PreToolUse`/`PostToolUse` hooks into `settings.json` (L1 for Bash `stdout` preserves
`stderr` and the Bash output object shape); Codex can install a `PreToolUse` hook into `hooks.json` but requires
its own user trust review in `/hooks` (never bypassed with `--dangerously-bypass-hook-trust`). Neither live
`claude` nor `codex` CLI binaries were installed on the build machine, so hook verification for those two used
exact `sh -c` command execution against official hook schemas, plus planner apply/verify/rollback tests.
OpenCode's permission Admission hook WAS tested against a real isolated OpenCode server (overriding static
`permissions: allow *` for unapproved skill files while allowing approved hash-verified skills and clean
`tokensaver admit` commands). Shell obfuscation is not an OS sandbox; MCP edits on non-OpenCode adapters stay
advisory/fail-closed. All scan/propose operations are read-only and require explicit item approval to write.

**Admission & project skills on OpenCode:** `tokensaver admit skill <src> --scope project --project <dir> --yes`
installs into the project with integrity hash (`installed_sha256`), syncs the `policies` allowlist, and approves
only that exact path+hash. Guard (2-minute timer via `tokensaver guard --install-timer --yes`) and
`permission.hook("evaluate")` block unapproved or tampered skills; approved hashes are verified before keeping
their `skill.use` allow.

## Real measured results (not inflated claims)

All numbers below are from paired isolated runs; full methodology and raw reports live in
[`docs/RESULTS.md`](docs/RESULTS.md), [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) and local report files.

- **`log_canary` (paid `deepseek-v4.1-flash#low`, 3 paired runs):** observe total input stayed ~57.9k;
  L1-only median was **28.4k (~-50.9%)**; two pairs ~51% and one outlier pair (4 steps) ~31%; **all exact**.
- **L2 multi-turn (3 pairs):** turn 3 input dropped **-67% to -73%** with exact retrieval, while end-to-end
  totals were noisy; **not promoted as universal default** — documented honestly.
- **Instructions A/B (2 pairs, code bugfix task):** all tests passed, tests unmodified; output-token mean
  **562 → 394.5 (~-30%)**; instruction file shrank **2267 → 1269 chars**. Adopted because quality was preserved
  (small pilot, directional evidence).
- **Real-repo suite (15 read-only tasks across 3 repos):** **15/15 pass** in `observe` and in `l1-only`;
  211,104 vs 218,078 total input (small QA reads do not trigger L1; parity check, not a savings claim).
- **Helper context:** `system_chars=6481`, 3 tool schemas (2074 chars), free bypass + privacy gate tested; when
  the free tier hit its limit (HTTP 429), the system **did not fall back to a paid model**.
- **Quality gates:** 71 Python unit tests + 11 Bun plugin tests pass; deterministic `scripts/bench_long_turn.ts` gates pass in CI; privacy scan clean.

What we do **not** claim: a universal percentage, quality preservation on every task, or that synthetic log
results equal real-repo savings. Vendor claims (RTK, Headroom, Caveman/Ponytail papers) are labelled as such;
RTK was rejected by an independent benchmark showing +7.6% cost, and other external tools were not enabled
without net measured benefit.

---

## Guardrails built into the Skill and CLI

- `adopt`/`scan`/`propose` never modify agent config.
- `apply-plan` refuses unapproved items, refuses non-applicable/unknown adapters, and never edits plans whose
  integrity hash changed.
- Changes are atomic (backup + rewrite) and `rollback-plan` restores them.
- Comparisons and plans are written under a private data dir (0700/0600), with no secrets.
- The Skill mandates: ask before acting, stop on errors, label evidence, never claim unmeasured savings, and
  recommend the strongest model/highest reasoning for the audit/decision phase.

---

## OpenCode plugin details

The OpenCode adapter includes:

- **L1** shaping for large non-code `shell`/`execute`/`read`/`webfetch` outputs; exact originals stored
  atomically and SHA-256 verified before a pointer is emitted; retention cleanup.
- **L2** deterministic old tool-result pointers (opt-in / cache-aware caveats documented).
- **Privacy gate** for free/public helper agents: user-supplied packets containing secrets, private paths,
  emails, code/diffs or opaque payloads are replaced with a safe refusal; tool results from allowed public tools
  are not re-blocked.
- **Admission Gate** (`tokensaver admit ...`): quarantine, static security/license scan, footprint measurement,
  optional cached strong-model review, isolated stdio MCP probe and plugin smoke; `policies` allowlist
  (`mcp.use`/`skill.use`/`plugin.use`) enforced by OpenCode + `guard`.
- **Lazy capabilities** (`tokensaver capabilities ...`): compact skill search, on-demand SKILL.md show, and
  ephemeral stdio MCP `list/inspect/call` so unused schemas never stay in every request.
- **Cost visibility** (`tokensaver bench --save`, `diagnostics`): tokens by input/cache/output/reasoning plus
  estimated USD including multipliers.
- **Safety tooling:** backups, managed-state uninstall, tombstone guard, update checker, `doctor`, read-only
  panel, rollback rehearsal.

Profiles: `observe` (no prompt/output change), `conservative`, `balanced`, `lab`, `l1-only`, `l2-only`.

---

## CLI reference (most used)

```bash
tokensaver adopt --agent auto --tier 2        # read-only scan + saved plan
tokensaver scan --json                        # inventory + usage
tokensaver propose --agent opencode --tier 2  # plan only
tokensaver approve-plan <plan> --items id1,id2
tokensaver apply-plan <plan> --yes
tokensaver verify-plan <plan> --json
tokensaver rollback-plan <plan> --yes
tokensaver skills audit [--json]
tokensaver adapters detect
tokensaver admission status|sync-policies
tokensaver admit skill <path> [--yes]
tokensaver capabilities search "<need>"
tokensaver capabilities mcp-list --command "..."
tokensaver doctor
tokensaver bench --task log_canary --model ... --profile observe,l1-only
tokensaver bench --task real_repo_suite --manifest benchmarks/real_repos.json --repo ...
```

Existing OpenCode lifecycle commands: `status`, `quota`, `audit`, `diagnostics`, `backup`, `rollback`,
`validate`, `install`, `apply-local`, `uninstall`, `repair`, `freepool`, `models`, `bench`, `bypass`, `guard`,
`admission`, `capabilities`, `upgrade-opencode`, `tune`, `panel`, `updates`.

---

## Rollback and safety

- **Backups before any write, or nothing is written:** `apply_profile`, `apply-plan` and `sync-policies` create
  private `0700/0600` snapshots (`manifest.json` + `manifest.json.sha256` + per-file/tree hashes) covering config,
  runtime plugin/instructions/profiles and the Admission registry. Resulting JSONC is validated before replacement.
- **Explicit consent on every write:** scan/propose are read-only; `apply-plan` needs `--yes` and approved item IDs;
  `approve-plan --all` additionally requires `--yes`; **`tokensaver rollback`, `./rollback.sh` and
  `scripts/rollback.py` are preview-only unless `--yes` is passed.**
- **Rollback cannot silently lose your data:**
  - Snapshot rollback verifies every hash before touching anything, saves a pre-restore safety snapshot (which can
    itself be rolled back), **merges directories without `rmtree`** so files added after backup survive, and refuses
    overwriting directories with files or following symlinked target subdirectories.
  - `rollback-plan --yes` refuses to overwrite files modified after apply (`needs_confirmation`) unless you pass
    `--force` — and even then copies the current version into `rollback-safety/` first. Re-running rollback is idempotent.
  - Guard archives are indexed with hashes (`moves.jsonl`) and restorable via `tokensaver guard --restore <path> --yes`,
    which refuses destination overwrite and checksum mismatches.
- **Audit log without secrets:** append-only `<data>/logs/audit.jsonl` (`0600`) records apply/rollback/backup/approval
  events with content/secret fields stripped, plus `guard.log`, systemd journal and hash-only admission-denial logs.
- Invalid/unapproved plans, unknown adapters and unsupported actions fail closed (no writes).
- No hidden paid fallback; no region bypass; no automatic training/privacy opt-in. Full details:
  [`docs/ROLLBACK.md`](docs/ROLLBACK.md).

See [`SECURITY.md`](SECURITY.md), [`INVARIANTS.md`](INVARIANTS.md), [`docs/ADMISSION_GATE.md`](docs/ADMISSION_GATE.md),
[`docs/ROLLBACK.md`](docs/ROLLBACK.md).

---

## Development & tests

```bash
python3 -m unittest discover -s tests -v     # 57 tests
(cd plugin && bun test ../tests/plugin_probe.test.ts)  # 9 tests
python3 scripts/check_privacy.py .
```

CI runs unit tests, privacy scan, profile validation, Bun plugin tests and a disposable-HOME install/uninstall
round-trip. Architecture and decisions: [`ARCHITECTURE.md`](ARCHITECTURE.md), [`docs/RESEARCH.md`](docs/RESEARCH.md),
[`docs/RESULTS.md`](docs/RESULTS.md), [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

## Limitations / intentionally disabled

- OpenCode has full plugin/policy/MCP/L1 + permission-gate automation; Claude Code supports consent-installed
  PreToolUse/PostToolUse hooks plus file-level apply, Codex supports a consent-installed PreToolUse hook (user trust
  review required) plus file-level apply, and other adapters support file-level apply with backups/rollback. MCP
  config edits on non-OpenCode adapters stay advisory until format-tested.
- `warming` and changes to `compaction.background`/compaction model are not enabled without provider TTL and
  paired evidence.
- External gateways/tools (RTK, Headroom, DCP, OmniRoute, SuperCompress, etc.) are not enabled live; prior
  isolated tests and reasons are documented.
- Remote/auth-dependent MCP admission remains `pending` until it can be sandbox-probed.

## License

MIT © Nariman Khaleghi. See [`LICENSE`](LICENSE).
