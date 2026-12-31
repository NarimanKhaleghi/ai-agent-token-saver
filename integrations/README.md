# Using AI Agent Token Saver with any agent

The root `SKILL.md` is a standard Agent Skill. Give it to an agent (or ask the agent to read it from this repo).
The agent must run a **read-only scan first**, show you the plan, and ask before changing anything.

## Universal prompt (copy to any agent)

> Read `SKILL.md` from this repository and follow it exactly. Start with a read-only self-audit of your own
> environment using `python3 -m tokensaver adopt --agent auto --json`. Show me the inventory, usage evidence,
> proposed actions, risks and consequences. Do not change, remove or install anything until I approve specific
> item IDs. Use your strongest model/highest reasoning for the analysis. After applying approved items, run
> verification and rollback if anything fails.

## Agent snippets

| Agent | Where to put the prompt | Notes |
|---|---|---|
| OpenCode | `~/.config/opencode/AGENTS.md` or project `AGENTS.md` | full adapter (scan/usage/apply/rollback/policies) |
| Claude Code | `CLAUDE.md`, `.claude/skills/` (copy root `SKILL.md`) | read-only audit/plan by default; manual/file apply |
| Codex CLI | `AGENTS.md`, `~/.codex/` | read-only audit/plan; config scan best-effort |
| OpenClaw / Hermes / ZCode / Zed | agent instructions / project instructions | discovery via env/paths; advisory unless tested |
| Generic | any agent with shell + Python | `--root` points at the config/project directory |

## Install the CLI (no agent config changes)

```bash
git clone https://github.com/NarimanKhaleghi/ai-agent-token-saver.git
cd ai-agent-token-saver
python3 -m tokensaver adapters list
python3 -m tokensaver adopt --agent auto
```

Optional packaging: `pipx install .` exposes the `tokensaver` command. No third-party Python dependencies.
