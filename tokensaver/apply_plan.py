"""Apply approved plan items only, with backups/archives and rollback."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import tempfile
from typing import Any

from . import audit, backup as backup_mod, config, consent, jsonc, planner

SUPPORTED = {"shorten_description", "quarantine", "set_update_notify", "add_instruction_block", "install_hooks"}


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


def _str_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha(path: str | None) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _safety_copy(plan: dict, path: str) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    d = os.path.join(_plan_dir(plan), "rollback-safety")
    os.makedirs(d, mode=0o700, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S%f")
    dst = os.path.join(d, f"{stamp}-{os.getpid()}-{os.path.basename(path)}")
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
    body = text[end + 4:]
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
    return "---\n" + "\n".join(new_lines) + "\n---\n" + body.lstrip("\n")


def _path_allowed(plan: dict, path: str) -> bool:
    rp = os.path.realpath(path)
    roots = [os.path.realpath(r) for r in (plan.get("safe_roots") or []) if r]
    for r in roots:
        if r == os.sep:
            return True
        try:
            if os.path.commonpath([rp, r]) == r:
                return True
        except ValueError:
            continue
    return False


def _ensure_parents(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, mode=0o700, exist_ok=True)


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
    safety_bdir = None
    if yes:
        pre_targets: list[str] = []
        for it in approved:
            det = it.get("details") or {}
            if it["kind"] == "skill" and it["action"] != "quarantine":
                sp = _skill_md_from_item(it)
                if os.path.isfile(sp):
                    pre_targets.append(sp)
            elif it["action"] in ("add_instruction_block", "install_hooks"):
                t = det.get("target") or it.get("path")
                if t and os.path.isfile(t):
                    pre_targets.append(t)
            elif it["action"] == "set_update_notify" and it.get("path") and os.path.isfile(it["path"]):
                pre_targets.append(it["path"])
        try:
            safety_bdir = backup_mod.create_backup(extra_paths=pre_targets)
        except Exception as e:
            out["errors"].append(f"pre-apply safety backup failed; nothing was applied: {e}")
            audit.log("apply-plan-abort", plan_id=plan["plan_id"], error=str(e))
            return out
        out["safety_backup_dir"] = safety_bdir

    for it in approved:
        if not it.get("applicable"):
            out["errors"].append(f"{it['id']}: adapter is not writable/applicable in this environment")
            continue
        if it["action"] not in SUPPORTED:
            out["errors"].append(f"{it['id']}: action {it['action']} is not auto-applicable (advisory only)")
            continue
        if it["kind"] == "skill":
            sp = _skill_md_from_item(it)
            if not _path_allowed(plan, os.path.dirname(sp)):
                out["errors"].append(f"{it['id']}: path outside approved plan roots: {sp}")
                continue
        elif it["action"] in ("add_instruction_block", "install_hooks"):
            target = (it.get("details") or {}).get("target") or it.get("path")
            if not target or not _path_allowed(plan, target):
                out["errors"].append(f"{it['id']}: target path outside approved plan roots")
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
                                       "backup": backup, "applied_sha256": _file_sha(sp), "applied_at": _now()})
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
            elif it["action"] == "add_instruction_block":
                target = (it.get("details") or {}).get("target") or it.get("path")
                block = (it.get("details") or {}).get("block") or ""
                if not target or "ai-agent-token-saver:start" not in block or "ai-agent-token-saver:end" not in block:
                    raise ValueError("invalid instruction block")
                existed = os.path.isfile(target)
                old = open(target, errors="ignore").read() if existed else ""
                if "ai-agent-token-saver:start" in old:
                    raise ValueError("instruction block already present")
                backup = _backup_file(plan, target) if existed else None
                _ensure_parents(target)
                new = (old.rstrip() + "\n\n" if old.strip() else "") + block + "\n"
                _atomic_write(target, new)
                out["changes"].append({"item": it["id"], "action": "add_instruction_block", "path": target,
                                       "backup": backup, "created": not existed, "applied_sha256": _file_sha(target),
                                       "applied_at": _now()})
            elif it["action"] == "install_hooks":
                target = (it.get("details") or {}).get("target") or it.get("path")
                frag = (it.get("details") or {}).get("hooks") or {}
                if not target or not isinstance(frag, dict) or not frag:
                    raise ValueError("invalid hooks details")
                existed = os.path.isfile(target)
                old = open(target, errors="ignore").read() if existed else "{}"
                data = jsonc.loads(old) or {}
                if not isinstance(data, dict):
                    raise ValueError("hooks settings file is not an object")
                backup = _backup_file(plan, target) if existed else None
                hooks_obj = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
                new_hooks = json.loads(json.dumps(hooks_obj))
                for ev, groups in frag.items():
                    if not isinstance(groups, list) or not groups:
                        continue
                    cur_groups = list(new_hooks.get(ev) or [])
                    for g in groups:
                        cmds = {h.get("command") for h in (g.get("hooks") or []) if isinstance(h, dict)}
                        already = any(cmds & {h.get("command") for h in (cg.get("hooks") or []) if isinstance(h, dict)}
                                      for cg in cur_groups if isinstance(cg, dict))
                        if not already and g not in cur_groups:
                            cur_groups.append(g)
                    new_hooks[ev] = cur_groups
                new_text = jsonc.set_object_key(old, ["hooks"], new_hooks)
                parsed = jsonc.loads(new_text)
                for ev in frag:
                    found_cmds = {h.get("command") for cg in (parsed.get("hooks", {}).get(ev) or [])
                                  if isinstance(cg, dict) for h in (cg.get("hooks") or []) if isinstance(h, dict)}
                    expected_cmds = {h["command"] for g in frag[ev] for h in g["hooks"]}
                    if not expected_cmds.issubset(found_cmds):
                        raise ValueError(f"hook verification failed for {ev} before write")
                _ensure_parents(target)
                _atomic_write(target, new_text)
                out["changes"].append({"item": it["id"], "action": "install_hooks", "path": target,
                                       "backup": backup, "created": not existed, "events": list(frag.keys()),
                                       "applied_sha256": _file_sha(target), "applied_at": _now()})
            elif it["action"] == "set_update_notify":
                cfg_path = it.get("path") or config.primary_config_file()
                with open(cfg_path) as f:
                    old = f.read()
                new = jsonc.set_object_key(old, ["update"], "notify")
                jsonc.loads(new)
                backup = _backup_file(plan, cfg_path)
                _atomic_write(cfg_path, new)
                out["changes"].append({"item": it["id"], "action": "set_update_notify", "path": cfg_path,
                                       "backup": backup, "applied_sha256": _file_sha(cfg_path), "applied_at": _now()})
        except Exception as e:
            out["errors"].append(f"{it['id']}: {type(e).__name__}: {str(e)[:200]}")
    if yes:
        plan.setdefault("applied", []).extend(out["changes"])
        plan["applied_at"] = _now()
        if safety_bdir:
            plan.setdefault("apply_safety_backups", []).append(safety_bdir)
        planner.save_plan(plan)
        audit.log("apply-plan", plan_id=plan["plan_id"], applied=len(out["changes"]),
                  errors=len(out["errors"]), safety_backup=safety_bdir)
    return out


def rollback_plan(plan_path: str, yes: bool = False, force: bool = False) -> dict:
    """Rollback applied items without ever losing post-apply user edits.

    - Dry-run unless yes=True.
    - Before overwriting/removing any file during an actual rollback, the current
      version is copied into rollback-safety/ (recoverable even with force=True).
    - If the file changed since apply and force=False, it is left untouched and
      reported under needs_confirmation.
    - Successfully rolled-back items are marked in plan["applied"] so re-running
      rollback is idempotent.
    """
    plan = planner.load_plan(plan_path)
    out: dict[str, Any] = {"plan_id": plan["plan_id"], "dry_run": not yes, "restored": [], "errors": [],
                           "needs_confirmation": []}
    applied_all = plan.get("applied") or []
    pending = [ch for ch in applied_all if not ch.get("rolled_back")]
    if not applied_all:
        out["errors"].append("no applied changes recorded in plan")
        return out
    if not pending:
        out["note"] = "all applied items were already rolled back (nothing to do)"
        return out

    file_actions = ("shorten_description", "add_instruction_block", "install_hooks", "set_update_notify")
    for ch in reversed(pending):
        action = ch.get("action")
        if not yes:
            entry: dict[str, Any] = {"item": ch.get("item"), "would_restore": True, "action": action}
            if action in file_actions:
                cur = _file_sha(ch.get("path"))
                ap_sha = ch.get("applied_sha256")
                entry["drift"] = bool(ap_sha and cur and cur != ap_sha)
            out["restored"].append(entry)
            continue
        try:
            if action == "quarantine":
                src = ch.get("quarantine_path")
                dst = ch.get("original_path")
                if not src or not dst or not os.path.exists(src):
                    raise FileNotFoundError("quarantine archive missing")
                if os.path.exists(dst):
                    raise FileExistsError(f"destination exists (left untouched): {dst}")
                os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
                shutil.move(src, dst)
                ch["rolled_back"] = True
                out["restored"].append(ch.get("item"))
                out.setdefault("restore_details", []).append({"item": ch.get("item"), "action": action, "restored_to": dst})
            elif action in file_actions:
                path = ch.get("path")
                ap_sha = ch.get("applied_sha256")
                cur_sha = _file_sha(path)
                drift = bool(ap_sha and cur_sha and cur_sha != ap_sha)
                if drift and not force:
                    out["needs_confirmation"].append({
                        "item": ch.get("item"), "path": path,
                        "reason": "file modified after apply; left untouched. Review, then rerun with --yes --force to restore (a safety copy is saved before overwriting).",
                    })
                    out["errors"].append(f"{ch.get('item')}: file modified after apply; refused overwrite without --force")
                    continue
                # Always preserve current version in rollback-safety before writing/removing.
                sc = _safety_copy(plan, path) if path else None
                if ch.get("created") and action in ("add_instruction_block", "install_hooks"):
                    if not path or not os.path.isfile(path):
                        # already absent: treat as rolled back, keep record
                        ch["rolled_back"] = True
                        out["restored"].append(ch.get("item"))
                        continue
                    os.remove(path)
                else:
                    bak = ch.get("backup")
                    if not bak or not path or not os.path.isfile(bak):
                        raise FileNotFoundError("backup file missing")
                    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
                    _atomic_write(path, open(bak, errors="ignore").read())
                ch["rolled_back"] = True
                out["restored"].append(ch.get("item"))
                out.setdefault("restore_details", []).append({
                    "item": ch.get("item"), "path": path, "safety_copy": sc, "overwrote_post_apply_drift": drift,
                })
            else:
                ch["rolled_back"] = True
        except Exception as e:
            out["errors"].append(f"{ch.get('item')}: {type(e).__name__}: {str(e)[:160]}")
    if yes:
        plan["rolled_back_at"] = _now()
        plan.setdefault("rollback_log", []).append({"restored": len(out["restored"]), "errors": list(out["errors"]),
                                                    "force": force, "at": _now()})
        planner.save_plan(plan)
        audit.log("rollback-plan", plan_id=plan["plan_id"], restored=len(out["restored"]),
                  errors=len(out["errors"]), force=force)
    return out
