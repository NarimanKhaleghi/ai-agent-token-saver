"""Skill-specific audit: description overhead, body cost, usage and recommendations."""
from __future__ import annotations

import json
from typing import Any

from . import adapters, planner, usage as usage_mod


def audit(agent: str = "auto", home: str | None = None, root: str | None = None, days: int = 14) -> dict:
    sc = adapters.scan(agent=agent, home=home, root=root)
    us = usage_mod.collect(sc["agent"], sc, days=days)
    usage_mod.enrich(sc, us)
    plan = planner.build_plan({**sc, "mcp": [], "instructions": [], "plugins": [], "agents": [], "commands": [],
                               "settings": {}, "skills": sc["skills"]}, us, tier=2, days=days)
    rows = []
    by_skill = {}
    for it in plan["items"]:
        if it.get("kind") == "skill" and it.get("action") != "keep":
            by_skill.setdefault(it.get("name"), []).append({"action": it["action"], "reason": it.get("reason"),
                                                            "proposed": it.get("details", {}).get("proposed_description"),
                                                            "savings": it.get("estimated_savings")})
    total_desc = 0
    total_body = 0
    for s in sc.get("skills", []):
        total_desc += int(s.get("desc_chars") or 0)
        total_body += int(s.get("body_chars") or 0)
        rows.append({
            "id": s.get("id"), "name": s.get("name"), "path": s.get("path"), "scope": s.get("scope"),
            "description_chars": s.get("desc_chars"), "description_tokens_per_step": s.get("description_est_tokens_per_step"),
            "body_tokens_once": s.get("body_est_tokens_once"), "refs_files": s.get("refs_count", 0),
            "refs_bytes": s.get("refs_bytes", 0), "usage_status": s.get("usage_status"),
            "usage_calls": s.get("usage_calls"), "recommendations": by_skill.get(s.get("name"), []),
        })
    return {
        "agent": sc["agent"], "name": sc["name"], "usage_available": bool(us.get("available")),
        "usage_source": us.get("source"), "window_days": days,
        "summary": {"skills": len(rows), "total_description_chars": total_desc,
                    "total_description_tokens_per_step": round(total_desc / 4),
                    "total_body_chars": total_body,
                    "unused_measured": sum(1 for r in rows if r["usage_status"] == "measured" and r["usage_calls"] == 0)},
        "skills": rows,
    }


def audit_markdown(data: dict) -> str:
    lines = [f"# Skill audit — {data.get('name')} ({data.get('agent')})", "",
             f"Window: {data.get('window_days')} days | usage: "
             f"{'measured' if data.get('usage_available') else 'UNAVAILABLE'} ({data.get('usage_source')})",
             "Summary: " + json.dumps(data.get("summary", {}), ensure_ascii=False), "",
             "| skill | desc chars | desc tok/step | body tok/once | refs | usage | recommendations |",
             "|---|---:|---:|---:|---:|---|---|"]
    for r in data.get("skills", []):
        rec = "; ".join(x.get("action", "?") for x in r.get("recommendations", [])) or "keep"
        usage = f"{r.get('usage_calls')} ({r.get('usage_status')})" if r.get("usage_status") == "measured" else "unavailable"
        lines.append(f"| {r.get('name')} | {r.get('description_chars')} | {r.get('description_tokens_per_step')} | "
                     f"{r.get('body_tokens_once')} | {r.get('refs_files')} | {usage} | {rec} |")
    lines.append("")
    lines.append("No change is applied by audit; use `tokensaver propose` + approval + `apply-plan`.")
    return "\n".join(lines)
