import json
import os
import tempfile
import unittest
from unittest import mock

from tokensaver import adapters, apply_plan, consent, jsonc, planner, skills_audit, usage, verify


class UniversalBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config", "opencode")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(self.data, exist_ok=True)
        self.env = mock.patch.dict(os.environ, {
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "XDG_STATE_HOME": os.path.join(self.home, ".local", "state"),
            "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
            "TOKENSAVER_DATA_DIR": self.data,
            "OPENCODE_CONFIG_DIR": self.cfg,
            "CLAUDE_CONFIG_DIR": os.path.join(self.home, ".claude"),
            "CODEX_HOME": os.path.join(self.home, ".codex"),
        })
        self.env.start()
        os.makedirs(self.data, exist_ok=True)

    def tearDown(self):
        self.env.stop()

    def make_skill(self, root, name, desc, body="# Body\nDo things.\n"):
        d = os.path.join(root, "skills", name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "SKILL.md"), "w") as f:
            f.write(f"---\nname: {name}\ndescription: {desc}\n---\n{body}")
        return d


class OpenCodeFlowTest(UniversalBase):
    def setUp(self):
        super().setUp()
        self.cfgp = os.path.join(self.cfg, "opencode.json")
        with open(self.cfgp, "w") as f:
            json.dump({"model": "opencode-go/deepseek-v4.1-flash",
                       "update": "auto",
                       "instructions": [os.path.join(self.cfg, "AGENTS.md")],
                       "mcp": {"servers": {"demo": {"type": "local", "command": ["echo"]}}},
                       "plugins": [{"package": "/tmp/plugin"}], "agents": {"build": {"model": "x"}}}, f, indent=2)
        with open(os.path.join(self.cfg, "AGENTS.md"), "w") as f:
            f.write("rules\n")
        self.make_skill(self.cfg, "long-skill", "x" * 240)
        self.make_skill(self.cfg, "short-skill", "Short helper.")

    def test_scan_plan_approve_apply_verify_rollback(self):
        sc, us, plan = planner.scan_and_plan("opencode", home=self.home, tier=2)
        self.assertEqual(sc["agent"], "opencode")
        self.assertTrue(sc["writable"])
        self.assertEqual(len(sc["skills"]), 2)
        self.assertEqual(len(sc["mcp"]), 1)
        # unused unknown usage must not auto quarantine
        self.assertFalse(any(it["action"] == "quarantine" for it in plan["items"]))
        actions = {it["id"]: it for it in plan["items"]}
        long_id = "skill:long-skill:shorten-description"
        update_id = "setting:update:notify"
        self.assertIn(long_id, actions)
        self.assertTrue(actions[long_id]["applicable"])
        self.assertIn(update_id, actions)
        ppath = planner.save_plan(plan)
        # apply without approval refuses
        res = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(res["changes"], [])
        self.assertTrue(res["errors"])
        # approve only the description item, apply dry-run does not write
        consent.approve_plan(ppath, items=[long_id])
        dry = apply_plan.apply_plan(ppath, yes=False)
        self.assertEqual(len(dry["changes"]), 1)
        self.assertIn("x" * 200, open(os.path.join(self.cfg, "skills", "long-skill", "SKILL.md")).read())
        res = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(len(res["changes"]), 1)
        txt = open(os.path.join(self.cfg, "skills", "long-skill", "SKILL.md")).read()
        self.assertNotIn("x" * 200, txt)
        # unapproved update item must be untouched
        self.assertEqual(jsonc.loads(open(self.cfgp).read()).get("update"), "auto")
        v = verify.verify_plan(ppath)
        self.assertTrue(v["ok"], v)
        rb = apply_plan.rollback_plan(ppath, yes=True)
        self.assertEqual(len(rb["restored"]), 1)
        self.assertIn("x" * 200, open(os.path.join(self.cfg, "skills", "long-skill", "SKILL.md")).read())

    def test_plan_integrity_and_unknown_agent(self):
        _, _, plan = planner.scan_and_plan("opencode", home=self.home, tier=2)
        ppath = planner.save_plan(plan)
        d = json.load(open(ppath))
        d["items"][0]["action"] = "quarantine"
        json.dump(d, open(ppath, "w"))
        with self.assertRaises(ValueError):
            planner.load_plan(ppath)
        with self.assertRaises(ValueError):
            adapters.scan("does-not-exist", home=self.home)

    def test_explicit_quarantine_and_rollback(self):
        sc = adapters.scan("opencode", home=self.home)
        us = usage._empty("test", True)
        usage.enrich(sc, us)
        plan = planner.build_plan(sc, us, tier=2, days=14, include_quarantine=True)
        item = next(it for it in plan["items"] if it["action"] == "quarantine" and it["name"] == "short-skill")
        ppath = planner.save_plan(plan)
        # not approved -> nothing happens
        res0 = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(res0["changes"], [])
        self.assertTrue(os.path.isdir(os.path.join(self.cfg, "skills", "short-skill")))
        consent.approve_plan(ppath, items=[item["id"]])
        res = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(res["errors"], [], res)
        self.assertFalse(os.path.exists(os.path.join(self.cfg, "skills", "short-skill")))
        self.assertTrue(verify.verify_plan(ppath)["ok"])
        rb = apply_plan.rollback_plan(ppath, yes=True)
        self.assertEqual(rb["errors"], [])
        self.assertTrue(os.path.isdir(os.path.join(self.cfg, "skills", "short-skill")))

    def test_credential_files_never_enter_scan_or_plan(self):
        secret = "super-secret-value-" + "z" * 20
        with open(os.path.join(self.cfg, "auth.json"), "w") as f:
            json.dump({"provider": {"key": secret}}, f)
        sc, us, plan = planner.scan_and_plan("opencode", home=self.home, tier=2)
        blob = json.dumps({"scan": sc, "usage": us, "plan": plan}, ensure_ascii=False)
        self.assertNotIn(secret, blob)

    def test_update_setting_apply(self):
        _, _, plan = planner.scan_and_plan("opencode", home=self.home, tier=1)
        ppath = planner.save_plan(plan)
        consent.approve_plan(ppath, items=["setting:update:notify"])
        res = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(res["errors"], [], res)
        self.assertEqual(jsonc.loads(open(self.cfgp).read()).get("update"), "notify")
        self.assertTrue(verify.verify_plan(ppath)["ok"])


class AdaptersTest(UniversalBase):
    def test_claude_code_scan_and_jsonl_usage(self):
        base = os.path.join(self.home, ".claude")
        os.makedirs(os.path.join(base, "projects"), exist_ok=True)
        self.make_skill(base, "claude-skill", "A Claude skill for reports.")
        with open(os.path.join(base, "CLAUDE.md"), "w") as f:
            f.write("Use concise output.\n")
        with open(os.path.join(self.home, ".claude.json"), "w") as f:
            json.dump({"mcpServers": {"github": {"type": "local", "command": ["npx", "server"]}}}, f)
        with open(os.path.join(base, "projects", "s.jsonl"), "w") as f:
            f.write(json.dumps({"sessionId": "s1", "message": {"usage": {"input_tokens": 100, "output_tokens": 20,
                                                                     "cache_read_input_tokens": 50},
                                                               "content": [{"type": "tool_use", "name": "Skill",
                                                                            "input": {"skill": "claude-skill"}}]}}) + "\n")
            f.write(json.dumps({"sessionId": "s1", "type": "tool", "tool_name": "github__list_issues"}) + "\n")
        sc = adapters.scan("claude-code", home=self.home)
        self.assertEqual(sc["agent"], "claude-code")
        self.assertFalse(sc["writable"])
        self.assertTrue(any(s["id"] == "claude-skill" for s in sc["skills"]))
        self.assertTrue(any(m["name"] == "github" for m in sc["mcp"]))
        us = usage.collect("claude-code", sc)
        self.assertTrue(us["available"])
        self.assertEqual(us["tokens"]["input"], 100)
        usage.enrich(sc, us)
        sk = next(s for s in sc["skills"] if s["id"] == "claude-skill")
        self.assertEqual(sk["usage_calls"], 1)
        plan = planner.build_plan(sc, us, tier=2)
        # Claude adapter supports safe file-level skill/instruction actions, but not MCP config edits
        mcp_actions = [it for it in plan["items"] if it.get("kind") == "mcp" and it.get("action") in consent.ACTIONABLE]
        self.assertTrue(all(not it.get("applicable") for it in mcp_actions))

    def test_codex_and_agent_discovery_and_skills_audit(self):
        base = os.path.join(self.home, ".codex")
        os.makedirs(base, exist_ok=True)
        with open(os.path.join(base, "config.toml"), "w") as f:
            f.write('model = "gpt-test"\n[mcp_servers.docs]\ncommand = "npx docs"\n')
        with open(os.path.join(base, "AGENTS.md"), "w") as f:
            f.write("rules\n")
        sc = adapters.scan("codex", home=self.home)
        self.assertEqual(sc["settings"]["model"], "gpt-test")
        self.assertEqual(sc["mcp"][0]["name"], "docs")
        det = adapters.detect_agents(self.home)
        self.assertIn("codex", det)
        # generic root + openclaw env
        oc = os.path.join(self.tmp, "openclaw")
        self.make_skill(oc, "oc-skill", "An OpenClaw skill.")
        self.env_extra = mock.patch.dict(os.environ, {"OPENCLAW_HOME": oc})
        self.env_extra.start()
        try:
            self.assertIn("openclaw", adapters.detect_agents(self.home))
            sc2 = adapters.scan("openclaw", home=self.home)
            self.assertTrue(sc2["skills"])
        finally:
            self.env_extra.stop()
        audit = skills_audit.audit("codex", home=self.home)
        self.assertEqual(audit["agent"], "codex")
        self.assertIn("skills", audit)

    def test_claude_skill_and_instruction_apply_rollback(self):
        base = os.path.join(self.home, ".claude")
        os.makedirs(base, exist_ok=True)
        self.make_skill(base, "long", "y" * 260)
        with open(os.path.join(base, "CLAUDE.md"), "w") as f:
            f.write("Existing user rules.\n")
        sc, us, plan = planner.scan_and_plan("claude-code", home=self.home, tier=2)
        ppath = planner.save_plan(plan)
        ids = [it["id"] for it in plan["items"] if it["action"] in ("shorten_description", "add_instruction_block")]
        self.assertEqual(len(ids), 2, ids)
        # nothing applied without approval
        r0 = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(r0["changes"], [])
        consent.approve_plan(ppath, items=ids)
        res = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(res["errors"], [], res)
        self.assertEqual(len(res["changes"]), 2)
        skill_txt = open(os.path.join(base, "skills", "long", "SKILL.md")).read()
        self.assertNotIn("y" * 240, skill_txt)
        self.assertIn("# Body", skill_txt)
        self.assertEqual(skill_txt.count("---"), 2)
        self.assertIn("ai-agent-token-saver:start", open(os.path.join(base, "CLAUDE.md")).read())
        self.assertIn("Existing user rules.", open(os.path.join(base, "CLAUDE.md")).read())
        self.assertTrue(verify.verify_plan(ppath)["ok"])
        rb = apply_plan.rollback_plan(ppath, yes=True)
        self.assertEqual(rb["errors"], [], rb)
        self.assertIn("Existing user rules.\n", open(os.path.join(base, "CLAUDE.md")).read())
        self.assertNotIn("ai-agent-token-saver:start", open(os.path.join(base, "CLAUDE.md")).read())

if __name__ == "__main__":
    unittest.main()
