"""Optional, read-only local dashboard (stdlib only, loopback + token auth)."""
from __future__ import annotations

import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import audit, config, installer, quota

HTML = """<!doctype html><html><head><meta charset="utf-8"><title>tokensaver panel</title>
<style>body{font:14px system-ui;background:#111;color:#ddd;margin:24px;max-width:960px}pre{background:#1c1c1c;padding:12px;border-radius:8px;overflow:auto}.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.card{background:#181818;border:1px solid #2a2a2a;padding:12px;border-radius:8px}</style></head>
<body><h1>tokensaver <span style="font-size:13px;color:#888">read-only local panel</span></h1>
<div class="grid"><div class="card" id="status"></div><div class="card" id="quota"></div>
<div class="card" id="fleet"></div><div class="card" id="usage"></div></div>
<p style="color:#888">Loopback only, token protected, no secrets or prompt contents shown. Refresh to update.</p>
<script>
async function load(){const r=await fetch('/api/status'); if(!r.ok){document.body.textContent='403';return} const d=await r.json();
function set(id,title,obj){const el=document.getElementById(id);el.textContent='';const h=document.createElement('h3');h.textContent=title;el.appendChild(h);const pre=document.createElement('pre');pre.textContent=JSON.stringify(obj,null,2);el.appendChild(pre);}
set('status','Status',d.status);set('quota','Quota',d.quota);set('fleet','Free models',d.freepool);set('usage','Fixed context',d.context);}
load();
</script></body></html>"""


def token_file() -> str:
    return os.path.join(config.data_dir(), "panel-token")


def ensure_token() -> str:
    p = token_file()
    os.makedirs(config.data_dir(), mode=0o700, exist_ok=True)
    if os.path.isfile(p):
        with open(p) as f:
            t = f.read().strip()
        if t:
            return t
    t = secrets.token_urlsafe(24)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(t)
    return t


def _payload() -> dict:
    fp = {"generated_at": None, "policy": None, "counts": {}}
    try:
        with open(os.path.join(config.data_dir(), "free-models.json")) as f:
            reg = json.load(f)
        counts: dict[str, int] = {}
        for m in reg.get("models", []):
            counts[m.get("status", "?")] = counts.get(m.get("status", "?"), 0) + 1
        fp = {"generated_at": reg.get("generated_at"), "policy": reg.get("policy"), "counts": counts}
    except Exception:
        pass
    try:
        a = audit.audit()
        ctx = {
            "skills": a.get("skills_opencode_dir", {}).get("count"),
            "skills_desc_chars": a.get("skills_opencode_dir", {}).get("desc_chars_total"),
            "mcp_servers": [s["name"] for s in a.get("mcp_servers", [])],
            "instructions": a.get("instruction_files", []),
        }
    except Exception as e:
        ctx = {"error": str(e)}
    return {"status": installer.status(), "quota": quota.fetch_usage().to_dict(), "freepool": fp, "context": ctx}


def serve(host: str = "127.0.0.1", port: int = 47800) -> int:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("refusing to bind non-loopback host")
    token = ensure_token()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _cookie_token(self) -> str:
            raw = self.headers.get("Cookie", "")
            for part in raw.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    if k == "tokensaver_token":
                        return v
            return ""

        def _authorized(self, q: dict) -> bool:
            supplied = self.headers.get("X-AI Agent Token Saver-Token", "") or (q.get("token") or [""])[0] or self._cookie_token()
            return bool(supplied) and secrets.compare_digest(supplied, token)

        def do_GET(self):
            host = self.headers.get("Host", "")
            host_only = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
            if host_only not in ("127.0.0.1", "localhost", "[::1]"):
                return self._send(403, b"forbidden host", "text/plain")
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/healthz":
                return self._send(200, b"ok", "text/plain")
            if not self._authorized(q):
                return self._send(403, b"forbidden: token required", "text/plain")
            if u.path == "/api/status":
                return self._send(200, json.dumps(_payload(), ensure_ascii=False, indent=2).encode(), "application/json")
            if u.path == "/":
                extra = {}
                supplied = (q.get("token") or [""])[0]
                if supplied and secrets.compare_digest(supplied, token):
                    extra["Set-Cookie"] = f"tokensaver_token={token}; HttpOnly; SameSite=Strict; Path=/"
                return self._send(200, HTML.encode(), "text/html; charset=utf-8", extra)
            return self._send(404, b"not found", "text/plain")

        def log_message(self, *args):
            return

    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"tokensaver panel (read-only) listening on {host}:{port}")
    print("open: http://%s:%d/?token=<from panel-token file>" % (host, port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
