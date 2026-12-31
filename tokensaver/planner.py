"""Turn a read-only scan + usage into a consent-gated, evidence-backed plan."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from typing import Any

from . import adapters, config, usage as usage_mod


def _shorten(text: str, limit: int = 180) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    # Prefer a complete first sentence if it fits reasonably
    first = re.split(r"(?<=[.!?])\s+", text)[0]
    if 40 <= len(first) <= limit + 20:
        return first[:limit].rstrip()
    words = text.split()
    out: list[str] = []
    for w in words:
        if len(" ".join(out + [w])) > limit:
            break
        out.append(w)
    return (" ".join(out) or text[:limit]).rstrip(" ,;") + "…"


CONCISE_BLOCK = """<!-- ai-agent-token-saver:start -->
## Token discipline (managed by AI Agent Token Saver)
- Answer directly: no preamble, no restating the request, no closing recap; keep progress notes to one short line between tool calls.
- Never omit exact code, paths, line numbers, errors, test results, security warnings or required decisions.
- Prefer the smallest correct patch; reuse existing/stdlib/native code; keep validation, permissions, error handling and tests intact.
- Locate before reading (grep/rg then ranged reads); batch independent tool calls; never dump whole large files/logs.
- Add/change skills, MCP or plugin configs only through an approved admission gate; never create/edit/read unapproved skill files directly via shell; never paste secrets or private data into free/public models.
<!-- ai-agent-token-saver:end -->"""


def _instruction_target(scan: dict) -> str | None:
    if scan.get("agent") == "opencode":
        return None
    home = scan.get("home") or os.path.expanduser("~")
    agent = scan.get("agent")
    roots = scan.get("roots") or []
    if agent == "claude-code":
        return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"), "CLAUDE.md")
    if agent == "codex":
        return os.path.join(os.environ.get("CODEX_HOME") or os.path.join(home, ".codex"), "AGENTS.md")
    root = roots[0] if roots else (scan.get("scanned_root") or home)
    return os.path.join(root, "AGENTS.md")


def _item(scan: dict, **kw: Any) -> dict:
    applicable_override = kw.pop("applicable", None)
    supported = bool(kw.get("supported", False))
    applicable = supported if applicable_override is None else bool(applicable_override)
    base = {
        "id": kw["id"], "kind": kw["kind"], "action": kw["action"], "name": kw.get("name"),
        "path": kw.get("path"), "tier": kw.get("tier", 2), "risk": kw.get("risk", "low"),
        "reversible": True, "requires_user_approval": True,
        "applicable": applicable,
        "supported": supported,
        "evidence": kw.get("evidence", {}), "estimated_savings": kw.get("estimated_savings", {}),
        "consequence": kw.get("consequence", ""), "reason": kw.get("reason", ""),
        "details": kw.get("details", {}),
    }
    return base


def build_plan(scan: dict, usage: dict, tier: int = 2, days: int = 14, include_quarantine: bool = False) -> dict:
    items: list[dict] = []
    writable = bool(scan.get("writable"))
    measured = bool(usage.get("available"))
    for s in scan.get("skills", []):
        sid = s.get("id")
        base_id = f"skill:{sid}"
        calls = s.get("usage_calls")
        desc_chars = int(s.get("desc_chars") or 0)
        body_tokens = int(s.get("body_est_tokens_once") or 0)
        refs_bytes = int(s.get("refs_bytes") or 0)
        ev = {"description_chars": desc_chars, "description_tokens_per_step": s.get("description_est_tokens_per_step", 0),
              "body_tokens_once": body_tokens, "refs_files": s.get("refs_count", 0), "refs_bytes": refs_bytes,
              "usage_status": s.get("usage_status"), "usage_calls": calls, "window_days": days,
              "path": s.get("path")}
        if measured and calls == 0:
            if include_quarantine:
                items.append(_item(scan, id=f"{base_id}:quarantine", kind="skill", action="quarantine", name=sid,
                                   path=s.get("path"), tier=2, risk="medium", supported=True, evidence=ev,
                                   estimated_savings={"tokens_per_step": s.get("description_est_tokens_per_step", 0)},
                                   consequence="Skill is moved to a local quarantine archive and is no longer discovered by the agent; restore is possible with rollback-plan.",
                                   reason=f"No skill loads recorded in the last {days} days (explicit quarantine mode)."))
            else:
                items.append(_item(scan, id=f"{base_id}:review-unused", kind="skill", action="review_unused", name=sid,
                                   path=s.get("path"), tier=2, risk="medium", supported=False, evidence=ev,
                                   estimated_savings={"tokens_per_step": s.get("description_est_tokens_per_step", 0)},
                                   consequence="Advisory only: no file is changed. Review whether this skill is still needed; it can be quarantined only by an explicit follow-up decision.",
                                   reason=f"No skill loads recorded in the last {days} days; flagged for human review, not auto-removed."))
        elif desc_chars > 200:
            proposed = _shorten(s.get("description") or "")
            items.append(_item(scan, id=f"{base_id}:shorten-description", kind="skill", action="shorten_description",
                               name=sid, path=s.get("path"), tier=2, risk="low", supported=True, evidence=ev,
                               estimated_savings={"tokens_per_step": max(0, round((desc_chars - len(proposed)) / 4))},
                               consequence="Only the SKILL.md frontmatter description is shortened; the body is unchanged. Trigger words must be verified after approval.",
                               reason="Description is advertised on every model step; >200 chars is high recurring overhead.",
                               details={"current_description": s.get("description"), "proposed_description": proposed}))
        elif body_tokens > 1500 or refs_bytes > 100000:
            items.append(_item(scan, id=f"{base_id}:trim-body-advice", kind="skill", action="advice", name=sid,
                               path=s.get("path"), tier=2, risk="medium", supported=False, evidence=ev,
                               consequence="Manual review: move long reference material to on-demand files; body is never auto-trimmed to avoid quality loss.",
                               reason="Large loaded body/references increase context after invocation."))
        if desc_chars or body_tokens:
            items.append(_item(scan, id=f"{base_id}:info", kind="skill", action="keep", name=sid, path=s.get("path"),
                               tier=0, risk="none", supported=False, evidence=ev,
                               consequence="No change; reported for transparency.",
                               reason="Inventory/footprint evidence."))
    for m in scan.get("mcp", []):
        name = m.get("name")
        calls = m.get("usage_calls")
        ev = {"type": m.get("type"), "disabled": m.get("disabled"), "usage_status": m.get("usage_status"),
              "usage_calls": calls, "window_days": days, "source": m.get("source")}
        if measured and calls == 0 and not m.get("disabled"):
            items.append(_item(scan, id=f"mcp:{name}:quarantine", kind="mcp", action="quarantine", name=name,
                               path=m.get("source"), tier=2, risk="high", supported=False,
                               evidence=ev, consequence="MCP server would be removed from config and archived; its tools become unavailable until rollback. Requires explicit approval and manual verification of tool schema footprint.",
                               reason=f"No MCP tool calls recorded in the last {days} days (conservative: confirm before removing)."))
        items.append(_item(scan, id=f"mcp:{name}:info", kind="mcp", action="keep", name=name, path=m.get("source"),
                           tier=0, risk="none", supported=False, evidence=ev, consequence="No change.",
                           reason="MCP server reported for transparency."))
    for ins in scan.get("instructions", []):
        chars = int(ins.get("chars") or 0)
        ev = {"chars": chars, "est_tokens_per_step": ins.get("est_tokens_per_step", 0), "path": ins.get("path")}
        if chars > 6000:
            items.append(_item(scan, id=f"instruction:{ins.get('id')}:trim-advice", kind="instruction", action="advice",
                               name=ins.get("id"), path=ins.get("path"), tier=2, risk="medium", supported=False,
                               evidence=ev, consequence="Instructions are sent on every request; manual editing is suggested, never automatic.",
                               reason="Instruction file is large (>6000 chars)."))
        items.append(_item(scan, id=f"instruction:{ins.get('id')}:info", kind="instruction", action="keep",
                           name=ins.get("id"), path=ins.get("path"), tier=0, risk="none", supported=False,
                           evidence=ev, consequence="No change.", reason="Instruction file reported for transparency."))
    for p in scan.get("plugins", []):
        items.append(_item(scan, id=f"plugin:{os.path.basename(str(p.get('name')))}:info", kind="plugin", action="keep",
                           name=p.get("name"), path=p.get("path"), tier=0, risk="none", supported=False,
                           evidence={"scope": p.get("scope"), "source": p.get("source")},
                           consequence="No change.", reason="Plugin reported; not modified without measured footprint and review."))
    settings = scan.get("settings") or {}
    if settings.get("update") not in (None, "notify", "disable"):
        items.append(_item(scan, id="setting:update:notify", kind="setting", action="set_update_notify", name="update",
                           path=(scan.get("config_files") or [None])[-1], tier=1, risk="low", supported=writable,
                           evidence={"current": settings.get("update")},
                           consequence="Changes OpenCode update policy to notify instead of silently upgrading; backup is created first.",
                           reason="Prevents surprise upgrades from changing prompt/tool behavior."))
    if scan.get("agent") != "opencode":
        target = _instruction_target(scan)
        if target:
            current = ""
            try:
                if os.path.isfile(target):
                    current = open(target, errors="ignore").read()
            except OSError:
                pass
            if "ai-agent-token-saver:start" not in current:
                items.append(_item(scan, id="instruction:add-concise-block", kind="instruction",
                                   action="add_instruction_block", name="concise-block", path=target, tier=1,
                                   risk="low", supported=True, evidence={"target": target, "exists": os.path.isfile(target),
                                                                           "current_chars": len(current)},
                                   consequence="A small marked block of concise/minimal-code rules is appended to the instruction file (backup created; rollback restores). Existing instructions are preserved.",
                                   reason="Agent has no managed concise-rule block yet; output/reasoning overhead can be reduced.",
                                   details={"block": CONCISE_BLOCK, "target": target}))
    # Keep only items at or below requested tier (info tier 0 always included)
    selected = [it for it in items if int(it.get("tier", 0)) <= int(tier)]
    counts: dict[str, int] = {}
    for it in selected:
        counts[it["action"]] = counts.get(it["action"], 0) + 1
    plan: dict[str, Any] = {
        "version": 1,
        "plan_id": None,
        "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "agent": scan.get("agent"), "agent_name": scan.get("name"), "support": scan.get("support"),
        "writable": writable, "tier": int(tier), "window_days": int(days),
        "usage_available": measured, "usage_source": usage.get("source"),
        "summary": {"skills": len(scan.get("skills", [])), "mcp": len(scan.get("mcp", [])),
                    "instructions": len(scan.get("instructions", [])), "plugins": len(scan.get("plugins", [])),
                    "agents": len(scan.get("agents", [])), "commands": len(scan.get("commands", [])),
                    "actions": counts},
        "items": selected,
        "safe_roots": sorted({os.path.realpath(x) for x in (list(scan.get("roots") or []) + [scan.get("scanned_root"), scan.get("home")]) if x}),
        "approvals": {},
        "guardrails": [
            "No change is applied without explicit approval of each item.",
            "Removals/quarantines are reversible and archived; original files are backed up.",
            "unknown usage is never treated as unused; credential files are never read.",
            "Non-writable adapters produce advisory-only plans.",
        ],
    }
    canonical = json.dumps({k: plan[k] for k in ("agent", "tier", "items", "safe_roots")}, sort_keys=True, ensure_ascii=False).encode()
    plan["plan_id"] = hashlib.sha256(canonical).hexdigest()[:16]
    plan["plan_sha256"] = hashlib.sha256(canonical).hexdigest()
    return plan


def scan_and_plan(agent: str = "auto", home: str | None = None, root: str | None = None,
                  tier: int = 2, days: int = 14, include_quarantine: bool = False) -> tuple[dict, dict, dict]:
    sc = adapters.scan(agent=agent, home=home, root=root)
    us = usage_mod.collect(sc["agent"], sc, days=days)
    usage_mod.enrich(sc, us)
    plan = build_plan(sc, us, tier=tier, days=days, include_quarantine=include_quarantine)
    return sc, us, plan


def plans_dir() -> str:
    d = os.path.join(config.data_dir(), "plans")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def save_plan(plan: dict) -> str:
    d = os.path.join(plans_dir(), plan["plan_id"])
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "plan.json")
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(plan, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return p


def load_plan(path: str) -> dict:
    with open(path) as f:
        d = json.load(f)
    if not isinstance(d, dict) or "items" not in d or "plan_sha256" not in d:
        raise ValueError("invalid plan file")
    canonical = json.dumps({k: d.get(k) for k in ("agent", "tier", "items", "safe_roots")}, sort_keys=True, ensure_ascii=False).encode()
    if hashlib.sha256(canonical).hexdigest() != d["plan_sha256"]:
        raise ValueError("plan integrity check failed (items were modified after creation)")
    return d
