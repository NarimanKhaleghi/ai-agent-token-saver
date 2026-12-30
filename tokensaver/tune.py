"""Deterministic, read-only tuning proposals from local metrics (never auto-applies)."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import statistics
from typing import Any

from . import config, installer, managed


def _profile() -> dict:
    st = managed.load_state(config.state_file())
    if st.get("entries"):
        try:
            return installer._profile_for_state(st)
        except Exception:
            pass
    try:
        from . import profiles
        return profiles.load_profile("balanced")
    except Exception:
        return {}


def propose() -> dict:
    profile = _profile()
    raw = json.dumps(profile, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    out: dict[str, Any] = {
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "profile": profile.get("name"),
        "profile_sha256": hashlib.sha256(raw).hexdigest(),
        "samples": 0,
        "proposals": [],
        "note": "Proposals only; nothing is applied. Promote only after an isolated benchmark passes all quality gates.",
    }
    mfile = os.path.join(config.data_dir(), "metrics", "requests.jsonl")
    msgs = []
    if os.path.isfile(mfile):
        try:
            with open(mfile) as f:
                rows = [json.loads(l) for l in f if l.strip()][-2000:]
            out["samples"] = len(rows)
            msgs = [int(x.get("msg_chars") or 0) for x in rows if x.get("msg_chars")]
            if msgs:
                p90 = sorted(msgs)[int(len(msgs) * 0.9) - 1 if len(msgs) > 1 else 0]
                out["metrics"] = {"msg_chars_median": statistics.median(msgs), "msg_chars_p90": p90,
                                  "msg_chars_max": max(msgs)}
        except Exception:
            pass
    p = profile.get("plugin") or {}
    hc = p.get("history_ccr") or {}
    if msgs and hc.get("enabled"):
        p90 = sorted(msgs)[int(len(msgs) * 0.9) - 1 if len(msgs) > 1 else 0]
        if p90 > 50000 and int(hc.get("min_bytes") or 0) > 4096:
            out["proposals"].append({
                "key": "plugin.history_ccr.min_bytes",
                "current": hc.get("min_bytes"),
                "proposed": 4096,
                "reason": f"p90 message payload is {p90} chars; lower threshold may reclaim more old tool results",
            })
    if os.path.isdir(os.path.join(config.runtime_dir(), "store", "tool-results")):
        sdir = os.path.join(config.runtime_dir(), "store", "tool-results")
        files = [os.path.join(sdir, f) for f in os.listdir(sdir) if f.endswith(".txt")]
        if len(files) > 200:
            out["proposals"].append({
                "key": "plugin.tool_result_shaping.store_retention_hours",
                "current": (p.get("tool_result_shaping") or {}).get("store_retention_hours"),
                "proposed": 48,
                "reason": f"store has {len(files)} files; review retention after confirming active sessions no longer need older originals",
            })
    if not out["proposals"]:
        out["proposals"].append({"key": None, "proposed": None, "reason": "no deterministic change justified by current metrics"})
    return out
