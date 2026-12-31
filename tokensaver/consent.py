"""Plan display and explicit approval records (no writes to agent config here)."""
from __future__ import annotations

import datetime
import json
import os
from typing import Any

from . import audit, planner

ACTIONABLE = {"quarantine", "shorten_description", "set_update_notify", "remove_mcp", "add_instruction_block", "install_hooks"}


def approve_plan(plan_path: str, items: list[str] | None = None, approve_all: bool = False,
                 by: str = "user", plan: dict | None = None) -> dict:
    p = plan or planner.load_plan(plan_path)
    actionable = [it for it in p["items"] if it.get("action") in ACTIONABLE]
    if approve_all:
        chosen = [it["id"] for it in actionable]
    else:
        wanted = [x.strip() for x in (items or []) if x.strip()]
        known = {it["id"] for it in actionable}
        unknown = [x for x in wanted if x not in known]
        if unknown:
            raise ValueError(f"unknown or non-actionable item ids: {unknown}")
        chosen = wanted
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    for iid in chosen:
        p.setdefault("approvals", {})[iid] = {"approved_at": now, "approved_by": by}
    if plan is None:
        planner.save_plan(p)
    audit.log("approve-plan", plan_id=p.get("plan_id"), items=chosen, approve_all=approve_all, by=by)
    return {"plan_id": p.get("plan_id"), "approved": chosen, "approved_at": now}


def is_approved(plan: dict, item_id: str) -> bool:
    return item_id in (plan.get("approvals") or {})


def actionable_items(plan: dict) -> list[dict]:
    return [it for it in plan.get("items", []) if it.get("action") in ACTIONABLE]


def format_plan(plan: dict) -> str:
    lines = []
    lines.append(f"# AI Agent Token Saver plan {plan.get('plan_id')} ({plan.get('agent')}, tier {plan.get('tier')})")
    lines.append(f"Support: {plan.get('support')} | writable: {plan.get('writable')} | usage: "
                 f"{'measured' if plan.get('usage_available') else 'UNAVAILABLE'} "
                 f"({plan.get('usage_source')}) | window: {plan.get('window_days')}d")
    s = plan.get("summary", {})
    lines.append("Inventory: " + ", ".join(f"{k}={v}" for k, v in s.items() if k != "actions"))
    lines.append("Actions: " + json.dumps(s.get("actions", {}), ensure_ascii=False))
    lines.append("")
    lines.append("| id | action | tier | risk | applicable | evidence | consequence |")
    lines.append("|---|---|---:|---|---|---|---|")
    for it in plan.get("items", []):
        if it.get("action") in ("keep",):
            continue
        ev = it.get("evidence") or {}
        evs = "; ".join(f"{k}={v}" for k, v in ev.items() if k in ("usage_calls", "usage_status", "description_chars",
                                                                   "description_tokens_per_step", "body_tokens_once",
                                                                   "chars", "est_tokens_per_step", "window_days"))
        lines.append(f"| {it.get('id')} | {it.get('action')} | {it.get('tier')} | {it.get('risk')} | "
                     f"{'yes' if it.get('applicable') else 'no'} | {evs} | {str(it.get('consequence',''))[:160]} |")
    lines.append("")
    lines.append("Guardrails: no change is applied without explicit per-item approval; "
                 "quarantines are archived; rollback is available.")
    return "\n".join(lines)
