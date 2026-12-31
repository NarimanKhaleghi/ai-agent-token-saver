"""Universal agent environment adapters (read-only scan + capability inventory).

All adapters support consent-gated file-level apply; full config/plugin/policy writes are OpenCode-only
(fail-closed writes for unknown formats). All inventory entries include source paths so plans
can cite evidence.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from . import config, jsonc

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".pytest_cache"}


def _read(path: str) -> str:
    try:
        with open(path, errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _parse_json(path: str) -> dict | None:
    try:
        text = _read(path)
        if not text.strip():
            return None
        if path.endswith(".jsonc"):
            val = jsonc.loads(text)
        else:
            try:
                val = json.loads(text)
            except json.JSONDecodeError:
                val = jsonc.loads(text)
        return val if isinstance(val, dict) else None
    except Exception:
        return None


def _parse_skill_file(path: str) -> dict:
    text = _read(path)
    fm: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            raw = text[3:end]
            body = text[end + 4:]
            cur = None
            for line in raw.splitlines():
                if not line.strip():
                    continue
                if line[:1] in (" ", "\t") and cur:
                    fm[cur] = (fm.get(cur, "") + " " + line.strip()).strip()
                elif ":" in line:
                    k, v = line.split(":", 1)
                    cur = k.strip().lower()
                    fm[cur] = v.strip().strip("'\"")
    name = fm.get("name") or os.path.basename(os.path.dirname(path))
    desc = fm.get("description") or ""
    auto = str(fm.get("metadata.opencode/autoinvoke", "")).lower()
    return {
        "id": name, "name": name, "description": desc, "desc_chars": len(desc),
        "body_chars": len(body.strip()), "total_chars": len(text),
        "path": path, "description_est_tokens_per_step": round(len(desc) / 4),
        "body_est_tokens_once": round(len(body.strip()) / 4),
        "autoinvoke": (auto not in ("false", "0", "no")),
    }


def _scan_skills_dir(skills_dir: str, scope: str = "global", source: str = "") -> list[dict]:
    out: list[dict] = []
    if not os.path.isdir(skills_dir):
        return out
    try:
        names = sorted(os.listdir(skills_dir))
    except OSError:
        return out
    for name in names:
        p = os.path.join(skills_dir, name)
        sp = os.path.join(p, "SKILL.md")
        if os.path.isfile(sp):
            e = _parse_skill_file(sp)
            e["scope"] = scope
            e["source"] = source or skills_dir
            e["symlink"] = os.path.islink(p)
            refs = 0
            ref_bytes = 0
            for dp, dn, fn in os.walk(p):
                dn[:] = [d for d in dn if d not in SKIP_DIRS]
                for f in fn:
                    if f == "SKILL.md" and dp == p:
                        continue
                    refs += 1
                    try:
                        ref_bytes += os.path.getsize(os.path.join(dp, f))
                    except OSError:
                        pass
            e["refs_count"] = refs
            e["refs_bytes"] = ref_bytes
            out.append(e)
    return out


def _scan_instruction_file(path: str, scope: str = "global") -> dict | None:
    if not os.path.isfile(path):
        return None
    text = _read(path)
    return {"id": os.path.basename(path), "name": os.path.basename(path), "path": path,
            "scope": scope, "chars": len(text), "est_tokens_per_step": round(len(text) / 4)}


def _scan_mcp_dict(servers: Any, source: str) -> list[dict]:
    out = []
    if not isinstance(servers, dict):
        return out
    for name, s in sorted(servers.items()):
        if not isinstance(s, dict):
            continue
        out.append({
            "id": name, "name": name, "type": s.get("type") or ("remote" if s.get("url") else "local"),
            "disabled": bool(s.get("disabled", False)), "codemode": s.get("codemode"),
            "command": s.get("command"), "url": s.get("url"), "source": source,
        })
    return out


def _scan_generic_root(root: str, scope: str = "global") -> dict:
    root = os.path.abspath(root)
    skills: list[dict] = []
    instructions: list[dict] = []
    mcp: list[dict] = []
    agents: list[dict] = []
    commands: list[dict] = []
    plugins: list[dict] = []
    config_files: list[str] = []
    if not os.path.isdir(root):
        return {"roots": [], "skills": skills, "mcp": mcp, "instructions": instructions,
                "agents": agents, "commands": commands, "plugins": plugins, "config_files": config_files}
    for rel in ("skills", ".agents/skills", ".claude/skills", ".opencode/skills", "claude/skills"):
        d = os.path.join(root, rel)
        for s in _scan_skills_dir(d, scope=scope, source=d):
            if not any(x["path"] == s["path"] for x in skills):
                skills.append(s)
    for rel in ("AGENTS.md", "CLAUDE.md", ".rules", "instructions.md", "instructions/AGENTS.md"):
        e = _scan_instruction_file(os.path.join(root, rel), scope=scope)
        if e:
            instructions.append(e)
    for rel in ("mcp.json", ".mcp.json", "settings.json", "config.json", ".opencode/opencode.json"):
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            continue
        d = _parse_json(p)
        if not d:
            continue
        found = False
        if isinstance(d.get("mcpServers"), dict):
            mcp.extend(_scan_mcp_dict(d["mcpServers"], p))
            found = True
        if isinstance(d.get("mcp"), dict):
            servers = d["mcp"].get("servers") if isinstance(d["mcp"].get("servers"), dict) else d["mcp"]
            mcp.extend(_scan_mcp_dict(servers, p))
            found = True
        if found:
            config_files.append(p)
    for rel in ("agents", "commands", "plugins"):
        d = os.path.join(root, rel)
        if not os.path.isdir(d):
            continue
        for n in sorted(os.listdir(d)):
            p = os.path.join(d, n)
            if rel == "plugins" and os.path.isdir(p):
                plugins.append({"id": n, "name": n, "path": p, "source": p, "scope": scope})
            elif rel == "agents" and os.path.isfile(p) and n.endswith(".md"):
                txt = _read(p)
                agents.append({"id": n[:-3], "name": n[:-3], "path": p, "chars": len(txt), "scope": scope})
            elif rel == "commands" and os.path.isfile(p) and n.endswith(".md"):
                txt = _read(p)
                commands.append({"id": n[:-3], "name": n[:-3], "path": p, "chars": len(txt), "scope": scope})
    # plugin manifests in settings
    return {"roots": [root], "skills": skills, "mcp": _dedupe_by(mcp, "name"), "instructions": instructions,
            "agents": agents, "commands": commands, "plugins": plugins, "config_files": config_files}


def _dedupe_roots(roots: list[str]) -> list[str]:
    out=[]; seen=set()
    for r in roots:
        rp=os.path.realpath(r)
        if rp not in seen:
            seen.add(rp); out.append(r)
    return out


def _dedupe_by(items: list[dict], key: str) -> list[dict]:
    seen = set()
    out = []
    for x in items:
        v = x.get(key)
        if v in seen:
            continue
        seen.add(v)
        out.append(x)
    return out


def _scan_opencode(home: str, root: str | None = None) -> dict:
    cfg_dir = os.environ.get("OPENCODE_CONFIG_DIR") or os.path.join(home, ".config", "opencode")
    if root:
        cfg_dir = root
    data_dir = os.environ.get("OPENCODE_DATA_DIR") or os.path.join(home, ".local", "share", "opencode")
    # config files in this dir (respect precedence order jsonc then json)
    cfg_files = []
    for name in ("opencode.jsonc", "opencode.json"):
        p = os.path.join(cfg_dir, name)
        if os.path.isfile(p):
            cfg_files.append(p)
    if not cfg_files and root and os.path.isfile(root):
        cfg_files = [root]
    data: dict = {}
    for p in cfg_files:
        d = _parse_json(p)
        if d:
            data.update(d)
    mcp = []
    m = data.get("mcp")
    if isinstance(m, dict):
        servers = m.get("servers") if isinstance(m.get("servers"), dict) else m
        mcp = _scan_mcp_dict(servers, cfg_files[-1] if cfg_files else cfg_dir)
    skills: list[dict] = []
    for p in data.get("skills", []) if isinstance(data.get("skills"), list) else []:
        if isinstance(p, str):
            roots = [p] if not p.endswith("SKILL.md") else [os.path.dirname(p)]
            for sd in roots:
                for s in _scan_skills_dir(sd, "global", sd):
                    if not any(x["path"] == s["path"] for x in skills):
                        skills.append(s)
            if os.path.isfile(p):
                # single skill path
                sp = p if p.endswith("SKILL.md") else os.path.join(p, "SKILL.md")
                if os.path.isfile(sp):
                    e = _parse_skill_file(sp); e.update({"scope": "global", "source": p}); skills.append(e)
    if isinstance(data.get("skills"), dict):
        for p in data["skills"].get("paths", []) or []:
            for s in _scan_skills_dir(str(p), "global", str(p)):
                skills.append(s)
    runtime_skills = os.path.join(home, ".local", "share", "ai-agent-token-saver", "runtime", "skills")
    for sd in (os.path.join(cfg_dir, "skills"), runtime_skills):
        for s in _scan_skills_dir(sd, "global", sd):
            if not any(x["path"] == s["path"] for x in skills):
                skills.append(s)
    instructions = []
    for p in data.get("instructions", []) if isinstance(data.get("instructions"), list) else []:
        if isinstance(p, str) and os.path.isfile(p):
            e = _scan_instruction_file(p)
            if e:
                instructions.append(e)
    for name in ("AGENTS.md",):
        e = _scan_instruction_file(os.path.join(cfg_dir, name))
        if e:
            instructions.append(e)
    plugins = []
    for i, p in enumerate(data.get("plugins", []) if isinstance(data.get("plugins"), list) else []):
        if isinstance(p, dict):
            pkg = p.get("package") or p.get("name") or f"plugin-{i}"
            opts = p.get("options")
        else:
            pkg = str(p); opts = None
        plugins.append({"id": str(pkg), "name": str(pkg), "path": str(pkg), "options": opts,
                        "source": cfg_files[-1] if cfg_files else cfg_dir, "scope": "global"})
    agents = []
    for k, v in (data.get("agents") or {}).items() if isinstance(data.get("agents"), dict) else []:
        if isinstance(v, dict):
            agents.append({"id": k, "name": k, "model": v.get("model"), "mode": v.get("mode"),
                           "scope": "global", "path": cfg_files[-1] if cfg_files else cfg_dir})
    commands = []
    if isinstance(data.get("commands"), dict):
        for k, v in data["commands"].items():
            commands.append({"id": str(k), "name": str(k), "path": cfg_files[-1] if cfg_files else cfg_dir,
                             "chars": len(json.dumps(v, ensure_ascii=False))})
    settings = {
        "model": data.get("model"), "update": data.get("update"), "compaction": data.get("compaction"),
        "tool_output": data.get("tool_output"), "policies": len(data.get("policies") or []),
    }
    return {"roots": [cfg_dir, data_dir], "skills": _dedupe_by(skills, "path"), "mcp": mcp,
            "instructions": _dedupe_by(instructions, "path"), "plugins": plugins, "agents": agents,
            "commands": commands, "config_files": cfg_files, "settings": settings}


def _scan_claude(home: str, root: str | None = None) -> dict:
    base = root or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    out = _scan_generic_root(base)
    # Claude also stores MCP servers in ~/.claude.json and CLAUDE.md in the home dir
    extra_cfg = os.path.join(home, ".claude.json")
    if os.path.isfile(extra_cfg):
        d = _parse_json(extra_cfg) or {}
        if isinstance(d.get("mcpServers"), dict):
            out["mcp"] = _dedupe_by(out["mcp"] + _scan_mcp_dict(d["mcpServers"], extra_cfg), "name")
            out["config_files"].append(extra_cfg)
    cl = _scan_instruction_file(os.path.join(home, "CLAUDE.md"))
    if cl:
        out["instructions"].append(cl)
    dm = os.path.join(base, "CLAUDE.md")
    if os.path.isfile(dm) and not any(x["path"] == dm for x in out["instructions"]):
        out["instructions"].append(_scan_instruction_file(dm))
    out["roots"] = _dedupe_roots([base] + out.get("roots", []))
    return out


def _scan_codex(home: str, root: str | None = None) -> dict:
    base = root or os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")
    out = _scan_generic_root(base)
    for rel in ("AGENTS.md", "instructions.md", "config.toml"):
        p = os.path.join(base, rel)
        if not os.path.isfile(p):
            continue
        if rel == "config.toml":
            txt = _read(p)
            out["config_files"].append(p)
            # best-effort TOML scan for mcp_servers sections and model
            model = re.search(r"(?m)^\s*model\s*=\s*[\"']([^\"']+)[\"']", txt)
            if model:
                out.setdefault("settings", {})["model"] = model.group(1)
            for m in re.finditer(r"(?m)^\s*\[mcp_servers\.([^\]]+)\]", txt):
                name = m.group(1).strip().strip('"')
                if not any(x["name"] == name for x in out["mcp"]):
                    out["mcp"].append({"id": name, "name": name, "type": "local", "source": p})
        else:
            e = _scan_instruction_file(p)
            if e and not any(x["path"] == p for x in out["instructions"]):
                out["instructions"].append(e)
    home_agents = os.path.join(home, "AGENTS.md")
    if os.path.isfile(home_agents) and not any(x["path"] == home_agents for x in out["instructions"]):
        out["instructions"].append(_scan_instruction_file(home_agents))
    out["roots"] = _dedupe_roots([base] + out.get("roots", []))
    return out


# name -> (display_name, support, candidate paths relative to home, env override)
AGENT_DEFS: dict[str, tuple[str, str, list[str], str | None]] = {
    "opencode": ("OpenCode", "full", [".config/opencode", ".local/share/opencode"], "OPENCODE_CONFIG_DIR"),
    "claude-code": ("Claude Code", "file-level", [".claude", ".claude.json"], "CLAUDE_CONFIG_DIR"),
    "codex": ("Codex CLI", "file-level", [".codex"], "CODEX_HOME"),
    "openclaw": ("OpenClaw", "file-level", [".openclaw", ".config/openclaw"], "OPENCLAW_HOME"),
    "hermes": ("Hermes", "file-level", [".hermes", ".config/hermes"], "HERMES_HOME"),
    "zcode": ("ZCode", "file-level", [".zcode", ".config/zcode"], "ZCODE_HOME"),
    "zed": ("Zed", "file-level", [".config/zed", ".zed"], "ZED_CONFIG_DIR"),
    "generic": ("Generic agent", "file-level", [], None),
}


def list_adapters() -> list[dict]:
    return [{"id": k, "name": v[0], "support": v[1], "writable": True,
             "full_config_writable": k == "opencode", "hooks_supported": k in ("claude-code", "codex"),
             "env": v[3], "hints": v[2]} for k, v in AGENT_DEFS.items()]


def detect_agents(home: str | None = None) -> list[str]:
    home = os.path.abspath(home or os.path.expanduser("~"))
    found = []
    for aid, (_, _, paths, env) in AGENT_DEFS.items():
        if aid == "generic":
            continue
        if env and os.environ.get(env):
            found.append(aid)
            continue
        if any(os.path.exists(os.path.join(home, p)) for p in paths):
            found.append(aid)
    return found


def scan(agent: str = "auto", home: str | None = None, root: str | None = None) -> dict:
    home = os.path.abspath(home or os.path.expanduser("~"))
    det = detect_agents(home)
    if agent == "auto":
        agent = det[0] if det else "generic"
    if agent not in AGENT_DEFS:
        raise ValueError(f"unknown agent adapter: {agent}")
    if agent == "opencode":
        inv = _scan_opencode(home, root)
    elif agent == "claude-code":
        inv = _scan_claude(home, root)
    elif agent == "codex":
        inv = _scan_codex(home, root)
    else:
        if root:
            roots = [root]
        else:
            _, _, rels, env = AGENT_DEFS[agent]
            if agent == "generic":
                roots = [home]
            elif env and os.environ.get(env):
                roots = [os.environ[env]]
            else:
                roots = [os.path.join(home, r) for r in rels if os.path.exists(os.path.join(home, r))]
                if not roots:
                    roots = [home]
        inv = {"roots": roots, "skills": [], "mcp": [], "instructions": [], "agents": [],
               "commands": [], "plugins": [], "config_files": []}
        for r in roots:
            g = _scan_generic_root(r)
            for k in ("skills", "mcp", "instructions", "agents", "commands", "plugins", "config_files"):
                inv[k].extend(g.get(k, []))
        inv["skills"] = _dedupe_by(inv["skills"], "path")
        inv["mcp"] = _dedupe_by(inv["mcp"], "name")
        inv["instructions"] = _dedupe_by(inv["instructions"], "path")
    name, support, _, _ = AGENT_DEFS[agent]
    return {
        "agent": agent, "name": name, "support": support, "writable": True,
        "full_config_writable": agent == "opencode", "hooks_supported": agent in ("claude-code", "codex"),
        "detected_agents": det, "home": home, "scanned_root": root or (inv.get("roots") or [home])[0],
        "roots": inv.get("roots", []), "config_files": inv.get("config_files", []),
        "skills": inv.get("skills", []), "mcp": inv.get("mcp", []),
        "instructions": inv.get("instructions", []), "plugins": inv.get("plugins", []),
        "agents": inv.get("agents", []), "commands": inv.get("commands", []),
        "settings": inv.get("settings", {}),
    }
