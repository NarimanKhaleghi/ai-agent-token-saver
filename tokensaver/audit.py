"""Read-only inventory of the OpenCode environment and its fixed context footprint."""
from __future__ import annotations

import glob
import json
import os
import re
import sqlite3
import subprocess
from typing import Any

from . import config, jsonc, quota


def _est(chars: int) -> int:
    return round(chars / 4)


def _mcp_from_config() -> list[dict]:
    from . import config as cfg
    out: list[dict] = []
    for p in cfg.opencode_config_files():
        try:
            data = jsonc.loads(open(p).read())
        except Exception:
            continue
        servers = ((data.get("mcp") or {}).get("servers")) or {}
        if isinstance(servers, dict):
            out = []
            for name, s in servers.items():
                if not isinstance(s, dict):
                    continue
                out.append({
                    "name": name, "type": s.get("type"), "disabled": bool(s.get("disabled", False)),
                    "codemode": s.get("codemode", True), "command": s.get("command"), "url": s.get("url"),
                    "source": p,
                })
    return out


def _mcp_cached_schemas() -> list[dict]:
    db = config.opencode_db_path()
    if not os.path.isfile(db):
        return []
    rows = []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for (v,) in con.execute("SELECT value FROM kv WHERE key LIKE 'mcp/tools/%'"):
            try:
                d = json.loads(v)
            except Exception:
                continue
            tools = d.get("tools") or []
            names = tuple(t.get("name") for t in tools)
            guess = "unknown"
            nl = list(names)
            if "browser_close" in nl:
                guess = "playwright"
            elif any("figma" in (n or "") or n in ("create_new_file", "use_figma") for n in nl):
                guess = "figma"
            elif "search_screens" in nl:
                guess = "mobbin"
            elif "list_skills" in nl or "get_skill" in nl:
                guess = "ui-skills"
            elif d.get("skills") and "browse" in json.dumps(d.get("skills"))[:200]:
                guess = "browse"
            rows.append({
                "server_guess": guess, "tools": len(tools), "schema_bytes": len(json.dumps(tools)),
                "schema_chars": len(json.dumps(tools)), "instructions_chars": len(d.get("instructions") or ""),
                "mcp_skills": len(d.get("skills") or []),
            })
        con.close()
    except Exception:
        pass
    # dedupe by (guess, tools, schema_bytes, instr)
    seen = {}
    for r in rows:
        key = (r["server_guess"], r["tools"], r["schema_bytes"], r["instructions_chars"])
        if key not in seen:
            seen[key] = r
    return sorted(seen.values(), key=lambda r: -r["schema_bytes"])


def _skill_info(skills_dir: str) -> list[dict]:
    out = []
    if not os.path.isdir(skills_dir):
        return out
    for e in sorted(os.listdir(skills_dir)):
        p = os.path.join(skills_dir, e)
        sp = os.path.join(p, "SKILL.md")
        if not os.path.isfile(sp):
            continue
        txt = open(sp, errors="ignore").read()
        m = re.search(r"^description:\s*(.*(?:\n[ \t]+.*)*)", txt, re.M)
        desc = re.sub(r"\s+", " ", m.group(1) if m else "").strip().strip(">").strip()
        body = os.path.getsize(sp)
        total = 0
        for r, ds, fs in os.walk(p):
            for f in fs:
                try:
                    total += os.path.getsize(os.path.join(r, f))
                except OSError:
                    pass
        out.append({
            "id": e, "symlink": os.path.islink(p), "desc_chars": len(desc),
            "body_bytes": body, "dir_bytes": total,
            "description": desc[:200],
        })
    return out


def _redact(s: str) -> str:
    import re as _re
    s = _re.sub(r"(?i)(authorization:\s*bearer\s+|bearer\s+|--?api[-_]?key[= ]+|token[= ]+)[A-Za-z0-9._\-]{8,}", r"\1[REDACTED]", s)
    s = _re.sub(r"\b(?:figu_|sk-|gh[pousr]_|xox[abpr]-|AIza)[A-Za-z0-9_-]{8,}", "[REDACTED]", s)
    s = _re.sub(r"(?i)(figma-proxy|bridge\.json).*", r"\1 [args hidden]", s)
    return s[:200]


def _processes() -> list[dict]:
    out = []
    try:
        r = subprocess.run(["ps", "-eo", "pid,ppid,rss,etime,args"], capture_output=True, text=True, timeout=10)
        for line in r.stdout.splitlines()[1:]:
            if any(k in line for k in ("playwright-mcp", "figma/relay.py", "figma/proxy_manager.py", "browse mcp",
                                       "browse serve", "opencode-cli serve", "web-mcp", "figma-browser-profile", "xray run")):
                parts = line.strip().split(None, 4)
                if len(parts) >= 5:
                    out.append({"pid": parts[0], "ppid": parts[1], "rss_kb": int(parts[2]) if parts[2].isdigit() else None,
                                "etime": parts[3], "args": _redact(parts[4])})
    except Exception:
        pass
    return out


def _listening_ports() -> list[str]:
    try:
        r = subprocess.run(["ss", "-ltn"], capture_output=True, text=True, timeout=10)
        return [l.strip() for l in r.stdout.splitlines()[1:] if "127.0.0.1" in l or "0.0.0.0" in l or "[::]" in l][:40]
    except Exception:
        return []


def audit(opencode_only: bool = True) -> dict:
    cfgdir = config.opencode_config_dir()
    servers = _mcp_from_config()
    schemas = _mcp_cached_schemas()
    skills_cfg = _skill_info(os.path.join(cfgdir, "skills"))
    agents_skills_dir = os.path.join(config.home(), ".agents", "skills")
    skills_agents = _skill_info(agents_skills_dir) if os.path.isdir(agents_skills_dir) else []
    instructions = []
    for p in [os.path.join(cfgdir, "AGENTS.md"), os.path.join(config.home(), ".agents", "AGENTS.md"),
              os.path.join(config.home(), "AGENTS.md"), os.path.join(config.home(), "CLAUDE.md")]:
        if os.path.isfile(p):
            b = os.path.getsize(p)
            instructions.append({"path": p, "bytes": b, "est_tokens": _est(b)})
    extra = []
    for p in config.opencode_config_files():
        try:
            d = jsonc.loads(open(p).read())
        except Exception:
            continue
        for key in ("instructions", "plugins", "plugin", "commands", "references", "skills"):
            if key in d:
                extra.append({"config": p, "key": key, "value": d[key] if len(json.dumps(d[key])) < 3000 else f"<{len(json.dumps(d[key]))} chars>"})
    db = config.opencode_db_path()
    data = {
        "generated_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
        "opencode_version": config.opencode_version(),
        "opencode_binary": config.find_opencode_binary(),
        "config_dir": cfgdir,
        "config_files": config.opencode_config_files(),
        "mcp_servers": servers,
        "mcp_cached_schemas": schemas,
        "mcp_schema_total_chars_estimate": sum(s["schema_chars"] for s in schemas),
        "skills_opencode_dir": {
            "path": os.path.join(cfgdir, "skills"), "count": len(skills_cfg), "symlinks": sum(1 for s in skills_cfg if s["symlink"]),
            "desc_chars_total": sum(s["desc_chars"] for s in skills_cfg), "desc_tokens_est": _est(sum(s["desc_chars"] for s in skills_cfg)),
            "items": skills_cfg,
        },
        "skills_agents_dir": {
            "path": agents_skills_dir, "exists": os.path.isdir(agents_skills_dir), "count": len(skills_agents),
            "desc_chars_total": sum(s["desc_chars"] for s in skills_agents),
        },
        "instruction_files": instructions,
        "config_extra": extra,
        "db": {"path": db, "exists": os.path.isfile(db), "bytes": os.path.getsize(db) if os.path.isfile(db) else None},
        "processes": _processes(),
        "listening_ports": _listening_ports(),
    }
    try:
        data["quota"] = quota.fetch_usage().to_dict()
    except Exception as e:
        data["quota"] = {"ok": False, "error": str(e)}
    return data


def audit_markdown(a: dict) -> str:
    lines = []
    lines.append(f"# Audit snapshot — {a['generated_at']}")
    lines.append("")
    lines.append(f"- OpenCode: `{a.get('opencode_version')}` (`{a.get('opencode_binary')}`)")
    lines.append(f"- Config files: {', '.join(a.get('config_files') or [])}")
    lines.append("")
    lines.append("## MCP servers in active config")
    for s in a.get("mcp_servers", []):
        lines.append(f"- `{s['name']}` type={s['type']} disabled={s['disabled']} codemode={s['codemode']}")
    lines.append("")
    lines.append("## Cached MCP schema footprints (from local DB cache)")
    lines.append("| server~ | tools | schema chars | ~tokens (est) | instructions chars | mcp skills |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for s in a.get("mcp_cached_schemas", []):
        lines.append(f"| {s['server_guess']} | {s['tools']} | {s['schema_chars']:,} | {_est(s['schema_chars']):,} | {s['instructions_chars']:,} | {s['mcp_skills']} |")
    lines.append("")
    sk = a.get("skills_opencode_dir", {})
    lines.append("## Skills in OpenCode config dir")
    lines.append(f"- count={sk.get('count')} symlinks={sk.get('symlinks')} description chars={sk.get('desc_chars_total'):,} (~{sk.get('desc_tokens_est')} tokens per step, estimate)")
    for s in sk.get("items", []):
        lines.append(f"  - `{s['id']}` desc={s['desc_chars']} bytes={s['body_bytes']}")
    ag = a.get("skills_agents_dir", {})
    lines.append(f"- `.agents/skills`: exists={ag.get('exists')} count={ag.get('count')} desc chars={ag.get('desc_chars_total'):,}")
    lines.append("")
    lines.append("## Instruction files")
    for i in a.get("instruction_files", []):
        lines.append(f"- `{i['path']}`: {i['bytes']} bytes (~{i['est_tokens']} tokens est)")
    lines.append("")
    lines.append("## Processes of interest")
    for p in a.get("processes", []):
        lines.append(f"- pid={p['pid']} ppid={p['ppid']} rss={p.get('rss_kb')}KB etime={p['etime']} `{p['args']}`")
    return "\n".join(lines) + "\n"
