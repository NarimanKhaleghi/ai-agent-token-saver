import copy
import json
import unittest

from tokensaver import jsonc, managed, profiles


BASE = """// user config with comments
{
  "$schema": "https://opencode.ai/config.json",
  "model": "my/provider#high",
  "mcp": {
    "servers": {
      "keep": { "type": "remote", "url": "https://x/mcp" },
    },
  },
  /* my plugins */
  "plugins": [
    "existing-plugin",
    { "package": "/opt/other", "options": { "x": 1 } },
  ],
  "compaction": {
    "auto": true,
  },
}
"""

PROFILE = profiles.load_profile("balanced")


class ManagedTest(unittest.TestCase):
    def test_install_uninstall_roundtrip_bytes(self):
        new_text, entries, changes = managed.compute_install(
            BASE, PROFILE, "/data/runtime/plugin", "/data/runtime/instructions.md", "/data/runtime/skills", "/cfg/opencode.json"
        )
        data = jsonc.loads(new_text)
        self.assertEqual(data["model"], "my/provider#high")  # profile model null -> keep
        self.assertIn("existing-plugin", data["plugins"])
        self.assertTrue(any(isinstance(x, dict) and x.get("package") == "/data/runtime/plugin" for x in data["plugins"]))
        self.assertEqual(data["instructions"], ["/data/runtime/instructions.md"])
        self.assertEqual(data["skills"], ["/data/runtime/skills"])
        self.assertEqual(data["update"], "notify")
        self.assertEqual(data["compaction"], {"auto": True, "keep": {"tokens": 24000}, "buffer": "20%"})
        self.assertEqual(data["tool_output"], {"max_lines": 1500, "max_bytes": 40960})
        self.assertIn("// user config with comments", new_text)
        self.assertIn("/* my plugins */", new_text)

        restored, report = managed.compute_uninstall(new_text, entries)
        self.assertEqual(jsonc.loads(restored), jsonc.loads(BASE))
        self.assertNotIn("/data/runtime/plugin", restored)
        self.assertNotIn("instructions", jsonc.loads(restored))
        # comments preserved through roundtrip
        self.assertIn("// user config with comments", restored)
        self.assertIn("/* my plugins */", restored)

    def test_uninstall_preserves_user_modified_key(self):
        new_text, entries, _ = managed.compute_install(BASE, PROFILE, "/data/runtime/plugin", None, None, "/cfg/opencode.json")
        modified = jsonc.set_object_key(new_text, ["update"], "disable")
        restored, report = managed.compute_uninstall(modified, entries)
        data = jsonc.loads(restored)
        self.assertEqual(data["update"], "disable")  # user's value kept
        actions = {r["id"]: r["action"] for r in report}
        self.assertEqual(actions["config:update"], "user-modified-preserved")
        # plugin entry still removed
        self.assertNotIn("/data/runtime/plugin", restored)

    def test_uninstall_preserves_user_modified_array_item(self):
        new_text, entries, _ = managed.compute_install(BASE, PROFILE, "/data/runtime/plugin", None, None, "/cfg/opencode.json")
        edited = new_text.replace('"profile": "balanced"', '"profile": "custom-by-user"')
        restored, report = managed.compute_uninstall(edited, entries)
        self.assertIn("custom-by-user", restored)
        actions = {r["id"]: r["action"] for r in report}
        self.assertEqual(actions["plugin-registration"], "user-modified-preserved")

    def test_repair(self):
        new_text, entries, _ = managed.compute_install(BASE, PROFILE, "/data/runtime/plugin", "/data/runtime/instructions.md", None, "/cfg/opencode.json")
        broken = jsonc.array_remove(new_text, ["plugins"], lambda v: isinstance(v, dict) and v.get("package") == "/data/runtime/plugin")
        broken = jsonc.array_remove(broken, ["instructions"], lambda v: v == "/data/runtime/instructions.md")
        fixed, report = managed.repair_missing(broken, entries)
        data = jsonc.loads(fixed)
        self.assertTrue(any(isinstance(x, dict) and x.get("package") == "/data/runtime/plugin" for x in data["plugins"]))
        self.assertEqual(data["instructions"], ["/data/runtime/instructions.md"])

    def test_reinstall_idempotent(self):
        once, entries, ch1 = managed.compute_install(BASE, PROFILE, "/data/runtime/plugin", None, None, "/cfg/opencode.json")
        twice, entries2, ch2 = managed.compute_install(once, PROFILE, "/data/runtime/plugin", None, None, "/cfg/opencode.json")
        self.assertEqual(once, twice)
        self.assertEqual(ch2, [])

    def test_profile_validation_rejects_bad(self):
        bad = copy.deepcopy(PROFILE)
        bad["plugin"]["tool_result_shaping"]["min_bytes"] = -5
        with self.assertRaises(profiles.ProfileError):
            profiles.validate_profile(bad)
        bad2 = copy.deepcopy(PROFILE)
        bad2["extra"] = 1
        with self.assertRaises(profiles.ProfileError):
            profiles.validate_profile(bad2)

    def test_all_builtin_profiles_valid(self):
        for name in profiles.BUILTIN_PROFILES:
            p = profiles.load_profile(name)
            self.assertEqual(p["name"], name)

    def test_empty_config_creation(self):
        text = "{}\n"
        new_text, entries, _ = managed.compute_install(text, PROFILE, "/p", None, None, "/c")
        self.assertTrue(jsonc.loads(new_text)["plugins"])
        restored, _ = managed.compute_uninstall(new_text, entries)
        self.assertNotIn("plugins", jsonc.loads(restored))
        self.assertNotIn("update", jsonc.loads(restored))


if __name__ == "__main__":
    unittest.main()
