"""Install, switch, repair and remove tokensaver in an OpenCode config."""
from __future__ import annotations

import copy
import datetime
import json
import os
import shutil
from typing import Any

from . import audit, backup, config, jsonc, managed, profiles

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def effective_profile(profile_name: str, local_profile: dict | None = None) -> tuple[dict, str]:
    """Return (profile, registered_name).  Local overrides produce name 'local'."""
    base = profiles.load_profile(profile_name)
    if not local_profile:
        return base, base["name"]
    profiles.validate_local_profile(local_profile)
    override = {}
    for key in ("plugin", "config", "free_pool", "agents"):
        if isinstance(local_profile.get(key), dict):
            override[key] = local_profile[key]
    merged = _deep_merge(base, override)
    merged["name"] = "local"
    merged["description"] = f"Local profile: {profile_name} + local overrides"
    profiles.validate_profile(merged)
    return merged, "local"


def copy_runtime(profile: dict, repo_root: str = REPO_ROOT) -> dict:
    """Copy plugin, profile and package skills into the persistent runtime dir."""
    rt = config.runtime_dir()
    for d in (rt, os.path.join(rt, "profiles"), os.path.join(rt, "store", "tool-results")):
        config.ensure_private_dir(d)
    # plugin
    src_plugin = os.path.join(repo_root, "plugin")
    dst_plugin = config.plugin_runtime_dir()
    if os.path.isdir(dst_plugin):
        shutil.rmtree(dst_plugin)
    os.makedirs(dst_plugin, mode=0o700)
    for name in ("index.ts", "package.json"):
        s = os.path.join(src_plugin, name)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(dst_plugin, name))
    filters = os.path.join(src_plugin, "filters")
    if os.path.isdir(filters):
        shutil.copytree(filters, os.path.join(dst_plugin, "filters"))
    # profile
    prof_path = os.path.join(rt, "profiles", f"{profile['name']}.json")
    with open(prof_path, "w") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
    os.chmod(prof_path, 0o600)
    # instructions
    instructions = os.path.join(rt, "instructions.md")
    src_instr = os.path.join(repo_root, "instructions", "tokensaver.md")
    content = open(src_instr).read() if os.path.isfile(src_instr) else ""
    with open(instructions, "w") as f:
        f.write(content)
    os.chmod(instructions, 0o600)
    # package skills
    dst_skills = os.path.join(rt, "skills")
    if os.path.isdir(dst_skills):
        shutil.rmtree(dst_skills)
    src_skills = os.path.join(repo_root, "skills")
    if os.path.isdir(src_skills):
        shutil.copytree(src_skills, dst_skills, symlinks=True)
    return {
        "runtime_dir": rt,
        "plugin_dir": dst_plugin,
        "profile_file": prof_path,
        "instructions_file": instructions,
        "skills_dir": dst_skills if os.path.isdir(dst_skills) else None,
    }


def _runtime_extra_paths() -> list[str]:
    return [config.plugin_runtime_dir(),
            os.path.join(config.runtime_dir(), "instructions.md"),
            os.path.join(config.runtime_dir(), "profiles")]


def _read_bytes(p: str) -> bytes:
    with open(p, "rb") as f:
        return f.read()


def _runtime_needs_update(profile: dict, repo_root: str) -> bool:
    pairs = [
        (os.path.join(repo_root, "plugin", "index.ts"), os.path.join(config.plugin_runtime_dir(), "index.ts")),
        (os.path.join(repo_root, "plugin", "package.json"), os.path.join(config.plugin_runtime_dir(), "package.json")),
        (os.path.join(repo_root, "instructions", "tokensaver.md"), os.path.join(config.runtime_dir(), "instructions.md")),
    ]
    for s, d in pairs:
        if os.path.isfile(s):
            if not os.path.isfile(d) or _read_bytes(s) != _read_bytes(d):
                return True
    pp = os.path.join(config.runtime_dir(), "profiles", f"{profile['name']}.json")
    if not os.path.isfile(pp):
        return True
    try:
        with open(pp) as f:
            return json.load(f) != profile
    except Exception:
        return True


def apply_profile(profile_name: str, local_profile: dict | None = None, yes: bool = False,
                  repo_root: str = REPO_ROOT, home: str | None = None) -> dict:
    """Install/switch the profile.  Without yes=True this is a dry-run returning the diff summary."""
    home = home or config.home()
    profile, reg_name = effective_profile(profile_name, local_profile)
    cfg_file = None
    for p in config.opencode_config_files():
        cfg_file = p
    if cfg_file is None:
        cfg_file = config.primary_config_file()
    existed = os.path.isfile(cfg_file)
    if existed:
        with open(cfg_file) as _cf:
            orig_text = _cf.read()
    else:
        orig_text = '{\n  "$schema": "https://opencode.ai/config.json"\n}\n'
    text = orig_text

    # revert previous managed entries first (ownership aware)
    state_path = config.state_file()
    old_state = managed.load_state(state_path)
    report_uninstall = []
    if old_state.get("entries"):
        text1, report_uninstall = managed.compute_uninstall(text, old_state["entries"])
        text = text1

    runtime = {"plugin_dir": config.plugin_runtime_dir(),
               "instructions_file": os.path.join(config.runtime_dir(), "instructions.md"),
               "skills_dir": os.path.join(config.runtime_dir(), "skills")}
    pkg_skills = os.path.join(repo_root, "skills")
    new_text, entries, changes = managed.compute_install(
        text, profile, runtime["plugin_dir"], runtime["instructions_file"],
        runtime["skills_dir"] if os.path.isdir(pkg_skills) else None, cfg_file,
    )
    if new_text == orig_text and old_state.get("profile") == reg_name:
        need_rt = _runtime_needs_update(profile, repo_root)
        if not need_rt:
            return {"status": "noop", "profile": reg_name, "config_file": cfg_file, "changes": [], "runtime_up_to_date": True}
        if not yes:
            return {"status": "dry-run", "profile": reg_name, "config_file": cfg_file, "changes": [],
                    "runtime_only": True, "runtime_would_update": True}
        bdir = backup.create_backup(home=home, extra_paths=_runtime_extra_paths())
        copy_runtime(profile, repo_root=repo_root)
        audit.log("apply-profile-runtime", profile=reg_name, backup_dir=bdir, config_changed=False)
        return {"status": "applied", "profile": reg_name, "base_profile": profile_name,
                "config_file": cfg_file, "changes": [], "runtime_only": True, "config_changed": False,
                "backup_dir": bdir}

    result = {
        "status": "applied" if yes else "dry-run",
        "profile": reg_name,
        "base_profile": profile_name,
        "config_file": cfg_file,
        "config_existed": existed,
        "reverted_previous": [r for r in report_uninstall if r["action"] not in ("noop-pre-existing",)],
        "changes": changes,
        "new_text": new_text,
    }
    if not yes:
        return result

    # Validate before any snapshot/write; backup covers both config and current runtime files.
    jsonc.loads(new_text)
    bdir = backup.create_backup(home=home, extra_paths=_runtime_extra_paths())
    result["backup_dir"] = bdir
    copy_runtime(profile, repo_root=repo_root)
    st = {
        "version": 1,
        "profile": reg_name,
        "base_profile": profile_name,
        "installed_at": _now(),
        "config_file": cfg_file,
        "config_existed": existed,
        "entries": entries,
    }
    os.makedirs(os.path.dirname(cfg_file), mode=0o700, exist_ok=True)
    tmp = cfg_file + ".tokensaver.tmp"
    with open(tmp, "w") as f:
        f.write(new_text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, cfg_file)
    managed.save_state(state_path, st)
    result.pop("new_text", None)
    audit.log("apply-profile", profile=reg_name, config_file=cfg_file, backup_dir=bdir, changes=len(changes))
    return result


def uninstall(yes: bool = False, purge_data: bool = False, home: str | None = None) -> dict:
    home = home or config.home()
    state_path = config.state_file()
    st = managed.load_state(state_path)
    cfg_file = st.get("config_file") or config.primary_config_file()
    if not st.get("entries") or not os.path.isfile(cfg_file):
        return {"status": "nothing-installed", "config_file": cfg_file}
    text = open(cfg_file).read()
    new_text, report = managed.compute_uninstall(text, st["entries"])
    result = {"status": "applied" if yes else "dry-run", "config_file": cfg_file, "report": report,
              "new_text": new_text if not yes else None}
    if not yes:
        return result
    jsonc.loads(new_text)
    bdir = backup.create_backup(home=home)
    result["backup_dir"] = bdir
    tmp = cfg_file + ".tokensaver.tmp"
    with open(tmp, "w") as f:
        f.write(new_text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, cfg_file)
    os.remove(state_path)
    rt = config.runtime_dir()
    if os.path.isdir(rt):
        shutil.rmtree(rt)
    if purge_data:
        for d in (os.path.join(config.data_dir(), "reports"), config.data_dir()):
            try:
                if os.path.isdir(d):
                    shutil.rmtree(d)
            except OSError:
                pass
    return result


def _profile_for_state(st: dict) -> dict:
    name = st.get("profile") or "balanced"
    p = os.path.join(config.runtime_dir(), "profiles", f"{name}.json")
    if os.path.isfile(p):
        prof = json.load(open(p))
        profiles.validate_profile(prof)
        return prof
    if name == "local":
        lp = config.local_profile_file()
        if os.path.isfile(lp):
            local = json.load(open(lp))
            base = local.get("base_profile") or local.get("profile") or st.get("base_profile") or "balanced"
            prof, _ = effective_profile(base, local)
            return prof
    return profiles.load_profile(name)


def repair(yes: bool = False, home: str | None = None) -> dict:
    state_path = config.state_file()
    st = managed.load_state(state_path)
    if not st.get("entries"):
        return {"status": "nothing-installed"}
    cfg_file = st.get("config_file") or config.primary_config_file()
    existed = os.path.isfile(cfg_file)
    restored_cfg = None
    text = None
    if existed:
        text = open(cfg_file).read()
    else:
        # Prefer the newest snapshot's config file (preserves user keys) before repair.
        for bdir in reversed(backup.list_backups()):
            try:
                with open(os.path.join(bdir, "manifest.json")) as mf:
                    man = json.load(mf)
                for e in man.get("entries", []):
                    if e.get("type") == "file" and (e.get("source_abs") == cfg_file or e.get("source") == os.path.relpath(cfg_file, home or config.home())):
                        cand = os.path.join(bdir, e["backup_rel"])
                        if os.path.isfile(cand):
                            cand_text = open(cand).read()
                            jsonc.loads(cand_text)
                            text = cand_text
                            restored_cfg = cand
                            break
                if restored_cfg:
                    break
            except Exception:
                continue
        if text is None:
            text = '{\n  "$schema": "https://opencode.ai/config.json"\n}\n'
    runtime_missing = (
        not os.path.isfile(os.path.join(config.plugin_runtime_dir(), "index.ts"))
        or not os.path.isfile(os.path.join(config.runtime_dir(), "instructions.md"))
        or not os.path.isdir(os.path.join(config.runtime_dir(), "skills"))
    )
    out = {"status": "applied" if yes else "dry-run", "config_file": cfg_file,
           "config_existed": existed, "runtime_restore": runtime_missing}
    if runtime_missing:
        try:
            prof = _profile_for_state(st)
        except Exception as e:
            out["status"] = "runtime-profile-missing"
            out["error"] = str(e)
            return out
    new_text, report = managed.repair_missing(text, st["entries"])
    out["report"] = report
    if not existed:
        out["report"].append({"id": "config-file", "action": "recreated"})
    if yes and (new_text != text or runtime_missing or not existed):
        bdir = backup.create_backup(home=home)
        out["backup_dir"] = bdir
        if runtime_missing:
            copy_runtime(prof, repo_root=REPO_ROOT)
        os.makedirs(os.path.dirname(cfg_file), mode=0o700, exist_ok=True)
        tmp = cfg_file + ".tokensaver.tmp"
        with open(tmp, "w") as f:
            f.write(new_text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, cfg_file)
    return out


def status() -> dict:
    st = managed.load_state(config.state_file())
    return {
        "opencode_version": config.opencode_version(),
        "opencode_binary": config.find_opencode_binary(),
        "config_file": config.primary_config_file(),
        "data_dir": config.data_dir(),
        "runtime_dir": config.runtime_dir(),
        "state_file": config.state_file(),
        "installed_profile": st.get("profile"),
        "installed_at": st.get("installed_at"),
        "managed_entries": len(st.get("entries") or {}),
        "backups": len(backup.list_backups()),
        "plugin_present": os.path.isfile(os.path.join(config.plugin_runtime_dir(), "index.ts")),
        "local_profile_present": os.path.isfile(config.local_profile_file()),
    }
