# Research notes (snapshot 30 December 2026)

This file records what was verified on the installed environment and from official/primary sources, so future
maintainers do not have to rediscover it. Re-verify before acting: model catalogs, APIs and terms change.

## OpenCode V2 (installed 2.7.0)

- Official docs (verified): plugins guide https://opencode.ai/docs/plugins, server plugin API
  https://opencode.ai/docs/build/plugins/server, migrating V1 plugins
  https://opencode.ai/docs/build/plugins/migrate-v1/.
- Key findings:
  - Local plugin directories are loaded from a directory package entry in `plugins` (array of strings or
    `{package, options}`); with no package exports it loads root `server`/`index` TS files. V2 requires the
    `@opencode/plugin` package (the V1 `@opencode-ai/plugin` is not compatible).
  - Hooks available in V2.7.0 server plugins: `session.hook("context")` (mutable `system`, `messages`, `tools`,
    `options` right before model dispatch), `session.hook("compaction")`, `tool.hook("execute.before" /
    "execute.after")`, `shell.hook("create.before")`, and experimental HTTP/WS hooks. `context` receives
    `metadata.experimental.instructions` per system part for exact per-source size measurement.
  - Actual `tool.execute.after` result shape in this version: `{ output: {exitCode, truncated,
    fullOutputPath, wallTimeSeconds, output}, content: [{type:"text", text}], metadata }` — not a plain string.
    OpenCode already saves the complete shell output at `fullOutputPath` when it truncates.
  - MCP servers are exposed through Code Mode by default; `disabled: true` (not `enabled`) and `codemode`
    keys control servers. Denying every tool can hide server instructions; `execute` denial disables Code Mode.
  - Skills are advertised per step by ID/name/description; bodies load on invocation. `metadata:
    opencode/autoinvoke: false` removes auto-discovery. `.agents/skills` and `.config/opencode/skills` both
    contribute to discovery (precedence order documented at https://opencode.ai/docs/skills).
  - Config schema (live https://opencode.ai/config.json) has `update: "disable"|"notify"|"auto"`
    (old `autoupdate` deprecated), `instructions` array, `skills` array/object, `plugins` array, `permissions`
    ruleset (`action`, `resource`, `effect`), `agents.<id>` with `model`, `mode`, `steps`, `permissions`.
  - Compaction defaults observed in schema: `buffer: "15%"`, `keep.tokens: 15000`; tool output defaults 2000
    lines / 51200 bytes, with full output saved to disk (recoverable). For 1M-context paid models this lets
    context reach ~890k tokens before a lossy summary.

## OpenCode Go catalog (live endpoint, 30 Dec 2026)

- `https://opencode.ai/inference/go/v1/models` returned 42 chat models; usage endpoint is
  `https://opencode.ai/inference/go/v1/usage`.
- Monthly allowance mechanics: a model's effective monthly share equals `$spend / go.monthly_usage.go * 100%`
  of the shared allowance. Prices and `monthly_usage.go` differ dramatically between models, e.g.:
  - `kimi-k3.2-flash`: $0.30/M in, $0.006/M cache read, $1.20/M out, **$15** cap (≈2.0% / 0.04% / 8.0% of
    monthly allowance per 1M tokens).
  - `deepseek-v4.1-flash`: $0.15/M in, $0.003/M cache read, $0.60/M out, **$100** cap (≈0.15% / 0.003% / 0.6%),
    `training: false`, `zdr: true`, `limited_regions: false`.
  - `hy4-flash`: $0.07/M in, **$100** cap, `training: false`, `zdr: true` (cheapest verified input share).
  - `iceman-contributor-free`: $0, `training: true`, `zdr: false`.
  - `beam-contributor`: $0, `training: true`, `zdr: false`, `limited_regions: true` (Go docs list Iran among
    unavailable regions; terms require enabling training on workspace data). **Not routed.**
- Implication: routing routine work from small-cap models to high-cap non-training models cuts allowance
  consumption per token by ~13x without shrinking context — but only after non-inferiority passes benchmarks.

## Candidate external tools (research decisions)

- **OmniRoute** (https://github.com/cheaper-inference/OmniRoute, docs https://omniroute.hagicode.com):
  self-hosted OpenAI-compatible gateway with dashboard, provider catalog, compression engines (RTK, Caveman,
  stacked, OmniGlyph) and optional OpenCode V2 plugin. Maintainer issue #10462 says an `opencode-go` provider
  was added (v3.8.27+), but Go's validated gateway list does not name OmniRoute; treat as unverified until
  end-to-end tests pass (`x-opencode-session` stability, streaming/tool calls, cache effects, usage
  reconciliation). Security: loopback bind, `REQUIRE_API_KEY=true`, encrypted credentials, pinned release.
  Decision for this repo: keep OmniRoute optional; our native V2 plugin implements the useful context
  compaction without a proxy hop, preserving WebSocket transport and session identity.
- **RTK** (https://github.com/rtk-ai/rtk, OmniRoute RTK docs): command-aware test/build/git output filtering.
  Treat vendor percentages as claims; must preserve exit code, failing assertions, stack frames and paths. Not
  enabled here as a second compressor on top of the native plugin.
- **Headroom** (https://github.com/headroomlabs-ai/headroom, Apache-2.0; docs
  https://docs.headroomlabs.ai/docs/opencode): local proxy/plugin with CCR (compress, cache, retrieve). Good
  design reference (our L1/L2 is an original, simpler native implementation keyed by sha256 and using the
  existing `read` tool for retrieval, so no extra tool schema). Not installed/included here; if adopted later,
  compare against the native layers instead of stacking.
- **Sleev** (https://sleev.ai): closed-source context gateway; premium requests may depend on an account /
  external model calls. Excluded by default for auditability/privacy reasons.
- **DCP / `ret2sh/opencode-dcp`**: dynamic context pruning. Upstream `@tarquinen/opencode-dcp` is a V1 plugin
  and is not safe to load in V2; any V2 fork must be audited separately. Our L2 covers the same goal with
  deterministic hash-keyed pointers.
- **Local inference**: not practical on 15 GB RAM shared with desktop load; deterministic/native compaction is
  the first lever.

## Dynamic / lazy capability activation (31 Dec 2026)

- **MCP tool search / lazy loading:** Claude Code and Kiro keep unused MCP definitions out of requests and
  load needed tools on demand; Cloudflare Code Mode collapses thousands of API endpoints into two tools
  (~1,000 tokens); RAG-MCP (arXiv 2505.03275) retrieves a relevant tool subset instead of sending all tools.
  Adopted design: keep top-level OpenCode tool schemas static (cache-safe), discover on demand through
  `tokensaver capabilities ...`. Note: mutating tool schemas every turn would invalidate provider prompt caches.
- **Progressive skills:** OpenCode skills already load SKILL.md on demand and support
  `metadata.opencode/autoinvoke: false` to hide a skill from the advertised list. We keep the 7 core +
  `tokensaver` skills advertised (442 chars) and expose the 452-skill hub via `capabilities search` instead of
  installing it globally.
- **Ephemeral stdio MCP client:** `capabilities mcp-list|inspect|call --command ...` initializes, lists/calls,
  then terminates the server; no idle process and no permanent schema footprint. Approved MCPs are tracked by
  the Admission Gate; schema sandbox measurement for MCP/plugin admission is the next enhancement.
- **Code retrieval candidates (not installed):** Serena (LSP symbol tools, MCP) and jCodeMunch (vendor claims
  96.3% fewer tokens/lookup) need paired A/B including fixed schema/tool-schema overhead; RepoMix packs whole
  repos (not per-query); plain `rg`/ranged `read` + new L1 coverage for read/webfetch stays default.

## Additional isolated checks (31 Dec 2026 second pass)

- **Headroom 0.46.0** (`headroom-ai` in a disposable venv): `headroom.compress()` with
  `CompressConfig(compress_user_messages=True)` reduced a 35,040-token synthetic 3,000-line log to 116 tokens
  (~99.7%) via `router:log:0.00`, kept the exact `ERROR failed at ...` line, and emitted a retrieval hash.
  Not installed live: it is a proxy/compression layer, while native L1 already does reversible shaping with no
  extra hop and preserves free-model bypass/no-fallback semantics.
- **DCP V2 fork (`@p4r4d0xb0x/opencode-dcp`) 4.0.2** (AGPL-3.0-or-later, npm): package was unpacked to a
  disposable directory; it imports `@opencode-ai/plugin@0.0.0-beta-18992` as a peer (separate from V2's
  `@opencode/plugin`), needed that peer installed separately, then loaded and answered `DCP_OK` in an isolated
  OpenCode 2.7.0 session (rc 0, no stderr). Not installed live: AGPL license, duplicate/competing pruning layer,
  and extra peer-version coupling; no end-to-end pruning benchmark was run.
- **Sleev:** closed-source; cannot be independently audited/tested here; excluded by policy.
- **OmniRoute 3.8.56:** installed in a disposable `~/.cache` lab (1,353 packages, 4m, `--ignore-scripts`);
  CLI `--version` printed 3.8.56 and `compression --help` / `context-eng --help` worked. A live gateway/server
  test was not run (would need a dedicated port/profile and provider routing); not enabled live — native
  remains default and proxy-end-to-end routing is a separate explicit experiment.

## Benchmark evidence (this package)

See `docs/BENCHMARKS.md` for the synthetic `log_canary` result: `balanced` reduced total input tokens by ~51%
with identical exact answer and 3 steps vs `observe`, OpenCode 2.7.0, `opencode-go/deepseek-v4.1-flash#low`.
