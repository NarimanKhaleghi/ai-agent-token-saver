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
from typing import Any

from . import config, jsonc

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


def _trash_path(path: str, home: str) -> str | None:
    """Move a removed item into the private guard archive instead of deleting it."""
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


def _slug_name(x: str) -> str:
    import re
    return re.sub(r"[^a-z0-9._-]+", "-", str(x).lower()).strip("-")[:60]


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
        except Exception:
            pass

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
                           "project": item["project"]})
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
