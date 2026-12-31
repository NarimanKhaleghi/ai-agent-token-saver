# INVARIANTS.md

These invariants are enforced by code and tests; a change that breaks one is a regression even if it saves
tokens.

## Request/message integrity

- Tool call ids, names and namespaces are never changed; assistant `tool-call` parts and matching `tool`
  role `tool-result` parts stay paired.
- Reasoning parts (including `encrypted` data) are never altered, reordered or removed.
- `cache` / cache hints (`CacheHint`, `cache_control`) and part order remain intact; L2 replacement depends
  only on original content bytes so it is stable across turns.
- Images/media parts are never touched.
- The current user task, acceptance criteria and recent protected turns (default 2 user turns) are never
  rewritten by history CCR.
- L1 changes only the visible tool result, and only when a byte-exact original is saved and referenced.

## Content protection (never compacted)

- Source code blocks, `diff --git` patches, valid JSON payloads.
- Structured tool schemas, tool call inputs, system/developer instructions.
- Secret-like patterns (`sk-...`, `ghp_...`, `AKIA...`, `Bearer ...`, private key headers, `AIza...`,
  `xox?-...`): compaction is skipped entirely, the material is not copied to the local store.
- Small outputs: below `min_bytes` / `min_lines` thresholds nothing happens.

## Safety and privacy

- No hidden fallback from free/cheap models to a paid model; no enabling of `Use balance`.
- `training: true` models are excluded when `allow_training == "off"`, restricted to `public-only` scope when
  `allow_training == "public-only"`; `limited_regions: true` is excluded unless explicitly allowed, and
  region restrictions are never bypassed.
- Unknown data-use metadata is treated as `public-only`.
- No workspace privacy or training setting is ever changed automatically.
- Reports and logs never contain credential values or full prompts; only lengths, hashes and tool names.

## Reversibility

- Every apply takes a `0700`/`0600` snapshot first.
- `managed-state.json` records pre-existing value/existence for each object key and exact value for array
  items.
- Uninstall/rollback restores previous values only when the current value still equals what tokensaver wrote.
  User-modified values are preserved and reported.
- Archival moves (checkpoint cleanup, plugin backup) never delete user files; `rollback.sh` can restore them.

## Compatibility

- Plugin registration is a local directory path package entry in `plugins`, with profile name passed via
  `options`.
- `setup()` guards missing hook APIs and logs a warning; all hooks are fail-open.
- Runtime lives under `$XDG_DATA_HOME/ai-agent-token-saver/runtime` (default
  `~/.local/share/ai-agent-token-saver/runtime`), not inside OpenCode's package or config directories.
