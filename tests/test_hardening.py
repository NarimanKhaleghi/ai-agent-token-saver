import hashlib
import json
import os
import tempfile
import unittest
from unittest import mock

from tokensaver import bench, config, guard, jsonc, managed, profiles


class GuardHardeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.tmp, "data")
        self.cfg = os.path.join(self.home, ".config", "opencode")
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(self.data, exist_ok=True)
        self.env = mock.patch.dict(os.environ, {
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
            "TOKENSAVER_DATA_DIR": self.data,
            "OPENCODE_CONFIG_DIR": self.cfg,
        })
        self.env.start()
        self.cfg_file = os.path.join(self.cfg, "opencode.json")
        self.tb = {
            "version": 1,
            "removed_providers": ["old"],
            "removed_mcp_servers": ["figma"],
            "removed_skill_ids": ["old-skill"],
            "removed_paths": [".agents/skills", ".local/share/old"],
            "enforce_empty_mcp": True,
            "fallback_model": "opencode-go/kimi-k3.2-flash",
            "stale_agents_md_sha256": hashlib.sha256(b"stale").hexdigest(),
            "clean_agents_md": ".local/share/ai-agent-token-saver/runtime/AGENTS.clean.md",
        }
        os.makedirs(os.path.join(self.home, ".local/share/ai-agent-token-saver/runtime"), exist_ok=True)
        with open(os.path.join(self.home, self.tb["clean_agents_md"]), "w") as f:
            f.write("clean\n")
        with open(os.path.join(self.data, "tombstones.json"), "w") as f:
            json.dump(self.tb, f)

    def tearDown(self):
        self.env.stop()

    def test_preserves_new_mcp_and_removes_only_tombstoned(self):
        with open(self.cfg_file, "w") as f:
            json.dump({"mcp": {"servers": {"figma": {"type": "remote"}, "new-one": {"type": "local"}}}}, f)
        res = guard.guard(enforce=True, home=self.home)
        data = json.load(open(self.cfg_file))
        self.assertNotIn("figma", data["mcp"]["servers"])
        self.assertIn("new-one", data["mcp"]["servers"])
        self.assertTrue(any(a["type"] == "removed-mcp" for a in res["actions"]))

    def test_creates_empty_container_when_missing(self):
        with open(self.cfg_file, "w") as f:
            json.dump({"model": "old/x"}, f)
        guard.guard(enforce=True, home=self.home)
        data = json.load(open(self.cfg_file))
        self.assertEqual(data["mcp"], {"servers": {}})
        self.assertEqual(data["model"], "opencode-go/kimi-k3.2-flash")

    def test_preserves_new_skills_and_restores_stale_agents(self):
        skills = os.path.join(self.home, ".agents", "skills")
        os.makedirs(os.path.join(skills, "old-skill"), exist_ok=True)
        os.makedirs(os.path.join(skills, "new-skill"), exist_ok=True)
        with open(os.path.join(self.cfg, "AGENTS.md"), "w") as f:
            f.write("stale")
        guard.guard(enforce=True, home=self.home)
        self.assertFalse(os.path.exists(os.path.join(skills, "old-skill")))
        self.assertTrue(os.path.isdir(os.path.join(skills, "new-skill")))
        self.assertEqual(open(os.path.join(self.cfg, "AGENTS.md")).read(), "clean\n")


class ManagedPreExistingTest(unittest.TestCase):
    def test_preexisting_array_items_preserved(self):
        text = json.dumps({
            "plugins": [{"package": "/p", "options": {"profile": "balanced"}}],
            "instructions": ["/i.txt"],
            "skills": ["/s"],
        }, indent=2)
        prof = profiles.load_profile("balanced")
        new_text, entries, changes = managed.compute_install(text, prof, "/p", "/i.txt", "/s", "/c")
        self.assertIn('"plugins"', new_text)
        restored, report = managed.compute_uninstall(new_text, entries)
        data = jsonc.loads(restored)
        self.assertEqual(data["plugins"], json.loads(text)["plugins"])
        self.assertEqual(data["instructions"], ["/i.txt"])
        self.assertEqual(data["skills"], ["/s"])
        actions = {r["id"]: r["action"] for r in report}
        self.assertEqual(actions["plugin-registration"], "pre-existing-preserved")
        self.assertEqual(actions["instructions-file"], "pre-existing-preserved")
        self.assertEqual(actions["skills-path"], "pre-existing-preserved")

    def test_preexisting_modified_plugin_restored(self):
        prev = {"package": "/p", "options": {"profile": "custom"}}
        text = json.dumps({"plugins": [prev]}, indent=2)
        prof = profiles.load_profile("balanced")
        new_text, entries, _ = managed.compute_install(text, prof, "/p", None, None, "/c")
        restored, report = managed.compute_uninstall(new_text, entries)
        data = jsonc.loads(restored)
        self.assertEqual(data["plugins"], [prev])
        self.assertTrue(any(r["action"] == "restored-previous" for r in report))


class ProfileStrictnessTest(unittest.TestCase):
    def test_schema_alignment(self):
        p = profiles.load_profile("balanced")
        for mutation in (
            lambda x: x["plugin"]["tool_result_shaping"].__setitem__("min_bytes", 10),
            lambda x: x["plugin"]["history_ccr"].__setitem__("store_retention_hours", 0),
            lambda x: x["config"]["compaction"].__setitem__("buffer", "abc%"),
            lambda x: x["free_pool"].__setitem__("extra", 1),
            lambda x: x.__setitem__("agents", {"bad": {"permissions": [{"action": "x"}]}}),
        ):
            import copy
            q = copy.deepcopy(p)
            mutation(q)
            with self.assertRaises(profiles.ProfileError):
                profiles.validate_profile(q)


class PricingTest(unittest.TestCase):
    def test_cost_estimate_and_free_model(self):
        from tokensaver import pricing
        with mock.patch.object(pricing, "catalog", return_value={}):
            d = pricing.estimate("opencode-go/deepseek-v4.1-flash#low",
                                 {"input": 1_000_000, "cache_read": 1_000_000, "output": 1_000_000, "reasoning": 0})
            self.assertAlmostEqual(d["usd"], 0.15 + 0.003 + 0.60, places=5)
            self.assertAlmostEqual(d["usd_worst_multiplier"], d["usd"] * 2.0, places=5)
            free = pricing.estimate("opencode/deepseek-v4.1-flash-free#low", {"input": 1000, "output": 1000})
            self.assertEqual(free["usd"], 0.0)
        # live catalog shape
        cat = {"deepseek-v4.1-flash": {"cost": {"text": {"input": {"price": 0.2, "cache": {"read": 0.01}},
                                                            "output": {"price": 1.0}},
                                                  "multipliers": [{"factor": 3}]}}}
        with mock.patch.object(pricing, "catalog", return_value=cat):
            d = pricing.estimate("opencode-go/deepseek-v4.1-flash#high", {"input": 1_000_000, "cache_read": 1_000_000,
                                                                          "output": 0, "reasoning": 0})
            self.assertAlmostEqual(d["usd"], 0.21, places=5)
            self.assertAlmostEqual(d["max_multiplier"] if "max_multiplier" in d else d["multiplier_max"], 3.0)


class RealRepoManifestTest(unittest.TestCase):
    def test_manifest_has_15_tasks_three_repos(self):
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "benchmarks", "real_repos.json")
        with open(p) as f:
            data = json.load(f)
        tasks = data["tasks"]
        self.assertEqual(len(tasks), 15)
        self.assertEqual(len({t["id"] for t in tasks}), 15)
        self.assertEqual({t["repo"] for t in tasks}, {"opencode-hotkeys", "research-os", "tinyasr-obsidian-plugin"})
        for t in tasks:
            self.assertTrue(t["prompt"].startswith("Read-only task."))
            self.assertTrue(t["expected"])


class BenchBreakerTest(unittest.TestCase):
    def test_paid_fail_closed_when_quota_unavailable(self):
        with mock.patch.object(bench, "_quota_snapshot", return_value={"ok": False}):
            res = bench.run_log_benchmark(["opencode-go/deepseek-v4.1-flash#low"], ["observe"])
        self.assertIsNotNone(res["aborted"])
        self.assertIn("fail-closed", res["aborted"])
        self.assertEqual(res["results"], [])

    def test_l2_paid_fail_closed_when_quota_unavailable(self):
        with mock.patch.object(bench, "_quota_snapshot", return_value={"ok": False}):
            res = bench.run_l2_multiturn(["opencode-go/deepseek-v4.1-flash#low"], ["l2-only"])
        self.assertIsNotNone(res["aborted"])
        self.assertEqual(res["results"], [])


if __name__ == "__main__":
    unittest.main()
