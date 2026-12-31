"""Apply approved plan items only, with backups/archives and rollback."""
from __future__ import annotations

import datetime
import json
import os
import shutil
import tempfile
from typing import Any

from . import config, consent, jsonc, planner

SUPPORTED = {"shorten_description", "quarantine", "set_update_notify"}


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _plan_dir(plan: dict) -> str:
    d = os.path.join(planner.plans_dir(), plan["plan_id"])
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _backup_file(plan: dict, path: str) -> str:
    d = os.path.join(_plan_dir(plan), "backup")
    os.makedirs(d, mode=0o700, exist_ok=True)
    h = __import__("hashlib").sha256(path.encode()).hexdigest()[:12]
    dst = os.path.join(d, f"{h}-{os.path.basename(path)}")
    shutil.copy2(path, dst)
    os.chmod(dst, 0o600)
    return dst


def _atomic_write(path: str, text: str) -> None:
    tmp = path + ".tokensaver.plan.tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _skill_md_from_item(it: dict) -> str:
    p = it.get("path") or ""
    if os.path.isdir(p):
        return os.path.join(p, "SKILL.md")
    return p if p.endswith("SKILL.md") else os.path.join(os.path.dirname(p), "SKILL.md")


def _shorten_description_content(text: str, proposed: str) -> str:
    if not text.startswith("---"):
        raise ValueError("SKILL.md has no frontmatter")
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("SKILL.md frontmatter is unterminated")
    fm = text[3:end]
    body = text[end:]
    lines = fm.splitlines()
    new_lines = []
    replaced = False
    for line in lines:
        if line.lower().startswith("description:"):
            new_lines.append(f"description: {proposed}")
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        lines.insert(0, f"description: {proposed}")
        new_lines = lines
    return "---\n" + "\n".join(new_lines) + "\n---" + body


def _safe_skill_path(scan: dict, path: str) -> bool:
    """Allow edits/quarantine only inside known scan roots/config skills dirs."""
    rp = os.path.realpath(path)
    roots = [config.opencode_config_dir(), config.runtime_dir(),
             os.path.join(config.home(), ".config", "opencode")]
    for it in scan.get("skills", []):
        p = it.get("path")
        if p:
            roots.append(os.path.dirname(os.path.dirname(p)))
    for r in roots:
        try:
            if os.path.commonpath([rp, os.path.realpath(r)]) == os.path.realpath(r):
                return True
        except Exception:
            continue
    return False


def apply_plan(plan_path: str, yes: bool = False) -> dict:
    plan = planner.load_plan(plan_path)
    actionable = consent.actionable_items(plan)
    approved = [it for it in actionable if consent.is_approved(plan, it["id"])]
    unapproved = [it["id"] for it in actionable if not consent.is_approved(plan, it["id"])]
    out: dict[str, Any] = {"plan_id": plan["plan_id"], "dry_run": not yes,
                           "approved": [it["id"] for it in approved], "skipped_unapproved": unapproved,
                           "changes": [], "errors": []}
    if not approved:
        out["errors"].append("no approved actionable items; run approve-plan first")
        return out
    for it in approved:
        if not it.get("applicable"):
            out["errors"].append(f"{it['id']}: adapter is not writable/applicable in this environment")
            continue
        if it["action"] not in SUPPORTED:
            out["errors"].append(f"{it['id']}: action {it['action']} is not auto-applicable (advisory only)")
            continue
        if it["kind"] == "skill":
            sp = _skill_md_from_item(it)
            skill_dir = os.path.dirname(sp)
            if not _safe_skill_path({"skills": []}, skill_dir):
                out["errors"].append(f"{it['id']}: path outside allowed skills roots: {skill_dir}")
                continue
        if not yes:
            out["changes"].append({"item": it["id"], "action": it["action"], "would_apply": True})
            continue
        try:
            if it["action"] == "shorten_description":
                sp = _skill_md_from_item(it)
                with open(sp) as f:
                    old = f.read()
                proposed = (it.get("details") or {}).get("proposed_description") or ""
                if not proposed:
                    raise ValueError("missing proposed_description")
                backup = _backup_file(plan, sp)
                _atomic_write(sp, _shorten_description_content(old, proposed))
                out["changes"].append({"item": it["id"], "action": "shorten_description", "path": sp,
                                       "backup": backup, "applied_at": _now()})
            elif it["action"] == "quarantine":
                sp = _skill_md_from_item(it)
                skill_dir = os.path.dirname(sp)
                qroot = os.path.join(_plan_dir(plan), "quarantine")
                os.makedirs(qroot, mode=0o700, exist_ok=True)
                dst = os.path.join(qroot, os.path.basename(skill_dir))
                if os.path.exists(dst):
                    raise FileExistsError(f"quarantine destination exists: {dst}")
                shutil.move(skill_dir, dst)
                out["changes"].append({"item": it["id"], "action": "quarantine",
                                       "original_path": skill_dir, "quarantine_path": dst,
                                       "applied_at": _now()})
            elif it["action"] == "set_update_notify":
                cfg_path = it.get("path") or config.primary_config_file()
                with open(cfg_path) as f:
                    old = f.read()
                new = jsonc.set_object_key(old, ["update"], "notify")
                jsonc.loads(new)
                backup = _backup_file(plan, cfg_path)
                _atomic_write(cfg_path, new)
                out["changes"].append({"item": it["id"], "action": "set_update_notify", "path": cfg_path,
                                       "backup": backup, "applied_at": _now()})
        except Exception as e:
            out["errors"].append(f"{it['id']}: {type(e).__name__}: {str(e)[:200]}")
    if yes:
        plan.setdefault("applied", []).extend(out["changes"])
        plan["applied_at"] = _now()
        planner.save_plan(plan)
    return out


def rollback_plan(plan_path: str, yes: bool = False) -> dict:
    plan = planner.load_plan(plan_path)
    out: dict[str, Any] = {"plan_id": plan["plan_id"], "dry_run": not yes, "restored": [], "errors": []}
    applied = plan.get("applied") or []
    if not applied:
        out["errors"].append("no applied changes recorded in plan")
        return out
    for ch in reversed(applied):
        if not yes:
            out["restored"].append({"item": ch.get("item"), "would_restore": True, "action": ch.get("action")})
            continue
        try:
            if ch.get("action") == "quarantine":
                src = ch.get("quarantine_path")
                dst = ch.get("original_path")
                if not src or not dst or not os.path.exists(src):
                    raise FileNotFoundError("quarantine archive missing")
                if os.path.exists(dst):
                    raise FileExistsError(f"destination exists: {dst}")
                os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
                shutil.move(src, dst)
                out["restored"].append(ch.get("item"))
            elif ch.get("action") in ("shorten_description", "set_update_notify"):
                backup = ch.get("backup")
                path = ch.get("path")
                if not backup or not path or not os.path.isfile(backup):
                    raise FileNotFoundError("backup file missing")
                _atomic_write(path, open(backup, errors="ignore").read())
                out["restored"].append(ch.get("item"))
        except Exception as e:
            out["errors"].append(f"{ch.get('item')}: {type(e).__name__}: {str(e)[:160]}")
    if yes:
        plan["rolled_back_at"] = _now()
        plan.setdefault("rollback_log", []).append(out)
        planner.save_plan(plan)
    return out
