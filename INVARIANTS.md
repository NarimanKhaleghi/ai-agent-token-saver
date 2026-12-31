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
- The current user task and user text are never rewritten by history CCR. The single newest tool result is
  always protected; older tool results are protected only while both within `protect_recent_results`
  (or turn bound) and the `protect_recent_tokens` character budget (~4 chars/token). Huge recent outputs
  therefore cannot starve compaction of all older outputs.
- L1 changes only the visible tool result, and only when a byte-exact original is saved and referenced.
- L2 code pointerization is lossless redirection only: old tool results larger than `min_bytes` may be
  replaced by an exact pointer (`sha256`, bytes, lines, full exact file path) when `pointerize_code` is true.
  Plain `conservative` profile keeps it off; the original bytes are always retrievable and verified.

## Backup, consent, reversibility and audit

- Every state-changing apply creates a private backup snapshot and aborts before any write if backup creation
  fails. Resulting JSONC is validated before replacing user config.
- Writes require explicit confirmation: plans need per-item approval + `apply-plan --yes` (`--all` also needs
  `--yes`); snapshot rollback is preview-only without `--yes`; guard restore is dry-run without `--yes`.
- Rollback must never lose post-apply/post-backup user data:
  - Snapshot rollback verifies manifest/entry hashes BEFORE touching anything, saves a pre-restore safety snapshot,
    merges directories (never `rmtree`s extra user files) and never overwrites a directory with a file.
  - `rollback-plan` refuses drifted files unless `--force` and always saves a `rollback-safety/` copy before
    overwriting or removing; completed rollbacks are marked so re-runs are idempotent.
  - Guard restore checks archived content hash and never overwrites an existing destination.
- All mutations append structured events to private `logs/audit.jsonl` (`0600`) without file bodies or secrets.

## Capability admission integrity

- Approved skills are matched and allowlisted by exact installed path, scope/project and content hash
  (`installed_sha256`), never by name alone. Tampering invalidates approval and is quarantined by guard.
- Admission/policy sync errors after approval must fail loudly (never swallowed); runtime default policy
  stays deny so an unsynced item stays blocked.
- OpenCode `permission.hook("evaluate")` denial is final for unapproved skill file read/write/shell access
  while approved hash-verified skill resources remain usable. Hook errors fail open.

## Content protection (never compacted or lossy-summarized)

- Source code blocks, `diff --git` patches, valid JSON payloads are never lossy-compressed or edited; only
  L2 historical exact-pointer replacement may redirect old tool results to byte-identical stored originals.
- Structured tool schemas, tool call inputs, system/developer instructions.
- Secrets are never pointerized or stored: secret-like patterns cause compaction to be skipped entirely.
- Media/image parts and reasoning blocks are never altered.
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
