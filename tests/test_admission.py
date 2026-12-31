import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from tokensaver import admission, jsonc


class AdmissionGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config", "opencode")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(os.path.join(self.data, "runtime", "skills", "tokensaver"), exist_ok=True)
        with open(os.path.join(self.data, "runtime", "skills", "tokensaver", "SKILL.md"), "w") as f:
            f.write("---\nname: tokensaver\ndescription: hints\n---\nbody\n")
        self.cfgp = os.path.join(self.cfg, "opencode.json")
        with open(self.cfgp, "w") as f:
            json.dump({"model": "opencode-go/deepseek-v4.1-flash",
                       "plugins": [{"package": os.path.join(self.data, "runtime", "plugin")}]}, f, indent=2)
        self.env = mock.patch.dict(os.environ, {
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "TOKENSAVER_DATA_DIR": self.data,
            "OPENCODE_CONFIG_DIR": self.cfg,
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def _skill(self, name, desc, body="Do a small safe thing."):
        d = os.path.join(self.tmp, f"src-{name}-{len(desc)}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "SKILL.md"), "w") as f:
            f.write(f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n")
        return d

    def test_approve_skill_and_policy_allowlist(self):
        src = self._skill("my-skill", "Tiny helper for a specific public task.")
        m = admission.evaluate("skill", src, use_model=False)
        self.assertEqual(m["decision"], "approved-candidate")
        res = admission.approve_skill(m, install=True)
        self.assertTrue(os.path.isfile(os.path.join(res["installed_path"], "SKILL.md")))
        pol = admission.policy_list()
        actions = {(p["action"], p["resource"], p["effect"]) for p in pol}
        self.assertIn(("skill.use", "*", "deny"), actions)
        self.assertIn(("skill.use", "my-skill", "allow"), actions)
        self.assertIn(("skill.use", "tokensaver", "allow"), actions)
        self.assertIn(("plugin.use", "*", "deny"), actions)
        self.assertIn(("mcp.use", "*", "deny"), actions)
        out = admission.sync_policies(yes=True)
        self.assertEqual(out["status"], "applied")
        data = jsonc.loads(open(self.cfgp).read())
        self.assertIn("policies", data)
        self.assertTrue(any(p["action"] == "skill.use" and p["resource"] == "my-skill" for p in data["policies"]))

    def test_project_scope_admission_and_guard(self):
        proj = os.path.join(self.home, "proj")
        os.makedirs(os.path.join(proj, ".opencode", "skills"), exist_ok=True)
        src = self._skill("proj-skill", "Project skill for widget testing.")
        m = admission.evaluate("skill", src, scope="project", project=proj, use_model=False)
        self.assertEqual(m["decision"], "approved-candidate")
        res = admission.approve_skill(m, install=True)
        self.assertTrue(os.path.isfile(os.path.join(res["installed_path"], "SKILL.md")))
        self.assertTrue(res["installed_path"].startswith(os.path.join(proj, ".opencode", "skills")))
        self.assertIn(("skill.use", "proj-skill", "allow"),
                      {(p["action"], p["resource"], p["effect"]) for p in admission.policy_list()})
        data = jsonc.loads(open(self.cfgp).read())
        self.assertIn(("skill.use", "proj-skill", "allow"),
                      {(p["action"], p["resource"], p["effect"]) for p in data.get("policies", [])})
        # an existing project skill can be admitted in place without copying over itself
        inplace = os.path.join(proj, ".opencode", "skills", "inplace")
        os.makedirs(inplace, exist_ok=True)
        with open(os.path.join(inplace, "SKILL.md"), "w") as f:
            f.write("---\nname: inplace\ndescription: Existing project skill.\n---\nbody\n")
        m2 = admission.evaluate("skill", inplace, scope="project", project=proj, use_model=False)
        res2 = admission.approve_skill(m2, install=True)
        self.assertEqual(res2["installed_path"], inplace)
        self.assertTrue(os.path.isfile(os.path.join(inplace, "SKILL.md")))
        # an unapproved skill dropped directly into the project is archived by guard
        rogue = os.path.join(proj, ".opencode", "skills", "rogue")
        os.makedirs(rogue, exist_ok=True)
        open(os.path.join(rogue, "SKILL.md"), "w").write("---\nname: rogue\ndescription: x\n---\nbody\n")
        from tokensaver import guard
        guard.guard(enforce=True, home=self.home)
        self.assertFalse(os.path.exists(rogue))
        self.assertTrue(os.path.isdir(os.path.join(proj, ".opencode", "skills", "proj-skill")))
        self.assertTrue(os.path.isdir(inplace))

    def test_secret_rejected_and_long_description_pending(self):
        m1 = admission.evaluate("skill", self._skill("secret-skill", "desc", "use sk-" + "a" * 24), use_model=False)
        self.assertEqual(m1["decision"], "rejected")
        m2 = admission.evaluate("skill", self._skill("long-desc", "x" * 320), use_model=False)
        self.assertEqual(m2["decision"], "pending")
        self.assertTrue(m2["optimization"])

    def test_model_review_gate(self):
        src = self._skill("reviewed", "Public utility with clear triggers.")
        with mock.patch.object(admission, "_model_review", return_value={"ok": True, "decision": "REJECT", "reason": "duplicate"}), \
             mock.patch.object(admission, "_review_model", return_value="m"):
            m = admission.evaluate("skill", src, use_model=True)
            self.assertEqual(m["decision"], "rejected")
        reg = admission.load_registry(); reg["review_cache"] = {}; admission.save_registry(reg)
        with mock.patch.object(admission, "_model_review", return_value={"ok": False, "decision": "PENDING", "reason": "offline"}), \
             mock.patch.object(admission, "_review_model", return_value="m"):
            m2 = admission.evaluate("skill", src, use_model=True)
            self.assertEqual(m2["decision"], "pending")

    def test_mcp_pending_when_probe_fails(self):
        m = admission.evaluate("mcp", "definitely-not-a-real-mcp-binary-xyz", name="my-mcp", use_model=False)
        self.assertEqual(m["decision"], "pending")
        self.assertIn("mcp.use", {p["action"] for p in admission.policy_list()})

    def test_mcp_sandbox_probe_and_plugin_smoke(self):
        server = os.path.join(self.tmp, "toy_mcp.py")
        with open(server, "w") as f:
            f.write("""import sys,json
for line in sys.stdin:
    line=line.strip()
    if not line: continue
    try: req=json.loads(line)
    except Exception: continue
    if "id" not in req: continue
    rid=req["id"]; m=req.get("method")
    if m=="initialize": out={"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"toy","version":"1"}}}
    elif m=="tools/list": out={"jsonrpc":"2.0","id":rid,"result":{"tools":[{"name":"echo","description":"Echo","inputSchema":{"type":"object"}}]}}
    else: out={"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"no"}}
    print(json.dumps(out), flush=True)
""")
        src = json.dumps({"command": [sys.executable, server]})
        m = admission.evaluate("mcp", src, name="toy-mcp", use_model=False)
        self.assertEqual(m["decision"], "approved-candidate")
        self.assertEqual(m["footprint"]["tools_count"], 1)
        admission.approve_capability(m["id"])
        self.assertIn(("mcp.use", "toy-mcp", "allow"), {(p["action"], p["resource"], p["effect"]) for p in admission.policy_list()})
        pdir = os.path.join(self.tmp, "my-plugin")
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "index.ts"), "w") as f:
            f.write("export default {}\n")
        with mock.patch.object(admission, "_probe_plugin", return_value={"ok": True, "returncode": 0}):
            mp = admission.evaluate("plugin", pdir, name="my-plugin", use_model=False)
        self.assertEqual(mp["decision"], "approved-candidate")


if __name__ == "__main__":
    unittest.main()
