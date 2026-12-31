"""Verify an applied plan without touching the network."""
from __future__ import annotations

import datetime
import json
import os
from typing import Any

from . import config, jsonc, planner


def verify_plan(plan_path: str) -> dict:
    plan = planner.load_plan(plan_path)
    checks: list[dict] = []
    applied = plan.get("applied") or []
    if not applied:
        checks.append({"name": "applied_changes", "ok": True, "detail": "no applied changes (advisory/scan only)"})
    for ch in applied:
        action = ch.get("action")
        iid = ch.get("item")
        if action == "shorten_description":
            path = ch.get("path")
            ok = bool(path and os.path.isfile(path))
            if ok:
                try:
                    txt = open(path, errors="ignore").read()
                    item = next((it for it in plan.get("items", []) if it.get("id") == iid), {})
                    proposed = (item.get("details") or {}).get("proposed_description")
                    ok = bool(proposed) and f"description: {proposed}" in txt
                except OSError:
                    ok = False
            checks.append({"name": iid, "ok": ok, "detail": path})
        elif action == "quarantine":
            src = ch.get("original_path")
            dst = ch.get("quarantine_path")
            ok = bool(dst and os.path.exists(dst) and not os.path.exists(src))
            checks.append({"name": iid, "ok": ok, "detail": {"quarantined": dst, "original_exists": bool(src and os.path.exists(src))}})
        elif action == "add_instruction_block":
            path = ch.get("path")
            ok = False
            if path and os.path.isfile(path):
                try:
                    txt = open(path, errors="ignore").read()
                    ok = "ai-agent-token-saver:start" in txt and "ai-agent-token-saver:end" in txt
                except OSError:
                    ok = False
            checks.append({"name": iid, "ok": ok, "detail": path})
        elif action == "install_hooks":
            path = ch.get("path")
            ok = False
            try:
                if path and os.path.isfile(path):
                    d = jsonc.loads(open(path).read())
                    item = next((it for it in plan.get("items", []) if it.get("id") == iid), {})
                    frag = (item.get("details") or {}).get("hooks") or {}
                    ok = True
                    for ev, groups in frag.items():
                        found_cmds = {h.get("command") for cg in (d.get("hooks", {}).get(ev) or [])
                                      if isinstance(cg, dict) for h in (cg.get("hooks") or []) if isinstance(h, dict)}
                        expected_cmds = {h["command"] for g in groups for h in g.get("hooks", [])}
                        if not expected_cmds.issubset(found_cmds):
                            ok = False
            except Exception:
                ok = False
            checks.append({"name": iid, "ok": ok, "detail": path})
        elif action == "set_update_notify":
            path = ch.get("path")
            ok = False
            if path and os.path.isfile(path):
                try:
                    d = jsonc.loads(open(path).read())
                    ok = d.get("update") == "notify"
                except Exception:
                    ok = False
            checks.append({"name": iid, "ok": ok, "detail": path})
        else:
            checks.append({"name": iid, "ok": True, "detail": "advisory action"})
    # config parse smoke for OpenCode
    try:
        cfg_files = config.opencode_config_files()
        for p in cfg_files:
            jsonc.loads(open(p).read())
        checks.append({"name": "config_parse", "ok": True, "detail": cfg_files})
    except Exception as e:
        checks.append({"name": "config_parse", "ok": False, "detail": str(e)})
    return {"plan_id": plan.get("plan_id"), "ok": all(c["ok"] for c in checks),
            "verified_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "checks": checks}
