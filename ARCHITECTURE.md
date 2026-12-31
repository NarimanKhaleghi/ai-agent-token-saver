# Architecture

```text
OpenCode V2.7 (live service or isolated --standalone)
  │  loads plugin dir:  <runtime>/plugin  (options.profile = profile name)
  │  context hook  ── metrics (sizes only) + deterministic L2 history CCR (paid models only)
  │  tool.execute.after hook ── L1 shaping of large shell/execute output (paid models only)
  ▼
tokensaver CLI (Python stdlib only)
  ├─ jsonc.py      comment-preserving JSONC parser/editor (spans only; validated every edit)
  ├─ managed.py    install/uninstall/repair with ownership check + managed-state.json
  ├─ profiles.py   built-in/local profile validation and merge
  ├─ installer.py  backup → runtime copy → surgical config write → state record
  ├─ backup.py     protected snapshots + scripts/rollback.py (tested on disposable prefix)
  ├─ quota.py      read-only Go usage/model catalog (credential read from local DB in memory, never logged)
  ├─ freepool.py   live free-model registry, privacy/region gates, health lanes, probe cache
  ├─ bench.py      isolated HOME benchmark runner + Go allowance circuit breaker
  ├─ audit.py      read-only footprint inventory (MCP schemas, skills, instructions, processes, quota)
  └─ cli.py        status/quota/backup/rollback/validate/install/apply-local/uninstall/repair/freepool/models/audit/bench/admission/capabilities/doctor
```

## Plugin hooks (OpenCode V2 `@opencode/plugin` 2.7.0 API)

- `ctx.session.hook("context", event)`:
  - records per-request metrics (system chars by instruction key, tool schema chars, message bytes/roles,
    model, free flag) to `metrics/requests.jsonl` (rotates at 5 MB; content never stored);
  - if `history_ccr.enabled` and not `observe_only` and model is paid: iterates messages older than the last
    `protect_recent_turns` user turns and replaces large `tool-result` text values with a deterministic pointer
    summary. The pointer text depends only on `sha256(content)`, so it is stable. Originals are written to
    `runtime/store/tool-results/<sha256>.txt` (mode 0600).
- `ctx.tool.hook("execute.after", event)`:
  - only `shell`/`execute`, only `status == "completed"`, only paid model sessions (unless profile disables
    free bypass), only when thresholds pass;
  - extracts visible text from `result.content` (V2 shape: array of `{type:"text", text}`) or
    `result.output.output`; if OpenCode exposed `result.output.fullOutputPath` with a larger complete original,
    reads that so truncation does not lose lines;
  - skips secrets/protected content; stores complete original keyed by sha256; builds bounded summary
    (header + first N + error/assertion lines with line numbers + last M + hard byte cap); replaces both
    `result.content` and `result.output.output` when present so the model sees the compact version.
- Compatibility: `setup()` verifies `ctx.session.hook`/`ctx.tool.hook` exist; otherwise warns and returns
  without hooks (pass-through). All handlers wrap in `try/catch`.

## Managed config surface

For profile `P` installed at `<runtime>`:

- `plugins[]` item `{"package": "<runtime>/plugin", "options": {"profile": "P"}}`
- `instructions[]` item `"<runtime>/instructions.md"`
- `skills[]` item `"<runtime>/skills"` (or `skills.paths[]` when the user's `skills` is an object)
- profile `config` overrides: `update`, `compaction.keep.tokens`, `compaction.buffer`,
  `tool_output.max_lines`, `tool_output.max_bytes`, optional `model`
- profile `agents` entries (optional), e.g. `agents.tokensaver-light`

Each entry is stored with its previous value in `managed-state.json`; install switches profiles by reverting
previous owned entries first (preserving any user-modified ones), then applying the new ones.

## Local vs public data

- Public repo: generic code, profiles, synthetic benchmark fixtures only.
- Private local profile: `~/.config/ai-agent-token-saver/local-profile.json` or
  `$XDG_DATA_HOME/ai-agent-token-saver/local-profile.json` (mode 0600). Contains machine-specific choices
  (default model, agent thresholds, free-pool policy). Never committed (`.gitignore`).
- Reports and backups live under `$XDG_DATA_HOME/ai-agent-token-saver/` (0700) and are never in git.


## Universal adapter layer (self-optimization)

- `tokensaver/adapters.py` detects agent environments and returns a read-only inventory (`support: "full"` on
  OpenCode, `"file-level"` elsewhere; `full_config_writable` only on OpenCode, `hooks_supported` on Claude
  Code/Codex). OpenCode has plugin L1/L2, `policies` allowlists, `permission.hook("evaluate")` hard Admission
  gate and hash-verified 2-minute guard. Non-OpenCode adapters support consent-approved file-level skill
  shortening and concise-instruction blocks (with backup/rollback); Claude Code can also install consent-gated
  `PreToolUse` admission + `PostToolUse` Bash stdout L1 hooks (`updatedToolOutput` shape-preserving) and Codex
  can install a consent-gated `PreToolUse` admission hook (`~/.codex/hooks.json`, Codex user trust review
  required). `tokensaver/hook_runner.py` fails open on errors. MCP edits on non-OpenCode adapters remain advisory.
- `usage.py` attaches measured usage from OpenCode SQLite or JSONL transcripts; unavailable usage is labelled
  `unavailable` and never treated as unused.
- `planner.py` builds SHA-256-integrity plans with per-item evidence, tier, risk, consequence and applicability.
- `consent.py` records explicit item approvals; `apply_plan.py` only applies approved, applicable items using
  safety snapshot + per-item backups and drift-safe `rollback_plan` (post-apply edits refused unless `--force`,
  with `rollback-safety/` copies); `verify.py` checks applied state. `tokensaver/audit.py` writes secret-free
  `logs/audit.jsonl` (`0600`); `backup.py` writes `manifest.json` + `manifest.json.sha256` and tree hashes;
  `scripts/rollback.py` is preview-only without `--yes`, verifies all hashes before touching files, takes an undoable
  pre-restore safety snapshot and merges directories without deleting post-backup files.
- Root `SKILL.md` is the agent-facing protocol (audit first, ask, apply only approved, verify/rollback,
  evidence labels, strongest-model recommendation). `skills_audit.py` optimizes skills safely.
