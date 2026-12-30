"""Profile loading and validation (stdlib only)."""
from __future__ import annotations

import json
import os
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
    if "agents" in p and not isinstance(p["agents"], dict):
        fail("agents must be an object")
    if not isinstance(p["name"], str) or not p["name"]:
        fail("name must be a non-empty string")
    if not isinstance(p["description"], str):
        fail("description must be a string")
    plug = p["plugin"]
    if not isinstance(plug, dict):
        fail("plugin must be an object")
    for k in ("enabled", "observe_only", "tool_result_shaping", "history_ccr"):
        if k not in plug:
            fail(f"plugin.{k} missing")
    if set(plug) - {"enabled", "observe_only", "tool_result_shaping", "history_ccr"}:
        fail("unknown plugin keys")
    if not isinstance(plug["enabled"], bool) or not isinstance(plug["observe_only"], bool):
        fail("plugin.enabled/observe_only must be booleans")
    trs = plug["tool_result_shaping"]
    if not isinstance(trs, dict) or "enabled" not in trs or not isinstance(trs["enabled"], bool):
        fail("plugin.tool_result_shaping.enabled required boolean")
    for k in ("min_bytes", "min_lines", "head_lines", "tail_lines", "max_error_lines", "max_summary_bytes", "store_retention_hours"):
        if k in trs and (not _is_int(trs[k]) or trs[k] < 0):
            fail(f"tool_result_shaping.{k} must be a non-negative integer")
    if "free_models_bypass" in trs and not isinstance(trs["free_models_bypass"], bool):
        fail("tool_result_shaping.free_models_bypass must be boolean")
    hc = plug["history_ccr"]
    if not isinstance(hc, dict) or "enabled" not in hc or not isinstance(hc["enabled"], bool):
        fail("plugin.history_ccr.enabled required boolean")
    for k in ("protect_recent_turns", "min_bytes", "max_summary_bytes", "store_retention_hours"):
        if k in hc and (not _is_int(hc[k]) or hc[k] < 0):
            fail(f"history_ccr.{k} must be a non-negative integer")
    cfg = p["config"]
    if not isinstance(cfg, dict):
        fail("config must be an object")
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
            if not (isinstance(b, int) and not isinstance(b, bool) and b >= 0) and not (isinstance(b, str) and b.endswith("%")):
                fail("compaction.buffer must be integer or percentage string")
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
    for k in ("enabled", "auto_update", "allow_training", "allow_limited_regions"):
        if k not in fp:
            fail(f"free_pool.{k} missing")
    if not isinstance(fp["enabled"], bool) or not isinstance(fp["auto_update"], bool):
        fail("free_pool.enabled/auto_update must be booleans")
    if fp["allow_training"] not in ("off", "public-only", "all"):
        fail("free_pool.allow_training must be off|public-only|all")
    if not isinstance(fp["allow_limited_regions"], bool):
        fail("free_pool.allow_limited_regions must be boolean")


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
