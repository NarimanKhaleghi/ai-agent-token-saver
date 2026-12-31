"""Tombstone guard: removed/lightened items must not silently come back.

A small private tombstone file lists what the owner asked to remove.  The guard
checks OpenCode's global config and a few paths and removes any such item that
reappears (typically because some auto-sync/update helper restored an old
backup).  It only touches items named in the tombstone file; new user edits and
new additions are left alone.  Explicit restoration is a manual action (see
`--list-tombstones` or the user's request), never automatic.

Safety rules:
- Never delete a whole shared directory (e.g. ~/.agents/skills) when only some
  tombstoned entries reappear.  Remove only matching entries and leave any new
  user-created skills untouched.
- Never normalise a non-empty MCP container.  Missing `servers` is recreated as
  an empty object (so legacy auto-sync helpers do not restore removed servers),
  but newly added user servers are preserved.
- Before mutating config or moving a file, copy it to a private guard backup
  directory (mode 0700 / files 0600) inside the tokensaver data dir.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
from typing import Any

from . import audit, config, jsonc

FALLBACK_MODEL_DEFAULT = "opencode-go/kimi-k3.2-flash"


def tombstone_path() -> str:
    return os.path.join(config.data_dir(), "tombstones.json")


def load_tombstones() -> dict:
    p = tombstone_path()
    if not os.path.isfile(p):
        return {"version": 1, "removed_mcp_servers": [], "removed_providers": [], "removed_skill_ids": [], "removed_paths": []}
    with open(p) as f:
        return json.load(f)


def _sha256_file(p: str) -> str | None:
    try:
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%dT%H%M%S")


def _log(action: str, detail: str) -> None:
    try:
        d = os.path.join(config.data_dir(), "logs")
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        p = os.path.join(d, "guard.log")
        with open(p, "a") as f:
            f.write(json.dumps({"ts": _now(), "action": action, "detail": detail}, ensure_ascii=False) + "\n")
        os.chmod(p, 0o600)
    except OSError:
        pass


def _guard_archive_root() -> str:
    root = os.path.join(config.data_dir(), "guard-archive")
    os.makedirs(root, mode=0o700, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _backup_file(path: str, tag: str) -> str | None:
    """Copy a file into a private per-run backup directory before mutation."""
    try:
        if not os.path.isfile(path):
            return None
        root = os.path.join(_guard_archive_root(), f"{_stamp()}-{tag}")
        os.makedirs(root, mode=0o700, exist_ok=True)
        os.chmod(root, 0o700)
        dst = os.path.join(root, os.path.basename(path))
        shutil.copy2(path, dst)
        os.chmod(dst, 0o600)
        return dst
    except OSError:
        return None


def _hash_path(path: str) -> str:
    h = hashlib.sha256()
    if os.path.islink(path):
        return hashlib.sha256(("link:" + os.readlink(path)).encode()).hexdigest()
    if os.path.isfile(path):
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    entries = []
    for dp, dn, fn in os.walk(path, followlinks=False):
        dn[:] = sorted(d for d in dn if not os.path.islink(os.path.join(dp, d)))
        for n in sorted(fn):
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, path)
            if os.path.islink(p):
                entries.append((rel + "->" + os.readlink(p), "link"))
            else:
                try:
                    with open(p, "rb") as f:
                        data = f.read()
                    entries.append((rel, hashlib.sha256(data).hexdigest()))
                except OSError:
                    pass
    for k, v in sorted(entries, key=lambda x: x[0]):
        h.update((k + "\0" + v + "\n").encode())
    return h.hexdigest()


def _moves_log() -> str:
    return os.path.join(_guard_archive_root(), "moves.jsonl")


def _append_move(rec: dict) -> None:
    try:
        lp = _moves_log()
        with open(lp, "a") as f:
            f.write(json.dumps({"ts": _now(), **rec}, ensure_ascii=False) + "\n")
        os.chmod(lp, 0o600)
    except OSError:
        pass


def _trash_path(path: str, home: str) -> str | None:
    """Move a removed item into the private guard archive instead of deleting it."""
    h = _hash_path(path) if os.path.lexists(path) else None
    try:
        root = os.path.join(_guard_archive_root(), f"{_stamp()}-items")
        os.makedirs(root, mode=0o700, exist_ok=True)
        os.chmod(root, 0o700)
        try:
            rel = os.path.relpath(path, home)
        except ValueError:
            rel = path.lstrip("/")
        dst = os.path.join(root, rel)
        os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
        if os.path.lexists(dst):
            base = dst
            n = 1
            while os.path.lexists(dst):
                dst = f"{base}.{n}"
                n += 1
        shutil.move(path, dst)
        _append_move({"status": "archived", "original_path": os.path.abspath(path),
                      "archived_path": os.path.abspath(dst), "sha256": h})
        audit.log("guard-archive", original_path=os.path.abspath(path), archived_path=os.path.abspath(dst))
        return dst
    except OSError as e:
        _log("error", f"could not archive {path}: {e}")
        return None


def _remove_entry(path: str, home: str, kind: str, enforce: bool) -> None:
    if not enforce:
        return
    moved = _trash_path(path, home)
    if moved:
        _log(kind, f"{path} -> {moved}")


def _is_hub_link(p: str) -> bool:
    try:
        if not os.path.islink(p):
            return False
        target = os.path.realpath(os.path.join(os.path.dirname(p), os.readlink(p)))
        hub = os.path.realpath(os.path.join(config.home(), ".agents", "skills-hub"))
        return os.path.commonpath([target, hub]) == hub
    except Exception:
        return False


def list_archive() -> list[dict]:
    """Active (not-yet-restored) archived items, newest last."""
    lp = _moves_log()
    records: list[dict] = []
    if os.path.isfile(lp):
        with open(lp, errors="ignore") as f:
            for line in f:
                try:
                    records.append(json.loads(line))
                except Exception:
                    continue
    restored_srcs = {r.get("archived_from") for r in records if r.get("status") == "restored"}
    return [r for r in records if r.get("status") == "archived"
            and r.get("archived_path") not in restored_srcs
            and os.path.lexists(r.get("archived_path") or "")]


def restore_archive(identifier: str, dest: str | None = None, yes: bool = False) -> dict:
    """Restore an archived item by original path or archived path.

    Never overwrites an existing destination. Verifies archive checksum and
    path containment before restoring. Dry-run unless yes=True.
    """
    id_abs = os.path.abspath(os.path.expanduser(identifier))
    candidates = [r for r in reversed(list_archive())
                  if os.path.abspath(r.get("original_path") or "") == id_abs
                  or os.path.abspath(r.get("archived_path") or "") == id_abs]
    if not candidates:
        return {"ok": False, "error": "no active archived item matches identifier", "identifier": identifier}
    rec = candidates[0]
    archived = rec["archived_path"]
    target = os.path.abspath(os.path.expanduser(dest or rec["original_path"]))
    root_real = os.path.realpath(_guard_archive_root())
    src_real = os.path.realpath(archived)
    if src_real != root_real and not src_real.startswith(root_real + os.sep):
        return {"ok": False, "error": "archive path outside guard-archive root; refusing"}
    cur_hash = _hash_path(archived)
    if rec.get("sha256") and cur_hash != rec["sha256"]:
        return {"ok": False, "error": "archive checksum mismatch; refusing unverified archive"}
    if os.path.lexists(target):
        return {"ok": False, "error": "destination already exists; refusing to overwrite user data",
                "target": target, "archived_path": archived}
    if not yes:
        return {"ok": True, "dry_run": True, "would_restore": {"from": archived, "to": target, "sha256": cur_hash}}
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    shutil.move(archived, target)
    _append_move({"status": "restored", "archived_from": archived, "restored_to": target,
                  "original_record_sha256": rec.get("sha256")})
    _log("restore-archive", f"{archived} -> {target}")
    audit.log("guard-restore", restored_from=archived, restored_to=target)
    return {"ok": True, "dry_run": False, "restored_from": archived, "restored_to": target}


def unit_paths() -> tuple[str, str]:
    udir = os.path.join(os.path.expanduser("~"), ".config", "systemd", "user")
    return os.path.join(udir, "tokensaver-guard.service"), os.path.join(udir, "tokensaver-guard.timer")


def _timer_unit_text(interval_minutes: int = 2) -> tuple[str, str]:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bin_path = os.path.join(repo_root, "bin", "tokensaver")
    if os.path.isfile(bin_path) and os.access(bin_path, os.X_OK):
        exec_start = f"{bin_path} guard --enforce"
    else:
        exec_start = f"{sys.executable} -m tokensaver guard --enforce"
    minutes = max(1, int(interval_minutes or 2))
    service = (
        "[Unit]\n"
        "Description=AI Agent Token Saver admission and tombstone guard\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={repo_root}\n"
        f"ExecStart={exec_start}\n"
    )
    timer = (
        "[Unit]\n"
        f"Description=Run AI Agent Token Saver guard every {minutes} minutes\n\n"
        "[Timer]\n"
        "OnBootSec=1min\n"
        f"OnUnitActiveSec={minutes}min\n"
        "AccuracySec=15s\n"
        "Unit=tokensaver-guard.service\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


def sync_timer(yes: bool = False, interval_minutes: int = 2) -> dict:
    """Install/reconcile the systemd user timer; journal keeps stdout audit logs."""
    s_path, t_path = unit_paths()
    service, timer = _timer_unit_text(interval_minutes)
    out = {"status": "dry-run" if not yes else "applied", "service": s_path, "timer": t_path,
           "interval_minutes": max(1, int(interval_minutes or 2)), "systemd_ok": False, "detail": ""}
    if not yes:
        return out
    udir = os.path.dirname(s_path)
    os.makedirs(udir, mode=0o700, exist_ok=True)
    for p, content in ((s_path, service), (t_path, timer)):
        tmp = p + ".tokensaver.tmp"
        with open(tmp, "w") as f:
            f.write(content)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    try:
        cmds = [["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "tokensaver-guard.timer"],
                ["systemctl", "--user", "restart", "tokensaver-guard.timer"]]
        for c in cmds:
            r = subprocess.run(c, capture_output=True, text=True, timeout=15)
            if r.returncode != 0:
                out["detail"] = (r.stderr or r.stdout or "systemctl failed").strip()
                return out
        out["systemd_ok"] = True
        out["detail"] = "enabled and restarted"
    except Exception as e:
        out["detail"] = str(e)
    return out


def guard(enforce: bool = False, home: str | None = None) -> dict:
    home = os.path.abspath(home or config.home())
    tb = load_tombstones()
    report: list[dict] = []
    removed_skills = set(tb.get("removed_skill_ids", []))

    # --- opencode.json(c) -------------------------------------------------
    for cfg_file in config.opencode_config_files():
        file_report: list[dict] = []
        try:
            text = open(cfg_file).read()
            jsonc.loads(text)
        except Exception:
            continue
        changed = False

        for prov in tb.get("removed_providers", []):
            if "providers" in jsonc.loads(text) and isinstance(jsonc.loads(text)["providers"], dict) and prov in jsonc.loads(text)["providers"]:
                if len(jsonc.loads(text)["providers"]) == 1:
                    text = jsonc.remove_object_key(text, ["providers"])
                else:
                    text = jsonc.remove_object_key(text, ["providers", prov])
                changed = True
                file_report.append({"type": "removed-provider", "path": cfg_file, "id": prov})

        d0 = jsonc.loads(text)
        m = d0.get("model")
        if isinstance(m, str) and any(m.startswith(p + "/") for p in tb.get("removed_providers", [])):
            fallback = tb.get("fallback_model") or FALLBACK_MODEL_DEFAULT
            text = jsonc.set_object_key(text, ["model"], fallback)
            changed = True
            file_report.append({"type": "replaced-model", "path": cfg_file, "old": m, "new": fallback})

        removed_servers = tb.get("removed_mcp_servers", [])
        if removed_servers:
            for srv in removed_servers:
                try:
                    if jsonc.find(text, "mcp", "servers", srv) is not jsonc._MISSING:
                        text = jsonc.remove_object_key(text, ["mcp", "servers", srv])
                        changed = True
                        file_report.append({"type": "removed-mcp", "path": cfg_file, "id": srv})
                except jsonc.JSONCError:
                    pass
            # Recreate only a missing container/servers object.  Never wipe
            # newly added user servers or other mcp keys.
            try:
                cur = jsonc.find(text, "mcp")
                if cur is jsonc._MISSING:
                    text = jsonc.set_object_key(text, ["mcp"], {"servers": {}})
                    changed = True
                    file_report.append({"type": "created-empty-mcp-container", "path": cfg_file})
                elif isinstance(cur, dict):
                    if "servers" not in cur:
                        text = jsonc.set_object_key(text, ["mcp", "servers"], {})
                        changed = True
                        file_report.append({"type": "created-empty-mcp-servers", "path": cfg_file})
            except jsonc.JSONCError:
                pass

        # Capability Admission Gate allowlist: if policies were enabled (or the
        # registry has capabilities), keep the generated allowlist in sync.
        try:
            from . import admission
            reg = admission.load_registry()
            dpol = jsonc.loads(text)
            gate_enabled = bool(reg.get("capabilities")) or "policies" in dpol
            if gate_enabled:
                desired = admission.policy_list(reg)
                if dpol.get("policies") != desired:
                    text = jsonc.set_object_key(text, ["policies"], desired)
                    changed = True
                    file_report.append({"type": "admission-policy-sync", "path": cfg_file, "policies": len(desired)})
        except Exception as e:
            _log("admission-policy-sync-error", str(e))

        if changed:
            jsonc.loads(text)
            if enforce:
                _backup_file(cfg_file, "config")
                tmp = cfg_file + ".tokensaver.tmp"
                with open(tmp, "w") as f:
                    f.write(text)
                os.chmod(tmp, 0o600)
                os.replace(tmp, cfg_file)
                _log("config-guard", json.dumps(file_report, ensure_ascii=False))
            report.extend(file_report)

    # --- old skill IDs (removed symlinks/real dirs) -----------------------
    if removed_skills:
        sdir = os.path.join(config.opencode_config_dir(), "skills")
        if os.path.isdir(sdir):
            for name in sorted(os.listdir(sdir)):
                if name not in removed_skills:
                    continue
                p = os.path.join(sdir, name)
                report.append({"type": "removed-skill", "path": p, "id": name})
                _remove_entry(p, home, "removed-skill", enforce)

    # --- tombstoned paths that must not exist -----------------------------
    for rel in tb.get("removed_paths", []):
        p = os.path.join(home, rel)
        if not os.path.lexists(p):
            continue
        if rel == ".agents/skills" and os.path.isdir(p) and not os.path.islink(p):
            # Shared discovery directory: remove only tombstoned skills and
            # old hub symlinks; preserve newly created user skills.
            for name in sorted(os.listdir(p)):
                ep = os.path.join(p, name)
                if name in removed_skills or _is_hub_link(ep):
                    report.append({"type": "removed-skill-entry", "path": ep})
                    _remove_entry(ep, home, "removed-skill-entry", enforce)
            try:
                if not os.listdir(p):
                    report.append({"type": "removed-empty-path", "path": p})
                    if enforce:
                        os.rmdir(p)
                        _log("removed-empty-path", p)
            except OSError:
                pass
            continue
        report.append({"type": "removed-path", "path": p})
        _remove_entry(p, home, "removed-path", enforce)

    # --- unapproved project skills in registered/OpenCode-known projects ---
    try:
        from . import admission as _adm
        for item in _adm.unapproved_project_skills():
            report.append({"type": "unapproved-project-skill", "path": item["path"],
                           "project": item["project"], "reason": item.get("reason")})
            _remove_entry(item["path"], home, "unapproved-project-skill", enforce)
    except Exception:
        pass

    # --- stale AGENTS.md fingerprint guard --------------------------------
    stale = tb.get("stale_agents_md_sha256")
    clean_src = tb.get("clean_agents_md")
    if stale and clean_src and os.path.isfile(os.path.join(home, clean_src)):
        dst = os.path.join(config.opencode_config_dir(), "AGENTS.md")
        if _sha256_file(dst) == stale:
            report.append({"type": "restored-clean-AGENTS.md", "path": dst})
            if enforce:
                try:
                    _backup_file(dst, "agents")
                    shutil.copyfile(os.path.join(home, clean_src), dst)
                    os.chmod(dst, 0o600)
                    _log("restored-clean-AGENTS.md", dst)
                except OSError as e:
                    _log("error", f"{dst}: {e}")

    return {"enforced": enforce, "tombstones": {k: tb.get(k) for k in ("removed_mcp_servers", "removed_providers", "removed_skill_ids", "removed_paths")}, "actions": report}
