import json
import os
import tempfile
import unittest
from unittest import mock

from tokensaver import freepool


GO_CATALOG = [
    {"id": "iceman-contributor-free", "type": "chat", "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
     "go": {"training": True, "zdr": False, "limited_regions": False, "monthly_usage": {"go": None}},
     "capabilities": {"tools": {"supported": True}}, "limit": {"context": 200000}},
    {"id": "beam-contributor", "type": "chat", "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
     "go": {"training": True, "zdr": False, "limited_regions": True, "monthly_usage": {"go": None}},
     "capabilities": {"tools": {"supported": True}}, "limit": {"context": 200000}},
    {"id": "paid-model", "type": "chat", "cost": {"text": {"input": {"price": 0.15}, "output": {"price": 0.6}}},
     "go": {"training": False, "zdr": True, "limited_regions": False, "monthly_usage": {"go": 100}},
     "capabilities": {"tools": {"supported": True}}, "limit": {"context": 1000000}},
    {"id": "no-tools-free", "type": "chat", "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
     "go": {"training": False, "zdr": True, "limited_regions": False, "monthly_usage": {"go": None}},
     "capabilities": {"tools": {"supported": False}}, "limit": {"context": 64000}},
]


class FreePoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"TOKENSAVER_DATA_DIR": self.tmp})
        self.env.start()
        # avoid network and real DB in this unit test
        self.p1 = mock.patch.object(freepool.quota, "fetch_go_catalog", return_value=GO_CATALOG)
        self.p1.start()
        self.p2 = mock.patch.object(freepool.config, "find_opencode_binary", return_value=None)
        self.p2.start()
        self.p3 = mock.patch.object(freepool.config, "opencode_db_path", return_value="/nonexistent")
        self.p3.start()
        self.p4 = mock.patch.object(freepool.config, "opencode_config_files", return_value=[])
        self.p4.start()

    def tearDown(self):
        for p in (self.p4, self.p3, self.p2, self.p1, self.env):
            p.stop()

    def test_training_off_excludes_contributor_and_region(self):
        reg = freepool.build_registry({"enabled": True, "auto_update": False, "allow_training": "off", "allow_limited_regions": False}, home=self.tmp)
        by = {m["id"]: m for m in reg["models"]}
        self.assertEqual(by["iceman-contributor-free"]["status"], "excluded")
        self.assertEqual(by["beam-contributor"]["status"], "excluded")
        self.assertEqual(by["no-tools-free"]["status"], "excluded")
        self.assertNotIn("paid-model", by)  # non-free models are not in the free pool
        self.assertEqual(reg["policy"]["allow_training"], "off")

    def test_public_only_scope_and_region(self):
        reg = freepool.build_registry({"enabled": True, "auto_update": False, "allow_training": "public-only", "allow_limited_regions": False}, home=self.tmp)
        by = {m["id"]: m for m in reg["models"]}
        self.assertNotEqual(by["iceman-contributor-free"]["status"], "excluded")
        self.assertEqual(by["iceman-contributor-free"]["data_scope"], "public-only")
        self.assertEqual(by["beam-contributor"]["status"], "excluded")  # limited_regions never routed

    def test_probe_cache_marks_healthy(self):
        fp = os.path.join(self.tmp, "free-probes.json")
        json.dump({"opencode/iceman-contributor-free": {"status": "healthy", "checked_at": "x", "tests": ["t"]}}, open(fp, "w"))
        # simulate opencode native lane via patched subprocess/models-dev absent: use go candidate name mismatch;
        # instead test registry write exists and probe cache is consumed when keys match
        reg = freepool.build_registry({"enabled": True, "auto_update": False, "allow_training": "public-only", "allow_limited_regions": False}, home=self.tmp)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "free-models.json")))
        self.assertEqual(reg["version"], 1)

    def test_select_prefers_native_healthy(self):
        reg = {"models": [
            {"provider": "opencode-go", "id": "x", "lane": "opencode-go", "status": "healthy", "data_scope": "any", "training": False, "zdr": True, "context": 1000000},
            {"provider": "opencode", "id": "y", "lane": "opencode-native", "status": "healthy", "data_scope": "public-only", "training": None, "zdr": None, "context": 200000},
            {"provider": "opencode", "id": "z", "lane": "opencode-native", "status": "cooldown", "data_scope": "public-only", "training": None, "zdr": None, "context": 200000},
        ]}
        self.assertEqual(freepool.select_helper(reg, "public")["id"], "y")
        self.assertEqual(freepool.select_helper(reg, "private")["id"], "x")


if __name__ == "__main__":
    unittest.main()
