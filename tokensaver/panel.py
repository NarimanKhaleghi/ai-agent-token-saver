"""Optional, read-only local dashboard (stdlib only, loopback + token auth)."""
from __future__ import annotations

import json
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import audit, config, freepool, installer, quota

HTML = """<!doctype html><html><head><meta charset="utf-8"><title>tokensaver panel</title>
<style>body{font:14px system-ui;background:#111;color:#ddd;margin:24px;max-width:960px}pre{background:#1c1c1c;padding:12px;border-radius:8px;overflow:auto}.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.card{background:#181818;border:1px solid #2a2a2a;padding:12px;border-radius:8px}</style></head>
<body><h1>tokensaver <span style="font-size:13px;color:#888">read-only local panel</span></h1>
<div class="grid"><div class="card" id="status"></div><div class="card" id="quota"></div>
<div class="card" id="fleet"></div><div class="card" id="usage"></div></div>
<p style="color:#888">Loopback only, token protected, no secrets or prompt contents shown. Refresh to update.</p>
<script>
const token = new URLSearchParams(location.search).get('token') || '';
async function load(){const r=await fetch('/api/status?token='+encodeURIComponent(token)); if(!r.ok){document.body.innerHTML='403';return} const d=await r.json();
document.getElementById('status').innerHTML='<h3>Status</h3><pre>'+JSON.stringify(d.status,null,2)+'</pre>';
document.getElementById('quota').innerHTML='<h3>Quota</h3><pre>'+JSON.stringify(d.quota,null,2)+'</pre>';
document.getElementById('fleet').innerHTML='<h3>Free models</h3><pre>'+JSON.stringify(d.freepool,null,2)+'</pre>';
document.getElementById('usage').innerHTML='<h3>Fixed context</h3><pre>'+JSON.stringify(d.context,null,2)+'</pre>';}
load();
</script></body></html>"""


def token_file() -> str:
    return os.path.join(config.data_dir(), "panel-token")


def ensure_token() -> str:
    p = token_file()
    os.makedirs(config.data_dir(), mode=0o700, exist_ok=True)
    if os.path.isfile(p):
        t = open(p).read().strip()
        if t:
            return t
    t = secrets.token_urlsafe(24)
    open(p, "w").write(t)
    os.chmod(p, 0o600)
    return t


def _payload() -> dict:
    fp = {"generated_at": None, "policy": None, "counts": {}}
    try:
        reg = json.load(open(os.path.join(config.data_dir(), "free-models.json")))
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
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost", "[::1]"):
                return self._send(403, b"forbidden host", "text/plain")
            u = urlparse(self.path)
            q = parse_qs(u.query)
            supplied = (q.get("token") or [""])[0]
            if not secrets.compare_digest(supplied, token):
                return self._send(403, b"forbidden: token required", "text/plain")
            if u.path == "/api/status":
                return self._send(200, json.dumps(_payload(), ensure_ascii=False, indent=2).encode(), "application/json")
            if u.path == "/":
                return self._send(200, HTML.encode(), "text/html; charset=utf-8")
            return self._send(404, b"not found", "text/plain")

        def log_message(self, *args):
            return

    srv = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/?token={token}"
    print(f"tokensaver panel (read-only) listening on 127.0.0.1:{port}")
    print(f"open: {url}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
