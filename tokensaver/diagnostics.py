"""Phase 3 diagnostics: measure where tokens go using local OpenCode history."""
from __future__ import annotations

import collections
import datetime
import json
import os
import sqlite3
from typing import Any

from . import audit as audit_mod
from . import config, pricing


def _est_tokens(chars: int) -> int:
    return round(chars / 4)


def run(days: int = 14) -> dict:
    cutoff_ms = int((datetime.datetime.now().timestamp() - days * 86400) * 1000)
    db = config.opencode_db_path()
    out: dict[str, Any] = {
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "window_days": days,
        "db": db,
        "sessions": {},
        "tools": {},
        "compactions": {},
    }
    if not os.path.isfile(db):
        out["error"] = "database not found"
        return out
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        # sessions (V2) in window; fall back to session table for V1
        by_model: dict[str, dict] = {}
        sess_ids: list[str] = []
        try:
            rows = con.execute(
                "SELECT model, tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, cost, id "
                "FROM session_v2 WHERE time_created >= ?", (cutoff_ms,)
            ).fetchall()
        except Exception:
            rows = []
        for model, ti, to, tr, tcr, tcw, cost, sid in rows:
            sess_ids.append(sid)
            m = str(model or "?")
            d = by_model.setdefault(m, {"sessions": 0, "tokens_input": 0, "tokens_output": 0, "tokens_reasoning": 0,
                                        "tokens_cache_read": 0, "tokens_cache_write": 0, "cost": 0.0})
            d["sessions"] += 1
            d["tokens_input"] += int(ti or 0)
            d["tokens_output"] += int(to or 0)
            d["tokens_reasoning"] += int(tr or 0)
            d["tokens_cache_read"] += int(tcr or 0)
            d["tokens_cache_write"] += int(tcw or 0)
            d["cost"] += float(cost or 0.0)
        # also include V1 session table if rows exist (different schema has model column)
        try:
            rows1 = con.execute(
                "SELECT model, tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, cost "
                "FROM session WHERE time_updated >= ?", (cutoff_ms,)
            ).fetchall()
        except Exception:
            rows1 = []
        for model, ti, to, tr, tcr, tcw, cost in rows1:
            m = "v1:" + str(model or "?")
            d = by_model.setdefault(m, {"sessions": 0, "tokens_input": 0, "tokens_output": 0, "tokens_reasoning": 0,
                                        "tokens_cache_read": 0, "tokens_cache_write": 0, "cost": 0.0})
            d["sessions"] += 1
            d["tokens_input"] += int(ti or 0)
            d["tokens_output"] += int(to or 0)
            d["tokens_reasoning"] += int(tr or 0)
            d["tokens_cache_read"] += int(tcr or 0)
            d["tokens_cache_write"] += int(tcw or 0)
            d["cost"] += float(cost or 0.0)
        for m, d in by_model.items():
            tot_in = d["tokens_input"] + d["tokens_cache_read"]
            d["total_input"] = tot_in
            d["cache_hit_ratio"] = round(d["tokens_cache_read"] / tot_in, 4) if tot_in else None
            try:
                model_key = m
                if m.startswith("{"):
                    j = json.loads(m)
                    model_key = f"{j.get('providerID','?')}/{j.get('id','?')}" + (f"#{j.get('variant')}" if j.get("variant") else "")
                ce = pricing.estimate(model_key, {
                    "input": d["tokens_input"], "cache_read": d["tokens_cache_read"],
                    "cache_write": d["tokens_cache_write"], "output": d["tokens_output"],
                    "reasoning": d["tokens_reasoning"],
                })
                if ce:
                    d["est_cost_usd"] = ce["usd"]
                    d["est_cost_usd_worst_multiplier"] = ce["usd_worst_multiplier"]
            except Exception:
                pass
        out["sessions"]["by_model"] = dict(sorted(by_model.items(), key=lambda kv: -(kv[1]["tokens_input"] + kv[1]["tokens_cache_read"])))

        # compactions in window
        comp_by_session: dict[str, int] = {}
        try:
            for sid, cnt in con.execute(
                "SELECT session_id, COUNT(*) FROM session_message WHERE type='compaction' AND time_created >= ? GROUP BY session_id", (cutoff_ms,)
            ):
                comp_by_session[sid] = cnt
        except Exception:
            pass
        out["compactions"] = {"total": sum(comp_by_session.values()), "sessions": dict(sorted(comp_by_session.items(), key=lambda kv: -kv[1])[:20])}

        # tool-result footprints in window (V2 session_part)
        tools: dict[str, dict] = {}
        try:
            for (raw,) in con.execute("SELECT data FROM session_part WHERE type='tool' AND time_created >= ?", (cutoff_ms,)):
                try:
                    d = json.loads(raw)
                except Exception:
                    continue
                name = str(d.get("name") or "?")
                st = d.get("state") or {}
                content = st.get("content")
                if content is None:
                    content = (st.get("output") or {}).get("output") if isinstance(st.get("output"), dict) else None
                if isinstance(content, (dict, list)):
                    content = json.dumps(content)
                n = len(content) if isinstance(content, str) else 0
                t = tools.setdefault(name, {"calls": 0, "content_chars": 0, "_sizes": []})
                t["calls"] += 1
                t["content_chars"] += n
                t["_sizes"].append(n)
        except Exception:
            pass
        for name, t in tools.items():
            sizes = sorted(t.pop("_sizes"))
            if sizes:
                t["avg_chars"] = round(sum(sizes) / len(sizes))
                t["max_chars"] = sizes[-1]
                t["p90_chars"] = sizes[int(len(sizes) * 0.9) - 1 if len(sizes) > 1 else 0]
                t["est_total_tokens"] = _est_tokens(t["content_chars"])
        out["tools"] = dict(sorted(tools.items(), key=lambda kv: -kv[1]["content_chars"]))
    finally:
        con.close()

    # current fixed footprint (context breakdown)
    try:
        a = audit_mod.audit()
        out["fixed_context"] = {
            "skills_count": a.get("skills_opencode_dir", {}).get("count"),
            "skills_desc_chars": a.get("skills_opencode_dir", {}).get("desc_chars_total"),
            "mcp_servers": [s["name"] for s in a.get("mcp_servers", [])],
            "mcp_cached_schemas": a.get("mcp_cached_schemas", []),
            "instruction_files": a.get("instruction_files", []),
        }
    except Exception as e:
        out["fixed_context"] = {"error": str(e)}
    return out


def to_markdown(d: dict) -> str:
    lines = [f"# Bottleneck diagnostics (window: last {d.get('window_days')} days)", ""]
    lines.append("## Token usage by model (server-recorded session totals)")
    lines.append("| model | sessions | uncached input | cache read | cache write | output | reasoning | cache hit | cost | est. USD |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for m, v in (d.get("sessions", {}).get("by_model") or {}).items():
        lines.append(f"| {m} | {v['sessions']} | {v['tokens_input']:,} | {v['tokens_cache_read']:,} | {v['tokens_cache_write']:,} | {v['tokens_output']:,} | {v['tokens_reasoning']:,} | {v.get('cache_hit_ratio')} | {v['cost']:.4f} | {v.get('est_cost_usd', '')} |")
    lines.append("")
    comp = d.get("compactions") or {}
    lines.append(f"Compactions in window: **{comp.get('total', 0)}** (top sessions: {list((comp.get('sessions') or {}).items())[:5]})")
    lines.append("")
    lines.append("## Tool result footprint (server-recorded tool parts)")
    lines.append("| tool | calls | total chars | ~tokens (est) | avg chars | p90 chars | max chars |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for name, v in list((d.get("tools") or {}).items())[:15]:
        lines.append(f"| {name} | {v['calls']:,} | {v['content_chars']:,} | {v.get('est_total_tokens', 0):,} | {v.get('avg_chars', 0):,} | {v.get('p90_chars', 0):,} | {v.get('max_chars', 0):,} |")
    lines.append("")
    fc = d.get("fixed_context") or {}
    lines.append("## Current fixed context")
    lines.append(f"- Skills advertised: {fc.get('skills_count')} (description chars {fc.get('skills_desc_chars')})")
    lines.append(f"- MCP servers active: {fc.get('mcp_servers')}")
    for i in fc.get("instruction_files", []):
        lines.append(f"- Instruction file {i['path']}: {i['bytes']} bytes (~{i['est_tokens']} tok est)")
    lines.append("")
    lines.append("## Ranked bottleneck notes")
    lines.append("- Fixed system/skill/MCP overhead is paid on every model step; cutting it dominates long sessions.")
    lines.append("- Tool results dominate variable context growth: `execute`/`shell` and large `read` calls were the largest content producers in local history.")
    lines.append("- Historical results are re-sent on every subsequent step unless compacted; deterministic history CCR (paid models only) addresses this without breaking cache prefixes.")
    lines.append("- Compaction events mark sessions that reached the context limit; earlier, lossy compaction with large gaps between summaries indicates too-weak compaction triggers/limits.")
    return "\n".join(lines) + "\n"
