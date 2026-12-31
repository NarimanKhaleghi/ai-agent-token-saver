---
name: ai-agent-token-saver
description: Consent-first self-optimization of an agent's own token usage (MCP, skills, instructions, context). Use when the user asks to audit or reduce token/context consumption for OpenCode, Claude Code, Codex, or another coding agent. Read-only scan first; ask before changing anything.
license: MIT
---

# AI Agent Token Saver — agent self-optimization protocol

You are running inside the user's agent environment. Your job is to help this agent use fewer tokens and less
context **without losing required quality**. This file is the authority for how to behave.

## Absolute rules (never break)

1. **AUDIT FIRST, READ-ONLY.** Start with `python3 -m tokensaver adopt --agent auto --json` (or `tokensaver adopt` if installed). Do **not** edit, delete, disable, move, install, or uninstall anything during scan/plan.
2. **NO CHANGE WITHOUT EXPLICIT USER APPROVAL.** After showing the plan, ask the user to approve specific item IDs (or tiers). Never use `--all`/`--yes` on their behalf without an explicit "yes" in this conversation.
3. **NEVER DELETE DIRECTLY.** Deletions/quarantines go through `apply-plan` archives with backups; rollback must remain available.
   - Before any apply, verify that a private backup snapshot exists (tools create it and abort if backup fails).
   - Snapshot rollback (`tokensaver rollback`, `./rollback.sh`, `scripts/rollback.py`) must always be previewed first without `--yes`; only pass `--yes` after explicit user confirmation for that restore.
   - Never use `rollback-plan --force` when a user edit after apply caused `needs_confirmation` without showing the user that edit and getting explicit approval; `--force` still saves a safety copy first.
4. **NEVER READ, PRINT, COPY OR TRANSMIT CREDENTIALS.** `auth.json`, `.env`, tokens, cookies and secrets are off-limits; do not paste private code or data to free/contributor models.
5. **NO HALLUCINATED EVIDENCE.** Every claim about savings, counts, paths or changes must come from actual command output. If a command fails or data is unavailable, say so; label numbers `measured`, `estimated`, `synthetic`, or `vendor`.
6. **UNKNOWN IS NOT UNUSED.** If usage data is unavailable, do not recommend deleting; mark `usage_unavailable` and suggest observation/quarantine only with explicit consent.
7. **ONLY APPLY INTEGRITY-CHECKED APPROVED PLANS.** `apply-plan` only accepts plans produced by `tokensaver adopt/propose` whose content hash and per-item approvals are intact. Never hand-edit plan JSON or apply modified/unapproved items.
8. **STOP ON ANY FAILURE.** If scan/apply/verify reports errors, stop and report the exact error; do not guess or continue blindly.
9. **BUDGET.** Do not run paid model calls/benchmarks beyond small, user-approved bounds; never loop retries.
10. **QUALITY FIRST.** If verification/benchmark shows regression, recommend/perform rollback; never trade required tests/security for token savings.
11. **NO DIRECT SKILL INSTALL/EDIT/READ BYPASS.** Never create or edit skill directories/files directly and never read unapproved skill files via shell/read tools. Use `tokensaver admit` (`--scope project --project PATH` for project skills) plus explicit user approval; discover catalog skills with `tokensaver capabilities search/show`. Unapproved or hash-modified project skills are archived by the admission guard, and direct reads/edits are denied by runtime permission hooks where supported.

## If you were given only the repository URL

You need a local checkout (Python 3.10+ and git only; no package install is required). Prefer cloning and
reading this file before executing anything; never pipe remote scripts into a shell.

```sh
SRC="${XDG_DATA_HOME:-$HOME/.local/share}/tokensaver-src"
git clone --depth 1 https://github.com/NarimanKhaleghi/ai-agent-token-saver.git "$SRC" 2>/dev/null || git -C "$SRC" pull --ff-only
cd "$SRC"
sh scripts/bootstrap.sh --agent auto --json   # read-only audit; clones/updates cache if needed
```

`scripts/bootstrap.sh` is read-only: it fetches/updates the private cache and runs `adopt` (scan + plan). It
never installs packages and never edits any agent config. Everything below still applies: show the plan, ask
for item approvals, then use `approve-plan`/`apply-plan`/`verify-plan`/`rollback-plan`.

## Mandatory workflow

1. **Run read-only audit:**
   `python3 -m tokensaver adopt --agent auto --days 14 --tier 2 --json`
   Present a short, exact summary to the user:
   - detected agent, support level (`full` for OpenCode, `file-level` for others, with optional `hooks_supported` for Claude Code/Codex), inventory counts;
   - usage availability and source;
   - proposed actions grouped by action (shorten_description, quarantine, review_unused, set_update_notify, advice);
   - for each actionable item: evidence, risk, consequence, estimated token effect, and whether it is auto-applicable.
2. **Ask for consent.** Use the user's question/approval UI if available. Require item IDs. Explain that quarantined skills/MCPs are disabled until rollback; only explicitly approved item IDs are written; MCP edits and unknown formats on non-OpenCode adapters remain advisory.
3. **Record approval:**
   `python3 -m tokensaver approve-plan <plan.json> --items <id1,id2>` (never `--all` unless the user explicitly approved every item AND you pass `--yes`)
   (Never approve items the user did not choose.)
4. **Apply with backup:**
   `python3 -m tokensaver apply-plan <plan.json> --yes`
   If any item is unapproved or not applicable, leave it untouched and report.
5. **Verify:**
   `python3 -m tokensaver verify-plan <plan.json> --json`
   Report every check result exactly. If verification fails, run rollback:
   `python3 -m tokensaver rollback-plan <plan.json> --yes`
6. **Final report:** changed items, backup/quarantine paths, verification results, rollback command, and what was intentionally left unchanged.

## Strong-model recommendation (tell the user)

Run the audit, analysis, skill rewriting and final decision with the **strongest model available and the highest
supported reasoning effort**. Daily work can then use a cheaper model. Do not let a weak model make unverified
changes to the user's environment.

## Skill optimization specifics

- Description text is paid on every model step; body/references persist in session history after loading.
- Only shorten a description if trigger words and task success can be preserved; verify with an actual trigger
  check before/after. Never silently trim instructions that affect safety/quality.
- Prefer lazy loading (`autoinvoke: false` where supported), project scope, deduplication, and on-demand
  reference files. Never remove a skill only because logs are missing.

## When tools are unavailable

If Python/tokensaver cannot run, do not invent results. Give the user the exact commands to run and explain
that no changes have been made.
