"""Read-only health checks for a tokensaver installation."""
from __future__ import annotations

import datetime
import json
import os
import subprocess
from typing import Any

from . import admission, config, jsonc, installer, managed, profiles


def _check(checks: list[dict], name: str, ok: bool, detail: Any = None, critical: bool = True) -> None:
    checks.append({"name": name, "ok": bool(ok), "critical": critical, "detail": detail})


def run() -> dict:
    checks: list[dict] = []
    st = managed.load_state(config.state_file())
    cfg_files = config.opencode_config_files()
    _check(checks, "opencode_binary", bool(config.find_opencode_binary()), config.find_opencode_binary())
    _check(checks, "opencode_version", bool(config.opencode_version()), config.opencode_version())
    _check(checks, "config_file", bool(cfg_files), cfg_files)
    if not cfg_files:
        return {"ok": False, "checks": checks, "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}

    data = None
    try:
        with open(config.primary_config_file()) as f:
            data = jsonc.loads(f.read())
        _check(checks, "config_jsonc_parse", True, config.primary_config_file())
    except Exception as e:
        _check(checks, "config_jsonc_parse", False, str(e))
        data = None

    rt = config.runtime_dir()
    _check(checks, "runtime_plugin", os.path.isfile(os.path.join(config.plugin_runtime_dir(), "index.ts")),
           config.plugin_runtime_dir())
    _check(checks, "runtime_instructions", os.path.isfile(os.path.join(rt, "instructions.md")),
           os.path.join(rt, "instructions.md"))
    _check(checks, "runtime_skills", os.path.isdir(os.path.join(rt, "skills")), os.path.join(rt, "skills"))
    profile = None
    try:
        profile = installer._profile_for_state(st) if st.get("entries") else None
        if profile:
            profiles.validate_profile(profile)
        _check(checks, "profile", bool(profile), st.get("profile"))
    except Exception as e:
        _check(checks, "profile", False, str(e))

    if data is not None and st.get("entries"):
        plugins = data.get("plugins") or []
        pkg = os.path.abspath(config.plugin_runtime_dir())
        reg = next((x for x in plugins if isinstance(x, dict) and x.get("package") == pkg), None)
        _check(checks, "plugin_registered", bool(reg), reg)
        _check(checks, "instructions_registered",
               any(x == os.path.abspath(os.path.join(rt, "instructions.md")) for x in (data.get("instructions") or [])),
               data.get("instructions"))
        skills = data.get("skills")
        sp = os.path.abspath(os.path.join(rt, "skills"))
        if isinstance(skills, dict):
            present = sp in (skills.get("paths") or [])
        else:
            present = isinstance(skills, list) and sp in skills
        _check(checks, "skills_registered", present, skills)
        if reg and isinstance(reg, dict) and profile:
            _check(checks, "plugin_profile_match",
                   reg.get("options", {}).get("profile") == profile.get("name"),
                   {"registered": reg.get("options"), "profile": profile.get("name")})

    # local private overlay validation (if present)
    lp = config.local_profile_file()
    if os.path.isfile(lp):
        try:
            local = json.load(open(lp))
            base = local.get("base_profile") or local.get("profile") or "balanced"
            installer.effective_profile(base, local)
            _check(checks, "local_profile", True, lp)
        except Exception as e:
            _check(checks, "local_profile", False, f"{lp}: {e}")

    # store health / retention
    store = os.path.join(rt, "store", "tool-results")
    if os.path.isdir(store):
        files = [os.path.join(store, f) for f in os.listdir(store) if f.endswith(".txt")]
        bytes_total = sum(os.path.getsize(f) for f in files if os.path.isfile(f))
        retention = 72
        if profile:
            p = profile.get("plugin") or {}
            retention = max(int((p.get("tool_result_shaping") or {}).get("store_retention_hours", 0) or 0),
                            int((p.get("history_ccr") or {}).get("store_retention_hours", 0) or 0), 0)
        cutoff = datetime.datetime.now().timestamp() - retention * 3600
        stale = sum(1 for f in files if os.path.getmtime(f) < cutoff) if retention else 0
        _check(checks, "store", True, {"files": len(files), "bytes": bytes_total, "retention_hours": retention,
                                      "stale_over_retention": stale}, critical=False)
        _check(checks, "store_retention", stale == 0, {"stale": stale}, critical=False)

    reg_path = os.path.join(config.data_dir(), "free-models.json")
    if os.path.isfile(reg_path):
        try:
            reg = json.load(open(reg_path))
            counts: dict[str, int] = {}
            for m in reg.get("models", []):
                counts[m.get("status", "?")] = counts.get(m.get("status", "?"), 0) + 1
            _check(checks, "freepool_registry", counts.get("healthy", 0) > 0,
                   {"generated_at": reg.get("generated_at"), "counts": counts}, critical=False)
        except Exception as e:
            _check(checks, "freepool_registry", False, str(e), critical=False)
    else:
        _check(checks, "freepool_registry", False, "missing", critical=False)

    _check(checks, "tombstones", os.path.isfile(os.path.join(config.data_dir(), "tombstones.json")),
           os.path.join(config.data_dir(), "tombstones.json"), critical=False)
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "tokensaver-guard.timer"],
                           capture_output=True, text=True, timeout=5)
        from . import guard as guard_mod
        s_unit, t_unit = guard_mod.unit_paths()
        if r.returncode == 0 or os.path.isfile(t_unit):
            detail: dict[str, Any] = {"active": r.stdout.strip(), "timer_file": t_unit}
            ok_timer = r.stdout.strip() == "active"
            if os.path.isfile(s_unit):
                txt = open(s_unit, errors="ignore").read()
                for line in txt.splitlines():
                    if line.startswith("ExecStart="):
                        exe = line.split("=", 1)[1].strip().split()[0]
                        detail["exec"] = exe
                        detail["exec_exists"] = os.path.isfile(exe) and os.access(exe, os.X_OK)
            _check(checks, "guard_timer", ok_timer and detail.get("exec_exists", True), detail, critical=False)
    except Exception:
        pass

    # Capability admission gate presence / policy allowlist check (optional but enforced if initialized)
    reg = admission.load_registry()
    if reg.get("capabilities") or (data and "policies" in data):
        try:
            pol = admission.policy_list(reg)
            modes = {(x.get("action"), x.get("resource"), x.get("effect")) for x in pol}
            has_deny = all((a, "*", "deny") in modes for a in ("mcp.use", "skill.use", "plugin.use"))
            _check(checks, "admission_policies", has_deny,
                   {"registry_capabilities": len(reg.get("capabilities", {})),
                    "status": {e.get("status"): sum(1 for x in reg.get("capabilities", {}).values() if x.get("status") == e.get("status")) for e in reg.get("capabilities", {}).values()}},
                   critical=False)
            if data is not None:
                present = [x for x in (data.get("policies") or []) if isinstance(x, dict)]
                synced = any(x.get("action") == "skill.use" and x.get("resource") == "*" and x.get("effect") == "deny" for x in present)
                _check(checks, "admission_policy_synced", synced, {"policy_count": len(present)}, critical=False)
            unapproved = admission.unapproved_project_skills(reg)
            _check(checks, "unapproved_project_skills", not unapproved,
                   {"count": len(unapproved), "items": [{"path": x["path"], "reason": x.get("reason")} for x in unapproved[:20]]},
                   critical=False)
            # Tampered installed skills should also disappear from skill.use allows.
            blocked_tampered = [e.get("name") for e in reg.get("capabilities", {}).values()
                                if e.get("kind") == "skill" and e.get("status") == "approved"
                                and e.get("installed_path") and not admission.skill_integrity(e)[0]]
            _check(checks, "approved_skill_integrity", not blocked_tampered, blocked_tampered, critical=False)
        except Exception as e:
            _check(checks, "admission_policies", False, str(e), critical=False)

    critical_ok = all(c["ok"] for c in checks if c["critical"])
    return {"ok": critical_ok, "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "checks": checks}
