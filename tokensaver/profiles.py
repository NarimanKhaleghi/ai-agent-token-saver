"""Profile loading and validation (stdlib only)."""
from __future__ import annotations

import json
import os
import re
from typing import Any

BUILTIN_PROFILES = ("observe", "conservative", "balanced", "lab", "l1-only", "l2-only")


class ProfileError(ValueError):
    pass


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_profile(p: dict) -> None:
    def fail(msg: str) -> None:
        raise ProfileError(msg)

    if not isinstance(p, dict):
        fail("profile must be a JSON object")
    if p.get("schema_version") != 1:
        fail("schema_version must be 1")
    for k in ("schema_version", "name", "description", "plugin", "config", "free_pool"):
        if k not in p:
            fail(f"missing required key: {k}")
    allowed = {"schema_version", "name", "description", "plugin", "config", "free_pool", "agents"}
    if set(p) - allowed:
        fail(f"unknown keys: {sorted(set(p) - allowed)}")
    if not isinstance(p["name"], str) or not re.match(r"^[a-z0-9][a-z0-9-_]{0,40}$", p["name"]):
        fail("name must match ^[a-z0-9][a-z0-9-_]{0,40}$")
    if not isinstance(p["description"], str) or len(p["description"]) > 600:
        fail("description must be a string of at most 600 chars")
    plug = p["plugin"]
    if not isinstance(plug, dict):
        fail("plugin must be an object")
    for k in ("enabled", "observe_only", "tool_result_shaping", "history_ccr"):
        if k not in plug:
            fail(f"plugin.{k} missing")
    if set(plug) - {"enabled", "observe_only", "tool_result_shaping", "history_ccr", "admission_guard"}:
        fail("unknown plugin keys")
    if not isinstance(plug["enabled"], bool) or not isinstance(plug["observe_only"], bool):
        fail("plugin.enabled/observe_only must be booleans")
    trs = plug["tool_result_shaping"]
    trs_allowed = {"enabled", "min_bytes", "min_lines", "head_lines", "tail_lines", "max_error_lines",
                   "max_summary_bytes", "free_models_bypass", "store_retention_hours"}
    if not isinstance(trs, dict) or "enabled" not in trs or not isinstance(trs["enabled"], bool):
        fail("plugin.tool_result_shaping.enabled required boolean")
    if set(trs) - trs_allowed:
        fail(f"unknown tool_result_shaping keys: {sorted(set(trs) - trs_allowed)}")
    mins = {"min_bytes": 512, "min_lines": 10, "head_lines": 0, "tail_lines": 0,
            "max_error_lines": 0, "max_summary_bytes": 512, "store_retention_hours": 1}
    for k, minimum in mins.items():
        if k in trs and (not _is_int(trs[k]) or trs[k] < minimum):
            fail(f"tool_result_shaping.{k} must be an integer >= {minimum}")
    if "free_models_bypass" in trs and not isinstance(trs["free_models_bypass"], bool):
        fail("tool_result_shaping.free_models_bypass must be boolean")
    hc = plug["history_ccr"]
    hc_allowed = {"enabled", "protect_recent_turns", "protect_recent_results", "protect_recent_tokens", "pointerize_code", "min_bytes", "max_summary_bytes", "store_retention_hours"}
    if not isinstance(hc, dict) or "enabled" not in hc or not isinstance(hc["enabled"], bool):
        fail("plugin.history_ccr.enabled required boolean")
    if set(hc) - hc_allowed:
        fail(f"unknown history_ccr keys: {sorted(set(hc) - hc_allowed)}")
    hc_mins = {"protect_recent_turns": 0, "protect_recent_results": 0, "protect_recent_tokens": 0, "min_bytes": 256, "max_summary_bytes": 128, "store_retention_hours": 1}
    for k, minimum in hc_mins.items():
        if k in hc and (not _is_int(hc[k]) or hc[k] < minimum):
            fail(f"history_ccr.{k} must be an integer >= {minimum}")
    if "pointerize_code" in hc and not isinstance(hc["pointerize_code"], bool):
        fail("history_ccr.pointerize_code must be boolean")
    if "admission_guard" in plug:
        ag = plug["admission_guard"]
        if not isinstance(ag, dict) or set(ag) - {"enabled", "block_direct_shell"}:
            fail("plugin.admission_guard must be an object with optional enabled/block_direct_shell")
        for k, v in ag.items():
            if not isinstance(v, bool):
                fail(f"admission_guard.{k} must be boolean")
    cfg = p["config"]
    if not isinstance(cfg, dict):
        fail("config must be an object")
    if "update" not in cfg:
        fail("config.update is required")
    if set(cfg) - {"update", "compaction", "tool_output", "model"}:
        fail("unknown config keys")
    if cfg.get("update") not in ("notify", "disable", None):
        fail("config.update must be notify, disable or null")
    comp = cfg.get("compaction")
    if comp is not None:
        if not isinstance(comp, dict):
            fail("config.compaction must be object or null")
        if set(comp) - {"keep_tokens", "buffer"}:
            fail("unknown compaction keys")
        if "keep_tokens" in comp and (not _is_int(comp["keep_tokens"]) or comp["keep_tokens"] < 0):
            fail("compaction.keep_tokens must be non-negative integer")
        if "buffer" in comp:
            b = comp["buffer"]
            if isinstance(b, int) and not isinstance(b, bool) and b >= 0:
                pass
            elif isinstance(b, str) and re.match(r"^\d+%$", b) and 0 <= int(b[:-1]) <= 100:
                pass
            else:
                fail("compaction.buffer must be a percentage string (0%-100%) or non-negative integer")
    to = cfg.get("tool_output")
    if to is not None:
        if not isinstance(to, dict):
            fail("config.tool_output must be object or null")
        if set(to) - {"max_lines", "max_bytes"}:
            fail("unknown tool_output keys")
        for k, v in to.items():
            if not _is_int(v) or v < 1:
                fail(f"tool_output.{k} must be positive integer")
    if cfg.get("model") is not None and not isinstance(cfg["model"], str):
        fail("config.model must be string or null")
    fp = p["free_pool"]
    if not isinstance(fp, dict):
        fail("free_pool must be an object")
    fp_allowed = {"enabled", "auto_update", "allow_training", "allow_limited_regions"}
    if set(fp) - fp_allowed:
        fail(f"unknown free_pool keys: {sorted(set(fp) - fp_allowed)}")
    for k in ("enabled", "auto_update", "allow_training", "allow_limited_regions"):
        if k not in fp:
            fail(f"free_pool.{k} missing")
    if not isinstance(fp["enabled"], bool) or not isinstance(fp["auto_update"], bool):
        fail("free_pool.enabled/auto_update must be booleans")
    if fp["allow_training"] not in ("off", "public-only", "all"):
        fail("free_pool.allow_training must be off|public-only|all")
    if not isinstance(fp["allow_limited_regions"], bool):
        fail("free_pool.allow_limited_regions must be boolean")
    if "agents" in p:
        agents = p["agents"]
        if not isinstance(agents, dict):
            fail("agents must be an object")
        for name, a in agents.items():
            if not isinstance(name, str) or not name:
                fail("agent id must be a non-empty string")
            if not isinstance(a, dict):
                fail(f"agent {name} must be an object")
            if "model" in a and a["model"] is not None and not isinstance(a["model"], str):
                fail(f"agent {name}.model must be string or null")
            if "mode" in a and a["mode"] not in ("primary", "subagent", "all"):
                fail(f"agent {name}.mode must be primary|subagent|all")
            if "steps" in a and (not _is_int(a["steps"]) or a["steps"] < 1):
                fail(f"agent {name}.steps must be positive integer")
            if "permissions" in a:
                perms = a["permissions"]
                if not isinstance(perms, list):
                    fail(f"agent {name}.permissions must be a list")
                for rule in perms:
                    if not isinstance(rule, dict) or not all(isinstance(rule.get(k), str) for k in ("action", "resource", "effect")):
                        fail(f"agent {name}.permissions entries require string action/resource/effect")
                    if rule.get("effect") not in ("allow", "deny", "ask"):
                        fail(f"agent {name}.permissions effect must allow|deny|ask")


def validate_local_profile(local: dict) -> None:
    if not isinstance(local, dict):
        raise ProfileError("local profile must be a JSON object")
    allowed = {"base_profile", "profile", "description", "review_model",
               "plugin", "config", "free_pool", "agents"}
    extra = set(local) - allowed
    if extra:
        raise ProfileError(f"unknown local profile keys: {sorted(extra)}")
    for k in ("base_profile", "profile", "description", "review_model"):
        if k in local and local[k] is not None and not isinstance(local[k], str):
            raise ProfileError(f"local profile {k} must be a string")
    if "base_profile" in local and "profile" in local:
        raise ProfileError("local profile may set base_profile or profile, not both")
    for k in ("plugin", "config", "free_pool", "agents"):
        if k in local and not isinstance(local[k], dict):
            raise ProfileError(f"local profile {k} must be an object")


def load_profile(name_or_path: str, builtin_dir: str | None = None) -> dict:
    """Load a profile by built-in name or by file path."""
    path = None
    if os.path.isfile(name_or_path):
        path = name_or_path
    else:
        dirs = []
        if builtin_dir:
            dirs.append(builtin_dir)
        dirs.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles"))
        for d in dirs:
            cand = os.path.join(d, f"{name_or_path}.json")
            if os.path.isfile(cand):
                path = cand
                break
    if not path:
        raise ProfileError(f"profile not found: {name_or_path}")
    with open(path) as f:
        p = json.load(f)
    validate_profile(p)
    return p
