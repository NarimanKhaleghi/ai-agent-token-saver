import json
import os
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

    def test_mcp_is_quarantined_pending_by_default(self):
        m = admission.evaluate("mcp", "my-server", name="my-mcp", use_model=False)
        self.assertEqual(m["decision"], "pending")
        self.assertIn("mcp.use", {p["action"] for p in admission.policy_list()})


if __name__ == "__main__":
    unittest.main()
