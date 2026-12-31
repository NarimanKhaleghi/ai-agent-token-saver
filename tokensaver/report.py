"""Human-readable plan/report rendering."""
from __future__ import annotations

from . import consent


def render_markdown(scan: dict, usage: dict, plan: dict, verify: dict | None = None) -> str:
    lines = [f"# AI Agent Token Saver audit report — {scan.get('name')} ({scan.get('agent')})", "",
             f"- Support level: {scan.get('support')} (writable: {scan.get('writable')})",
             f"- Usage source: {usage.get('source')} (available: {usage.get('available')})",
             f"- Tier: {plan.get('tier')} | window: {plan.get('window_days')}d",
             f"- Plan id: `{plan.get('plan_id')}`", ""]
    s = plan.get("summary", {})
    lines += ["## Inventory", "",
              f"- Skills: {s.get('skills')} | MCP: {s.get('mcp')} | instructions: {s.get('instructions')} | "
              f"plugins: {s.get('plugins')} | agents: {s.get('agents')} | commands: {s.get('commands')}",
              "- Actions: `" + str(s.get("actions", {})) + "`", ""]
    lines += [consent.format_plan(plan), ""]
    if verify:
        lines += ["## Verification", "", f"OK: {verify.get('ok')}"]
        for c in verify.get("checks", []):
            lines.append(f"- {'OK' if c.get('ok') else 'FAIL'} {c.get('name')}: {c.get('detail')}")
    lines += ["", "## Guardrails", "",
              "- Read-only scan/plan: no agent config was modified by this report.",
              "- Nothing is applied until each item is explicitly approved and `apply-plan --yes` is run.",
              "- Quarantined skills/configs are archived with backups and restore via `rollback-plan`."]
    return "\n".join(lines)
