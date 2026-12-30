"""Surgical, ownership-aware installation of a profile into opencode.json(c)."""
from __future__ import annotations

import copy
import datetime
import json
import os
from typing import Any

from . import jsonc
from . import profiles

MISSING = object()


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _deep_eq(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)


def _get_path(text: str, keys: list[str]) -> Any:
    v = jsonc.find(text, *keys)
    if v is jsonc._MISSING:
        return MISSING
    return v


def _value_entry(keys: list[str], previous: Any, value: Any, file: str) -> dict:
    return {
        "kind": "object-key",
        "file": file,
        "keys": keys,
        "previous": {"exists": previous is not MISSING, "value": None if previous is MISSING else copy.deepcopy(previous)},
        "value": copy.deepcopy(value),
    }


def _apply_object_key(text: str, keys: list[str], value: Any) -> str:
    return jsonc.set_object_key(text, keys, value)


def _remove_object_key(text: str, keys: list[str]) -> str:
    return jsonc.remove_object_key(text, keys)


def compute_install(text: str, profile: dict, plugin_dir: str, instructions_path: str | None,
                    skill_path: str | None, config_file: str) -> tuple[str, dict, list[dict]]:
    """Return (new_text, state_entries, changes).  Pure function; no file writes."""
    changes: list[dict] = []
    state: dict[str, dict] = {}
    cur = text
    pname = profile["name"]

    # --- plugin registration (array item) ---
    if profile["plugin"]["enabled"]:
        pkg = os.path.abspath(plugin_dir)
        want = {"package": pkg, "options": {"profile": pname}}
        before_arr = jsonc.find(cur, "plugins")
        top_existed = before_arr is not jsonc._MISSING
        def match_plugin(v: Any) -> bool:
            if isinstance(v, str):
                return v == pkg
            return isinstance(v, dict) and v.get("package") == pkg
        existing = None
        if isinstance(before_arr, list):
            existing = next((v for v in before_arr if match_plugin(v)), None)
        if existing != want:
            # remove any old entry for the same package then add the new one
            cur_without = jsonc.array_remove(cur, ["plugins"], match_plugin)
            cur2 = jsonc.array_add_unique(cur_without, ["plugins"], want, match_plugin)
            changes.append({"id": "plugin-registration", "action": "updated" if existing is not None else "added", "value": want})
            cur = cur2
        state["plugin-registration"] = {
            "kind": "array-item", "file": config_file, "keys": ["plugins"],
            "match": {"package": pkg}, "value": want, "created_top_level": not top_existed,
            "existed": existing is not None, "previous": copy.deepcopy(existing),
        }

    # --- instructions file (array item) ---
    if instructions_path:
        ip = os.path.abspath(instructions_path)
        before_arr = jsonc.find(cur, "instructions")
        top_existed = before_arr is not jsonc._MISSING
        existed = isinstance(before_arr, list) and any(v == ip for v in before_arr)
        def match_instr(v: Any) -> bool:
            return v == ip
        if not existed:
            cur = jsonc.array_add_unique(cur, ["instructions"], ip, match_instr)
            changes.append({"id": "instructions-file", "action": "added", "value": ip})
        state["instructions-file"] = {
            "kind": "array-item", "file": config_file, "keys": ["instructions"],
            "match": {"value": ip}, "value": ip, "created_top_level": not top_existed,
            "existed": existed,
        }

    # --- skills path (array item or object.paths item) ---
    if skill_path:
        sp = os.path.abspath(skill_path)
        existing_skills = jsonc.find(cur, "skills")
        if isinstance(existing_skills, dict):
            paths = existing_skills.get("paths") or []
            existed = sp in paths
            if not existed:
                cur = jsonc.array_add_unique(cur, ["skills", "paths"], sp, lambda v: v == sp)
                changes.append({"id": "skills-path", "action": "added", "value": sp})
            state["skills-path"] = {
                "kind": "array-item", "file": config_file, "keys": ["skills", "paths"],
                "match": {"value": sp}, "value": sp, "created_top_level": False,
                "existed": existed,
            }
        else:
            top_existed = existing_skills is not jsonc._MISSING
            existed = isinstance(existing_skills, list) and sp in existing_skills
            if not existed:
                cur = jsonc.array_add_unique(cur, ["skills"], sp, lambda v: v == sp)
                changes.append({"id": "skills-path", "action": "added", "value": sp})
            state["skills-path"] = {
                "kind": "array-item", "file": config_file, "keys": ["skills"],
                "match": {"value": sp}, "value": sp, "created_top_level": not top_existed,
                "existed": existed,
            }

    # --- config overrides ---
    cfg = profile["config"]
    ops: list[tuple[str, list[str], Any]] = []
    if cfg.get("update") is not None:
        ops.append(("config:update", ["update"], cfg["update"]))
    comp = cfg.get("compaction")
    if isinstance(comp, dict):
        if "keep_tokens" in comp:
            ops.append(("config:compaction.keep.tokens", ["compaction", "keep", "tokens"], comp["keep_tokens"]))
        if "buffer" in comp:
            ops.append(("config:compaction.buffer", ["compaction", "buffer"], comp["buffer"]))
    to = cfg.get("tool_output")
    if isinstance(to, dict):
        if "max_lines" in to:
            ops.append(("config:tool_output.max_lines", ["tool_output", "max_lines"], to["max_lines"]))
        if "max_bytes" in to:
            ops.append(("config:tool_output.max_bytes", ["tool_output", "max_bytes"], to["max_bytes"]))
    if cfg.get("model") is not None:
        ops.append(("config:model", ["model"], cfg["model"]))

    for agent_name, agent_def in (profile.get("agents") or {}).items():
        if isinstance(agent_def, dict):
            ops.append((f"agent:{agent_name}", ["agents", agent_name], copy.deepcopy(agent_def)))

    for cid, keys, value in ops:
        prev = _get_path(cur, keys)
        if prev is not MISSING and _deep_eq(prev, value):
            # already equal: still record ownership so uninstall will not revert a value
            # the user had set before? If it was already equal pre-install, uninstall must
            # keep it.  Record previous=value so restore is a no-op.
            state[cid] = _value_entry(keys, prev, value, config_file)
            state[cid]["owned_change"] = False
            continue
        cur = _apply_object_key(cur, keys, value)
        e = _value_entry(keys, prev, value, config_file)
        e["owned_change"] = True
        state[cid] = e
        changes.append({"id": cid, "action": "set", "keys": keys, "previous": None if prev is MISSING else prev, "value": value})

    # validate final document
    jsonc.loads(cur)
    return cur, state, changes


def compute_uninstall(text: str, entries: dict) -> tuple[str, list[dict]]:
    """Revert only entries whose current value still equals what we installed.
    User-modified values are preserved and reported."""
    cur = text
    report: list[dict] = []
    for cid, e in entries.items():
        kind = e.get("kind")
        keys = e.get("keys", [])
        if kind == "array-item":
            match_spec = e.get("match", {})
            value = e.get("value")
            def matches(v: Any) -> bool:
                if "package" in match_spec:
                    return isinstance(v, dict) and v.get("package") == match_spec["package"]
                if "value" in match_spec:
                    return v == match_spec["value"]
                return v == value
            # only remove if the current item is byte-for-byte what we installed
            try:
                arr = jsonc.find(cur, *keys)
            except jsonc.JSONCError:
                arr = jsonc._MISSING
            if not isinstance(arr, list):
                report.append({"id": cid, "action": "absent"})
                continue
            found = [v for v in arr if matches(v)]
            if not found:
                report.append({"id": cid, "action": "absent"})
                continue
            exact = [v for v in found if _deep_eq(v, value)]
            if exact:
                if e.get("existed"):
                    previous = e.get("previous")
                    if previous is None or _deep_eq(previous, value):
                        report.append({"id": cid, "action": "pre-existing-preserved"})
                        continue
                    # We replaced a pre-existing item; restore its previous value
                    # only if the item is still exactly what we wrote.
                    cur = jsonc.array_remove(cur, keys, lambda v: _deep_eq(v, value))
                    cur = jsonc.array_add_unique(cur, keys, previous, lambda v: _deep_eq(v, previous))
                    report.append({"id": cid, "action": "restored-previous"})
                    continue
                cur = jsonc.array_remove(cur, keys, lambda v: _deep_eq(v, value))
                # prune empty top-level containers we may have created
                if e.get("created_top_level"):
                    try:
                        arr2 = jsonc.find(cur, *keys)
                        if arr2 == []:
                            cur = jsonc.remove_object_key(cur, keys[:-1]) if len(keys) > 1 else _remove_top(cur, keys[0])
                    except jsonc.JSONCError:
                        pass
                report.append({"id": cid, "action": "removed"})
            else:
                report.append({"id": cid, "action": "user-modified-preserved"})
        elif kind == "object-key":
            prev = e.get("previous", {})
            value = e.get("value")
            if not e.get("owned_change", True):
                report.append({"id": cid, "action": "noop-pre-existing"})
                continue
            curval = _get_path(cur, keys)
            if curval is MISSING:
                report.append({"id": cid, "action": "absent"})
                continue
            if not _deep_eq(curval, value):
                report.append({"id": cid, "action": "user-modified-preserved"})
                continue
            if prev.get("exists"):
                cur = _apply_object_key(cur, keys, prev.get("value"))
                report.append({"id": cid, "action": "restored-previous"})
            else:
                cur = _remove_object_key(cur, keys)
                cur = _prune_empty_parents(cur, keys)
                report.append({"id": cid, "action": "removed"})
    jsonc.loads(cur)
    return cur, report


def _remove_top(text: str, key: str) -> str:
    return jsonc.remove_object_key(text, [key])


def _prune_empty_parents(text: str, keys: list[str]) -> str:
    # If we created compaction/tool_output parents that are now empty, remove them.
    cur = text
    for i in range(len(keys) - 1, 0, -1):
        parent = keys[:i]
        try:
            v = jsonc.find(cur, *parent)
        except jsonc.JSONCError:
            break
        if isinstance(v, dict) and not v:
            cur = jsonc.remove_object_key(cur, parent)
        else:
            break
    return cur


def repair_missing(text: str, entries: dict) -> tuple[str, list[dict]]:
    """Re-add managed entries that vanished; never overwrite a user-modified value."""
    cur = text
    report: list[dict] = []
    for cid, e in entries.items():
        kind = e.get("kind")
        keys = e.get("keys", [])
        value = e.get("value")
        if kind == "array-item":
            match_spec = e.get("match", {})
            def present(v: Any) -> bool:
                if "package" in match_spec:
                    return isinstance(v, dict) and v.get("package") == match_spec["package"]
                if "value" in match_spec:
                    return v == match_spec["value"]
                return _deep_eq(v, value)
            try:
                arr = jsonc.find(cur, *keys)
            except jsonc.JSONCError:
                arr = jsonc._MISSING
            if isinstance(arr, list) and any(present(v) for v in arr):
                report.append({"id": cid, "action": "ok"})
            else:
                cur = jsonc.array_add_unique(cur, keys, value, present)
                report.append({"id": cid, "action": "re-added"})
        elif kind == "object-key":
            if not e.get("owned_change", True):
                continue
            curval = _get_path(cur, keys)
            if curval is MISSING:
                cur = _apply_object_key(cur, keys, value)
                report.append({"id": cid, "action": "re-added"})
            elif _deep_eq(curval, value):
                report.append({"id": cid, "action": "ok"})
            else:
                report.append({"id": cid, "action": "user-modified-left-alone"})
    jsonc.loads(cur)
    return cur, report


def load_state(path: str) -> dict:
    if not os.path.isfile(path):
        return {"version": 1, "profile": None, "entries": {}}
    with open(path) as f:
        return json.load(f)


def save_state(path: str, state: dict) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
