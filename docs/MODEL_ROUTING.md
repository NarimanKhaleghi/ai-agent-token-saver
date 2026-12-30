# Model routing (quality-first, public guide)

This is a policy template, not a universal claim that one model wins every task. Re-run your own isolated
benchmarks and keep the `kimi`/paid quality path available for risky work.

| Tier | Where | Model / mechanism | Use for | Guard rails |
|---|---|---|---|---|
| T0 | deterministic | shell/rg/read ranges/git diff/tests/JSON tools | lookup, extraction, checks | no LLM call, no context |
| T1 | helper subagent | best healthy `opencode/*-free` selected by `freepool --apply` (current local: `deepseek-v4.1-flash-free#low`) | bounded public text summaries/extraction | file tools denied; public packets only; secret-redaction safety net; max 8 steps; escalate once |
| T2 | routine paid | benchmark-selected efficient Go model (e.g. `deepseek-v4.1-flash#low` if your gates pass) | normal multi-step coding | isolated benchmark before changing default; circuit breaker |
| T3 | manual stronger model | `kimi-k3.2-flash` (or another verified Go model selected manually) | security, migrations, ambiguity, production-impacting work | never compare only by price; quality gates first |
| T4 | independent review | strong model in a separate read-only session | review of plans/patches/security | deterministic tests remain the oracle |

## Local decisions

- Default is `opencode-go/deepseek-v4.1-flash#low` (configured on the build agent so the variant is retained);
  switch models manually in OpenCode when a stronger model is needed. No automatic quality agent/mode exists.
- Native free models are preferred over contributor/training models. `beam-contributor` remains excluded
  (limited region). `allow_training = "public-only"` only permits contributor models for public-scope tasks,
  never private code; the helper agent's file tools are denied.
- Free helper agents never silently fall back to paid models. If a helper attempt fails tests/tools/confidence,
  escalate once with full context to T2/T3; no retry loops.
- Quota safety: `bench` and paid runs must fail closed when quota is unavailable and respect the rolling/hard
  caps. `models` shows catalog multiplier windows; budget in worst-case multiplier terms.
