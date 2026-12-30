"""Progressive capability discovery: compact skill index + on-demand stdio MCP calls.

Keeping the top-level OpenCode tool schema static preserves prompt-cache prefixes. Models discover
skills/MCP tools via this small CLI and load only the needed description/schema on demand.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from typing import Any

from . import config, admission


def _parse_skill(path: str) -> dict:
    try:
        with open(path, errors="ignore") as f:
            text = f.read()
    except OSError:
        return {}
    name = os.path.basename(os.path.dirname(path))
    desc = ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            for line in text[3:end].splitlines():
                if line.lower().startswith("name:"):
                    name = line.split(":", 1)[1].strip().strip("'\"") or name
                elif line.lower().startswith("description:"):
                    desc = line.split(":", 1)[1].strip().strip("'\"")
    return {"name": name, "description": desc, "path": path,
            "source": "installed" if ".agents" not in path or "skills-hub" not in path else "hub"}


def index_skills() -> list[dict]:
    roots = [
        os.path.join(config.opencode_config_dir(), "skills"),
        os.path.join(config.runtime_dir(), "skills"),
        os.path.expanduser("~/.agents/skills-hub/skills"),
    ]
    seen: dict[str, dict] = {}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            d = os.path.join(root, name)
            p = os.path.join(d, "SKILL.md")
            if os.path.isfile(p):
                info = _parse_skill(p)
                if info and info["name"] not in seen:
                    seen[info["name"]] = info
    return list(seen.values())


def search_skills(query: str, limit: int = 5) -> list[dict]:
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1]
    scored = []
    for s in index_skills():
        hay = (s["name"] + " " + s["description"]).lower()
        score = sum(2 if w in s["name"].lower() else (1 if w in hay else 0) for w in words)
        if score:
            scored.append((score, s))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    out = []
    for _, s in scored[:max(1, min(limit, 20))]:
        d = s["description"]
        out.append({"name": s["name"], "description": (d[:140] + "…") if len(d) > 140 else d,
                    "path": s["path"], "source": s["source"]})
    return out


def show_skill(name: str, max_chars: int = 12000) -> dict:
    for s in index_skills():
        if s["name"] == name:
            text = open(s["path"], errors="ignore").read()
            return {"name": name, "path": s["path"], "content": text[:max_chars],
                    "truncated": len(text) > max_chars}
    raise KeyError(name)


class MCPStdio:
    """Minimal, ephemeral stdio MCP client (initialize -> tools/list/call -> terminate)."""

    def __init__(self, command: list[str], timeout: float = 30.0, env: dict | None = None):
        self.command = command
        self.timeout = timeout
        self.env = env
        self.proc: subprocess.Popen | None = None
        self._id = 0

    def __enter__(self):
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=self.env, start_new_session=True,
        )
        return self

    def __exit__(self, *exc):
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        return False

    def _send(self, obj: dict) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _read_until(self, want_id: int) -> dict:
        import select
        assert self.proc and self.proc.stdout
        deadline = __import__("time").monotonic() + self.timeout
        while True:
            remaining = deadline - __import__("time").monotonic()
            if remaining <= 0:
                raise TimeoutError("MCP response timeout")
            r, _, _ = select.select([self.proc.stdout], [], [], remaining)
            if not r:
                raise TimeoutError("MCP response timeout")
            line = self.proc.stdout.readline()
            if not line:
                err = ""
                try:
                    err = self.proc.stderr.read(300) if self.proc.stderr else ""
                except Exception:
                    pass
                raise RuntimeError(f"MCP server exited before response ({err[:160]})")
            line = line.strip()
            if not line:
                continue
            # tolerate Content-Length framing if a server emits headers
            if line.lower().startswith("content-length:"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("id") == want_id:
                if "error" in obj:
                    raise RuntimeError("MCP error: " + str(obj["error"])[:240])
                return obj

    def request(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        return self._read_until(rid)

    def initialize(self) -> dict:
        r = self.request("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "tokensaver", "version": "1.0"},
        })
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r

    def describe(self) -> dict:
        init = self.initialize()
        tools = list(self.request("tools/list").get("result", {}).get("tools", []))
        return {"initialize": init.get("result", {}), "tools": tools}

    def list_tools(self) -> list[dict]:
        self.initialize()
        return list(self.request("tools/list").get("result", {}).get("tools", []))

    def call_tool(self, name: str, arguments: dict) -> Any:
        self.initialize()
        return self.request("tools/call", {"name": name, "arguments": arguments}).get("result")


def probe_mcp(command: list[str], timeout: float = 15.0) -> dict:
    """Run a stdio MCP server in a scrubbed temp HOME and return its real tool footprint."""
    import tempfile, shutil
    tmp = tempfile.mkdtemp(prefix="ts-mcp-probe-")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp,
           "XDG_CONFIG_HOME": os.path.join(tmp, ".config"),
           "XDG_DATA_HOME": os.path.join(tmp, ".local", "share"),
           "LANG": os.environ.get("LANG", "C.UTF-8")}
    try:
        with MCPStdio(command, timeout=timeout, env=env) as c:
            d = c.describe()
        tools = d["tools"]
        schemas = [json.dumps(t, ensure_ascii=False) for t in tools]
        init = d.get("initialize") or {}
        return {
            "ok": True,
            "tools_count": len(tools),
            "schema_chars_total": sum(len(x) for x in schemas),
            "max_tool_schema_chars": max((len(x) for x in schemas), default=0),
            "server_instructions_chars": len(str(init.get("instructions") or "")),
            "tools": [{"name": t.get("name"), "schema_chars": len(x)} for t, x in zip(tools, schemas)],
        }
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def mcp_list(command: list[str], timeout: float = 30.0) -> list[dict]:
    with MCPStdio(command, timeout=timeout) as c:
        tools = c.list_tools()
    out = []
    for t in tools:
        schema = json.dumps(t, ensure_ascii=False)
        out.append({"name": t.get("name"), "description": (t.get("description") or "")[:200],
                    "schema_chars": len(schema)})
    return out


def mcp_inspect(command: list[str], tool: str, timeout: float = 30.0) -> dict:
    with MCPStdio(command, timeout=timeout) as c:
        for t in c.list_tools():
            if t.get("name") == tool:
                return t
    raise KeyError(tool)


def mcp_call(command: list[str], tool: str, arguments: dict, timeout: float = 60.0) -> Any:
    with MCPStdio(command, timeout=timeout) as c:
        return c.call_tool(tool, arguments)


def approved_mcp_catalog() -> list[dict]:
    reg = admission.load_registry()
    out = []
    for e in reg.get("capabilities", {}).values():
        if e.get("kind") == "mcp" and e.get("status") == "approved":
            try:
                with open(e["manifest"]) as f:
                    m = json.load(f)
                out.append({"name": m.get("name"), "spec": m.get("spec")})
            except Exception:
                pass
    return out
