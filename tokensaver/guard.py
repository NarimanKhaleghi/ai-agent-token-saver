"""Tombstone guard: removed/lightened items must not silently come back.

A small private tombstone file lists what the owner asked to remove.  The guard
checks OpenCode's global config and a few paths and removes any such item that
reappears (typically because some auto-sync/update helper restored an old
backup).  It only touches items named in the tombstone file; new user edits and
new additions are left alone.  Explicit restoration is a manual action (see
`--list-tombstones` or the user's request), never automatic.
"""
from __future__ import annotations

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
        return hashlib.sha256(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


def _log(action: str, detail: str) -> None:
    try:
        d = os.path.join(config.data_dir(), "logs")
        os.makedirs(d, mode=0o700, exist_ok=True)
        with open(os.path.join(d, "guard.log"), "a") as f:
            import datetime
            f.write(json.dumps({"ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                "action": action, "detail": detail}, ensure_ascii=False) + "\n")
        os.chmod(os.path.join(d, "guard.log"), 0o600)
    except OSError:
        pass


def guard(enforce: bool = False, home: str | None = None) -> dict:
    home = os.path.abspath(home or config.home())
    tb = load_tombstones()
    report: list[dict] = []

    # --- opencode.json(c) -------------------------------------------------
    for cfg_file in config.opencode_config_files():
        try:
            text = open(cfg_file).read()
            d0 = jsonc.loads(text)
        except Exception:
            continue
        changed = False

        for prov in tb.get("removed_providers", []):
            if "providers" in d0 and isinstance(d0["providers"], dict) and prov in d0["providers"]:
                if len(d0["providers"]) == 1:
                    text = jsonc.remove_object_key(text, ["providers"])
                else:
                    text = jsonc.remove_object_key(text, ["providers", prov])
                changed = True
                report.append({"type": "removed-provider", "path": cfg_file, "id": prov})

        m = d0.get("model")
        if isinstance(m, str) and any(m.startswith(p + "/") for p in tb.get("removed_providers", [])):
            fallback = tb.get("fallback_model") or FALLBACK_MODEL_DEFAULT
            text = jsonc.set_object_key(text, ["model"], fallback)
            changed = True
            report.append({"type": "replaced-model", "path": cfg_file, "old": m, "new": fallback})

        removed_servers = tb.get("removed_mcp_servers", [])
        if removed_servers:
            for srv in removed_servers:
                try:
                    if jsonc.find(text, "mcp", "servers", srv) is not jsonc._MISSING:
                        text = jsonc.remove_object_key(text, ["mcp", "servers", srv])
                        changed = True
                        report.append({"type": "removed-mcp", "path": cfg_file, "id": srv})
                except jsonc.JSONCError:
                    pass
        # enforce the stable empty mcp container when tombstones exist, so
        # auto-sync helpers that "restore missing mcp" cannot trigger.
        if tb.get("enforce_empty_mcp", True) and removed_servers:
            try:
                cur = jsonc.find(text, "mcp")
                if cur is jsonc._MISSING or not isinstance(cur, dict) or set(cur.keys()) != {"servers"} or cur.get("servers") != {}:
                    text = jsonc.set_object_key(text, ["mcp"], {"servers": {}})
                    changed = True
                    report.append({"type": "normalized-mcp-container", "path": cfg_file})
            except jsonc.JSONCError:
                pass

        if changed:
            jsonc.loads(text)
            if enforce:
                tmp = cfg_file + ".tokensaver.tmp"
                open(tmp, "w").write(text)
                os.chmod(tmp, 0o600)
                os.replace(tmp, cfg_file)
            _log("config-guard", json.dumps([r for r in report if r.get("path") == cfg_file], ensure_ascii=False))

    # --- old skill IDs (removed symlinks/real dirs) -----------------------
    removed_skills = set(tb.get("removed_skill_ids", []))
    if removed_skills:
        sdir = os.path.join(config.opencode_config_dir(), "skills")
        if os.path.isdir(sdir):
            for name in sorted(os.listdir(sdir)):
                if name not in removed_skills:
                    continue
                p = os.path.join(sdir, name)
                report.append({"type": "removed-skill", "path": p, "id": name})
                if enforce:
                    try:
                        if os.path.islink(p):
                            os.unlink(p)
                        elif os.path.isdir(p):
                            shutil.rmtree(p)
                        else:
                            os.unlink(p)
                        _log("removed-skill", p)
                    except OSError as e:
                        _log("error", f"{p}: {e}")

    # --- tombstoned paths that must not exist -----------------------------
    for rel in tb.get("removed_paths", []):
        p = os.path.join(home, rel)
        if os.path.lexists(p):
            report.append({"type": "removed-path", "path": p})
            if enforce:
                try:
                    if os.path.islink(p) or os.path.isfile(p):
                        os.unlink(p)
                    else:
                        shutil.rmtree(p)
                    _log("removed-path", p)
                except OSError as e:
                    _log("error", f"{p}: {e}")

    # --- stale AGENTS.md fingerprint guard --------------------------------
    stale = tb.get("stale_agents_md_sha256")
    clean_src = tb.get("clean_agents_md")
    if stale and clean_src and os.path.isfile(os.path.join(home, clean_src)):
        dst = os.path.join(config.opencode_config_dir(), "AGENTS.md")
        if _sha256_file(dst) == stale:
            report.append({"type": "restored-clean-AGENTS.md", "path": dst})
            if enforce:
                try:
                    shutil.copyfile(os.path.join(home, clean_src), dst)
                    os.chmod(dst, 0o600)
                    _log("restored-clean-AGENTS.md", dst)
                except OSError as e:
                    _log("error", f"{dst}: {e}")

    return {"enforced": enforce, "tombstones": {k: tb.get(k) for k in ("removed_mcp_servers", "removed_providers", "removed_skill_ids", "removed_paths")}, "actions": report}
