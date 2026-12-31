# Capability Admission Gate & lazy activation

Goal: nothing enters OpenCode (MCP, skill, plugin, agent, command, instruction) without passing a
cost/quality/security gate, and anything not approved cannot silently become active.

## Two layers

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
   - policies can be edited by a user with shell access; this is a strong workflow guardrail, not an OS
     security boundary (use `/etc/opencode` managed config for that).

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
