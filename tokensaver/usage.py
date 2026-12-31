"""Usage collection for adapters (OpenCode DB + generic JSONL transcripts)."""
from __future__ import annotations

import datetime
import json
import os
import sqlite3
from typing import Any

from . import config

SKIP_DIRS = {".git", "node_modules", "__pycache__", "skills", "plugins", "agents", "commands"}


def _empty(source: str, available: bool = False) -> dict:
    return {"available": available, "source": source, "tool_calls": {}, "skill_calls": {},
            "mcp_calls": {}, "tokens": {"input": 0, "output": 0, "reasoning": 0,
                                        "cache_read": 0, "cache_write": 0}, "sessions": 0}


def _opencode(scan: dict, days: int = 14) -> dict:
    db = config.opencode_db_path()
    if not os.path.isfile(db):
        return _empty("opencode.db", False)
    out = _empty(db, True)
    cutoff = int((datetime.datetime.now().timestamp() - days * 86400) * 1000)
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except Exception:
        return _empty(db, False)
    try:
        try:
            row = con.execute("SELECT COUNT(*), COALESCE(SUM(tokens_input),0), COALESCE(SUM(tokens_output),0), "
                              "COALESCE(SUM(tokens_reasoning),0), COALESCE(SUM(tokens_cache_read),0), "
                              "COALESCE(SUM(tokens_cache_write),0) FROM session_v2 WHERE time_created >= ?",
                              (cutoff,)).fetchone()
            out["sessions"] = int(row[0] or 0)
            out["tokens"] = {"input": int(row[1]), "output": int(row[2]), "reasoning": int(row[3]),
                             "cache_read": int(row[4]), "cache_write": int(row[5])}
        except Exception:
            pass
        try:
            for (raw,) in con.execute("SELECT data FROM session_part WHERE type='tool' AND time_created >= ?", (cutoff,)):
                try:
                    d = json.loads(raw) if isinstance(raw, str) else {}
                except Exception:
                    continue
                name = str(d.get("name") or "?")
                out["tool_calls"][name] = out["tool_calls"].get(name, 0) + 1
                st = d.get("state") or {}
                inp = st.get("input") if isinstance(st, dict) else None
                if name == "skill" and isinstance(inp, dict):
                    sid = str(inp.get("name") or inp.get("id") or "")
                    if sid:
                        out["skill_calls"][sid] = out["skill_calls"].get(sid, 0) + 1
                if name.startswith("mcp__"):
                    srv = name.split("__")[1] if len(name.split("__")) > 1 else name
                    out["mcp_calls"][srv] = out["mcp_calls"].get(srv, 0) + 1
        except Exception:
            pass
    finally:
        con.close()
    return out


def _walk_jsonl(root: str, limit_files: int = 80, limit_lines: int = 40000) -> list[str]:
    out = []
    if not os.path.isdir(root):
        return out
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in SKIP_DIRS]
        for n in fn:
            if n.endswith(".jsonl") or n.endswith(".ndjson"):
                out.append(os.path.join(dp, n))
                if len(out) >= limit_files:
                    return out
    return out


def _jsonl_usage(scan: dict) -> dict:
    out = _empty("jsonl-transcripts", False)
    files = []
    seen_files = set()
    def add(p):
        rp = os.path.realpath(p)
        if rp not in seen_files:
            seen_files.add(rp); files.append(p)
    for r in scan.get("roots", []):
        for sub in ("projects", "sessions", "logs", "history"):
            for fp in _walk_jsonl(os.path.join(r, sub)):
                add(fp)
    if not files:
        for fp in _walk_jsonl(scan.get("scanned_root") or scan.get("home") or ""):
            add(fp)
    if not files:
        return out
    out["available"] = True
    out["source"] = f"jsonl:{len(files)} files"
    seen_sessions = set()
    lines = 0
    for fp in files[:80]:
        try:
            with open(fp, errors="ignore") as f:
                for line in f:
                    lines += 1
                    if lines > 40000:
                        break
                    line = line.strip()
                    if not line or line[0] != "{":
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(d, dict):
                        sid = d.get("sessionId") or d.get("session_id") or d.get("sessionID") or d.get("id")
                        if sid:
                            seen_sessions.add(str(sid))
                        msg_obj = d.get("message") if isinstance(d.get("message"), dict) else {}
                        u = d.get("usage") if isinstance(d.get("usage"), dict) else msg_obj.get("usage")
                        if isinstance(u, dict):
                            t = out["tokens"]
                            t["input"] += int(u.get("input_tokens") or u.get("prompt_tokens") or 0)
                            t["output"] += int(u.get("output_tokens") or u.get("completion_tokens") or 0)
                            t["cache_read"] += int(u.get("cache_read_input_tokens") or 0)
                            t["cache_write"] += int(u.get("cache_creation_input_tokens") or 0)
                            t["reasoning"] += int(u.get("reasoning_tokens") or 0)
                        # tool calls in assistant messages (Anthropic/OpenAI shapes)
                        msg = d.get("message") if isinstance(d.get("message"), dict) else d
                        content = msg.get("content") if isinstance(msg, dict) else None
                        if isinstance(content, list):
                            for part in content:
                                if isinstance(part, dict) and part.get("type") in ("tool_use", "tool_call", "function_call"):
                                    name = str(part.get("name") or "?")
                                    out["tool_calls"][name] = out["tool_calls"].get(name, 0) + 1
                                    if name.lower() == "skill":
                                        inp = part.get("input") or {}
                                        sid = str(inp.get("skill") or inp.get("name") or "") if isinstance(inp, dict) else ""
                                        if sid:
                                            out["skill_calls"][sid] = out["skill_calls"].get(sid, 0) + 1
                                    if name.startswith("mcp__"):
                                        srv = name.split("__")[1] if len(name.split("__")) > 1 else name
                                        out["mcp_calls"][srv] = out["mcp_calls"].get(srv, 0) + 1
                        tool_name = d.get("tool_name") or d.get("tool")
                        if isinstance(tool_name, str) and d.get("type") in ("tool", "tool_use", "tool_call"):
                            out["tool_calls"][tool_name] = out["tool_calls"].get(tool_name, 0) + 1
        except OSError:
            continue
    out["sessions"] = len(seen_sessions)
    return out


def collect(agent: str, scan: dict, days: int = 14) -> dict:
    if agent == "opencode":
        return _opencode(scan, days=days)
    return _jsonl_usage(scan)


def enrich(scan: dict, usage: dict) -> dict:
    """Attach usage counts to each inventory item in place (by id/name)."""
    skills = usage.get("skill_calls") or {}
    tools = usage.get("tool_calls") or {}
    mcp_calls = usage.get("mcp_calls") or {}
    avail = bool(usage.get("available"))
    for s in scan.get("skills", []):
        n = skills.get(s.get("id")) or skills.get(s.get("name")) or 0
        s["usage_calls"] = n if avail else None
        s["usage_status"] = "measured" if avail else "unavailable"
    for m in scan.get("mcp", []):
        n = mcp_calls.get(m.get("name"), 0)
        if not n:
            # generic tool-name heuristic (tools may be named after the server)
            for tn, c in tools.items():
                if m.get("name") and m["name"].lower() in tn.lower():
                    n += c
        m["usage_calls"] = n if avail else None
        m["usage_status"] = "measured" if avail else "unavailable"
    for ing in ("instructions", "plugins", "agents", "commands"):
        for x in scan.get(ing, []):
            x["usage_status"] = "unavailable"
            x["usage_calls"] = None
    return scan
