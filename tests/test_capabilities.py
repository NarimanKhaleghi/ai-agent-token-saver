import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from tokensaver import capabilities


TOY_SERVER = r'''
import sys, json
for line in sys.stdin:
    line=line.strip()
    if not line: continue
    try: req=json.loads(line)
    except Exception: continue
    if "id" not in req: continue
    rid=req["id"]; m=req.get("method")
    if m=="initialize":
        out={"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"toy","version":"1"}}}
    elif m=="tools/list":
        out={"jsonrpc":"2.0","id":rid,"result":{"tools":[{"name":"echo","description":"Echo text","inputSchema":{"type":"object","properties":{"text":{"type":"string"}}}}]}}
    elif m=="tools/call":
        args=req.get("params",{}).get("arguments",{})
        out={"jsonrpc":"2.0","id":rid,"result":{"content":[{"type":"text","text":str(args.get("text",""))}]}}
    else:
        out={"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"no"}}
    sys.stdout.write(json.dumps(out)+"\n"); sys.stdout.flush()
'''


class CapabilitiesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config", "opencode")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(os.path.join(self.cfg, "skills", "demo-skill"), exist_ok=True)
        with open(os.path.join(self.cfg, "skills", "demo-skill", "SKILL.md"), "w") as f:
            f.write("---\nname: demo-skill\ndescription: Demo helper for widget testing\n---\n# Body\nDo it.\n")
        self.env = mock.patch.dict(os.environ, {
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "TOKENSAVER_DATA_DIR": self.data,
            "OPENCODE_CONFIG_DIR": self.cfg,
        })
        self.env.start()
        self.server = os.path.join(self.tmp, "toy_mcp.py")
        with open(self.server, "w") as f:
            f.write(TOY_SERVER)

    def tearDown(self):
        self.env.stop()

    def test_skill_search_and_show(self):
        res = capabilities.search_skills("widget demo", limit=2)
        self.assertEqual(res[0]["name"], "demo-skill")
        shown = capabilities.show_skill("demo-skill")
        self.assertIn("Do it.", shown["content"])

    def test_lazy_stdio_mcp_list_inspect_call(self):
        cmd = [sys.executable, self.server]
        tools = capabilities.mcp_list(cmd)
        self.assertEqual(tools[0]["name"], "echo")
        self.assertGreater(tools[0]["schema_chars"], 10)
        t = capabilities.mcp_inspect(cmd, "echo")
        self.assertEqual(t["name"], "echo")
        r = capabilities.mcp_call(cmd, "echo", {"text": "hello"})
        self.assertIn("hello", json.dumps(r))


if __name__ == "__main__":
    unittest.main()
