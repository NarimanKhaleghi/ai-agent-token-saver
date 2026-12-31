# Capability Admission Gate & lazy activation

Goal: nothing enters OpenCode (MCP, skill, plugin, agent, command, instruction) without passing a
cost/quality/security gate, and anything not approved cannot silently become active.

## Enforcement layers

1. **Admission (before install)** — `tokensaver admit <kind> <source>`:
   - quarantines a private copy under `$XDG_DATA_HOME/ai-agent-token-saver/admission/`,
   - runs deterministic static checks (secrets, prompt injection markers, hidden unicode, pipe-to-shell,
     oversized encoded blobs) and measures skill/instruction footprint (description advertised per step vs
     body loaded once and persisting in history),
   - optionally runs a bounded strong-model review in an isolated HOME (cached by source hash + model;
     fail-closed if unavailable),
   - records a manifest with decision `approved-candidate | pending | rejected`.
   - Skills approved as candidates can be installed with `--yes` (backup + 0600 copy).
   - MCP: local stdio commands are probed in a scrubbed temp HOME (`tools/list`, tool count, schema chars,
     server instructions); oversized/unknown footprint stays `pending`.
   - Plugin: local paths get static scan + isolated free-model smoke in a temp HOME; unknown/failed stays
     `pending`. MCP/plugin approvals feed the policy allowlist; remote/auth-dependent servers remain pending.
2. **Enforcement (ongoing)** — `tokensaver admission sync-policies --yes`:
   - writes OpenCode `policies` allowlist (`mcp.use`, `skill.use`, `plugin.use`: deny all, then allow
     baseline built-ins, installed baseline, and registry-approved items),
   - requires OpenCode >= 2.2.3; denied MCP/skills/plugins are removed/not loaded however configured,
   - `guard` re-syncs the generated allowlist whenever policies are enabled, and `doctor` reports sync status.
   - approved skills are integrity-checked (`installed_sha256` tree hash); tampered or unverified skills lose
     their `skill.use` allow on the next policy sync and are flagged by `doctor`.

3. **Hard tool-permission hook (OpenCode >=2.7 `permission.hook("evaluate")`)**:
   - registered by `plugin/index.ts` (default `admission_guard.enabled: true`) and runs after static rules;
     setting `effect = "deny"` is final (no prompt can override it). Verified on a real isolated OpenCode
     server in `tests/test_admission_integrity.py` even with static `permissions: allow *`.
   - `read` and `shell` access to unapproved skill directories (`.opencode/skills`, `.agents/skills`,
     `.claude/skills`, OpenCode config skills) is denied; `edit`/`write` into skill directories is denied for
     approved skills too (hash protection). Approved skill scripts/references remain readable/runnable by
     their hash-verified path and via the `skill` tool.
   - clean standalone `tokensaver admit|admission|capabilities|guard` commands (no shell chaining/metacharacters)
     are allowed so approval workflows still work.
   - admission quarantine archives and registry/tombstone files are protected from direct read/edit/shell
     tampering; denials log only hashes/counts (never raw commands) to `admission_denials.jsonl`.
   - fail-open on internal exceptions per plugin invariant; on older OpenCode builds without `permission.hook`,
     policies + 2-minute guard still apply (plugin logs hook absence rather than crashing).

4. **Project scope, integrity and 2-minute guard**:
   - `tokensaver admit skill <src> --scope project --project <dir>` installs into `<dir>/.opencode/skills/<name>`,
     records `project`, `scope` and `installed_sha256`, syncs `policies`, and registers the project.
     In-place admission of an existing project skill directory is supported (no self-copy error).
   - Guard matches approvals by exact `installed_path` + scope/project + content hash (never name alone).
     Unapproved or modified project skills are moved to the private `guard-archive` (reversible), never deleted.
   - Install/update the 2-minute systemd timer with `tokensaver guard --install-timer --yes` (stdout goes to
     the systemd journal; JSON action lines also go to `<data>/logs/guard.log`). `doctor` checks timer state,
     ExecStart existence, unapproved skills and approved-skill integrity.
   - project-scoped `policies` resource IDs are global in OpenCode's policy model; guard + direct-file gates
     prevent unapproved same-name project copies on disk. Shell obfuscation is not a substitute for an OS
     sandbox (use managed policy/sandboxing for hostile adversaries).

5. **Non-OpenCode hooks (consent-installed via planner `install_hooks` item)**:
   - `claude-code`: adds `PreToolUse` admission block and `PostToolUse` Bash `stdout` L1 shaping
     (`updatedToolOutput` preserving `stderr`/`interrupted`/`isImage` and other keys; exact stdout saved and
     SHA-256 verified) to `settings.json`, merging without removing existing hooks; backup/verify/rollback.
     Protocol verified via real `sh -c` subprocess tests against official Claude Code hook schemas.
   - `codex`: adds `PreToolUse` skill-bypass block to `hooks.json`. Codex requires its own user hook-trust
     review (`/hooks` in Codex); this tool never passes `--dangerously-bypass-hook-trust`. Live Codex binary
     was not available for runtime verification.

## Lifecycle

`tokensaver admission status` lists registry entries; `approve <id> --force` records explicit override;
baseline installed skills/plugins are grandfathered once by `bootstrap_baseline()` on first policy sync.
Runtime usage/periodic review is manual for now; promote only after tests and real usage.

## Lazy activation (`tokensaver capabilities ...`)

Top-level tool schemas stay static to preserve prompt-cache prefixes. On-demand capabilities are discovered
via a tiny CLI:

- `capabilities search "<need>"` — compact index over installed + `~/.agents/skills-hub` skills (name/desc/path).
- `capabilities show <name>` — load one SKILL.md only when needed.
- `capabilities mcp-list --command "..."` / `mcp-inspect --tool ...` / `mcp-call --tool ... --args JSON` —
  ephemeral stdio MCP client: initializes, lists/inspects/calls, terminates the server (no idle process,
  no schema in every request). Approved MCP entries are listed by `capabilities mcp-catalog`.

This mirrors progressive disclosure / MCP tool search / RAG-MCP ideas in OpenCode without mutating tool
definitions per turn (which would invalidate provider caches).
