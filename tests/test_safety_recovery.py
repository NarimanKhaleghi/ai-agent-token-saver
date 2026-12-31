import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from tokensaver import admission, apply_plan, audit, backup, cli, consent, guard, installer, planner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SafetyRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config", "opencode")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(self.data, exist_ok=True)
        self.cfgp = os.path.join(self.cfg, "opencode.json")
        with open(self.cfgp, "w") as f:
            json.dump({"model": "opencode-go/deepseek-v4.1-flash", "update": "auto"}, f, indent=2)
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
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_rollback_script(self, args):
        cmd = ["python3", os.path.join(ROOT, "scripts", "rollback.py")] + args
        return subprocess.run(cmd, env=dict(os.environ), capture_output=True, text=True, timeout=60)

    def test_snapshot_rollback_requires_yes_keeps_new_files_and_is_itself_reversible(self):
        os.makedirs(os.path.join(self.cfg, "sub"), exist_ok=True)
        with open(os.path.join(self.cfg, "sub", "keep_old.txt"), "w") as f:
            f.write("original keep_old")
        bdir = backup.create_backup(home=self.home, config_dir=self.cfg)

        # Change files and add brand-new user files after snapshot.
        with open(self.cfgp, "w") as f:
            f.write('{"model":"CHANGED"}')
        with open(os.path.join(self.cfg, "sub", "keep_old.txt"), "w") as f:
            f.write("modified keep_old")
        with open(os.path.join(self.cfg, "sub", "added_later.txt"), "w") as f:
            f.write("user data added after backup - MUST SURVIVE")
        new_skill = os.path.join(self.cfg, "skills", "user-new")
        os.makedirs(new_skill, exist_ok=True)
        with open(os.path.join(new_skill, "SKILL.md"), "w") as f:
            f.write("brand new skill - MUST SURVIVE")

        # 1) Without --yes: preview only, nothing written.
        r0 = self._run_rollback_script(["--backup-dir", bdir])
        self.assertEqual(r0.returncode, 0, r0.stderr)
        self.assertIn("preview", r0.stdout)
        self.assertEqual(open(self.cfgp).read(), '{"model":"CHANGED"}')
        self.assertEqual(open(os.path.join(self.cfg, "sub", "keep_old.txt")).read(), "modified keep_old")

        # 2) With --yes: restores backed-up files, NEVER deletes post-snapshot user files.
        r1 = self._run_rollback_script(["--backup-dir", bdir, "--yes"])
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(json.load(open(self.cfgp))["model"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(open(os.path.join(self.cfg, "sub", "keep_old.txt")).read(), "original keep_old")
        self.assertEqual(open(os.path.join(self.cfg, "sub", "added_later.txt")).read(),
                         "user data added after backup - MUST SURVIVE")
        self.assertEqual(open(os.path.join(new_skill, "SKILL.md")).read(), "brand new skill - MUST SURVIVE")

        # 3) Pre-restore safety snapshot allows undoing the rollback itself.
        safety_root = os.path.join(bdir, "pre-restore-safety")
        self.assertTrue(os.path.isdir(safety_root))
        sdirs = [os.path.join(safety_root, d) for d in os.listdir(safety_root)
                 if os.path.isdir(os.path.join(safety_root, d))]
        self.assertEqual(len(sdirs), 1)
        r2 = self._run_rollback_script(["--backup-dir", sdirs[0], "--yes"])
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(open(self.cfgp).read(), '{"model":"CHANGED"}')
        self.assertEqual(open(os.path.join(self.cfg, "sub", "keep_old.txt")).read(), "modified keep_old")
        self.assertTrue(os.path.isfile(os.path.join(self.cfg, "sub", "added_later.txt")))

    def test_snapshot_rollback_aborts_before_touch_on_any_backup_or_manifest_tamper(self):
        bdir = backup.create_backup(home=self.home, config_dir=self.cfg)
        # Find the backup copy of opencode.json and corrupt it (without updating manifest sha).
        target_bak = None
        man = json.load(open(os.path.join(bdir, "manifest.json")))
        for e in man["entries"]:
            if e.get("source_abs") == self.cfgp:
                target_bak = os.path.join(bdir, e["backup_rel"])
        self.assertTrue(target_bak and os.path.isfile(target_bak))
        with open(target_bak, "w") as f:
            f.write("corrupted backup payload")
        with open(self.cfgp, "w") as f:
            f.write('{"model":"LIVE_UNTOUCHED"}')
        r = self._run_rollback_script(["--backup-dir", bdir, "--yes"])
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(open(self.cfgp).read(), '{"model":"LIVE_UNTOUCHED"}')

        # Fresh backup; corrupt manifest.json after sidecar -> refuse before touching anything.
        bdir2 = backup.create_backup(home=self.home, config_dir=self.cfg)
        mp = os.path.join(bdir2, "manifest.json")
        man2 = json.load(open(mp))
        man2["created_at"] = "tampered"
        with open(mp, "w") as f:
            json.dump(man2, f)
        r2 = self._run_rollback_script(["--backup-dir", bdir2, "--yes"])
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("manifest integrity", (r2.stderr + r2.stdout))
        self.assertEqual(open(self.cfgp).read(), '{"model":"LIVE_UNTOUCHED"}')

    def test_apply_plan_rollback_drift_refusal_safety_copy_and_idempotency(self):
        sk = os.path.join(self.cfg, "skills", "long-skill")
        os.makedirs(sk, exist_ok=True)
        original_body = ("---\nname: long-skill\ndescription: " + "x" * 260 + "\n---\nbody\n")
        with open(os.path.join(sk, "SKILL.md"), "w") as f:
            f.write(original_body)
        _, _, plan = planner.scan_and_plan("opencode", home=self.home, tier=2)
        item = next(it for it in plan["items"] if it["action"] == "shorten_description")
        ppath = planner.save_plan(plan)
        consent.approve_plan(ppath, items=[item["id"]])
        res = apply_plan.apply_plan(ppath, yes=True)
        self.assertEqual(res["errors"], [], res)
        self.assertTrue(os.path.isfile(os.path.join(res["safety_backup_dir"], "manifest.json")))

        # User edits the skill AFTER apply.
        user_edited = res["changes"][0]["path"]
        with open(user_edited, "a") as f:
            f.write("\n# USER EDIT AFTER APPLY - MUST NOT BE LOST\n")
        # Rollback without force must REFUSE and leave user edit intact.
        rb1 = apply_plan.rollback_plan(ppath, yes=True)
        self.assertTrue(rb1["errors"])
        self.assertTrue(rb1["needs_confirmation"])
        self.assertIn("USER EDIT AFTER APPLY - MUST NOT BE LOST", open(user_edited).read())

        # Explicit force still saves a recoverable safety copy first.
        rb2 = apply_plan.rollback_plan(ppath, yes=True, force=True)
        self.assertEqual(rb2["errors"], [], rb2)
        self.assertEqual(open(user_edited).read(), original_body)
        copies = [d.get("safety_copy") for d in rb2.get("restore_details", []) if d.get("safety_copy")]
        self.assertTrue(copies and all(os.path.isfile(c) for c in copies))
        self.assertIn("USER EDIT AFTER APPLY - MUST NOT BE LOST", open(copies[0]).read())

        # Third rollback is idempotent (no error, no duplicate restore).
        rb3 = apply_plan.rollback_plan(ppath, yes=True)
        self.assertEqual(rb3["errors"], [])
        self.assertIn("already rolled back", rb3.get("note", ""))

    def test_guard_archive_restore_dry_run_no_overwrite_hash_check(self):
        proj = os.path.join(self.home, "proj")
        sk_dir = os.path.join(proj, ".opencode", "skills", "rogue")
        os.makedirs(sk_dir, exist_ok=True)
        with open(os.path.join(sk_dir, "SKILL.md"), "w") as f:
            f.write("---\nname: rogue\ndescription: rogue\n---\nbody\n")
        reg = admission.load_registry()
        reg["projects"] = [proj]
        admission.save_registry(reg)
        guard.guard(enforce=True, home=self.home)
        self.assertFalse(os.path.exists(sk_dir))
        act = [a for a in guard.list_archive() if a.get("original_path") == sk_dir]
        self.assertEqual(len(act), 1)

        # Dry-run does not restore.
        dry = guard.restore_archive(sk_dir, yes=False)
        self.assertTrue(dry["ok"] and dry["dry_run"])
        self.assertFalse(os.path.exists(sk_dir))

        # Existing destination is NEVER overwritten.
        os.makedirs(sk_dir, exist_ok=True)
        with open(os.path.join(sk_dir, "new-data.txt"), "w") as f:
            f.write("new user data")
        r_no = guard.restore_archive(sk_dir, yes=True)
        self.assertFalse(r_no["ok"])
        self.assertEqual(open(os.path.join(sk_dir, "new-data.txt")).read(), "new user data")
        self.assertTrue(os.path.isdir(act[0]["archived_path"]))  # archive intact

        # Clean destination restores byte-exact.
        shutil.rmtree(sk_dir)
        r_yes = guard.restore_archive(sk_dir, yes=True)
        self.assertTrue(r_yes["ok"], r_yes)
        self.assertTrue(os.path.isfile(os.path.join(sk_dir, "SKILL.md")))
        self.assertEqual(guard.restore_archive(sk_dir, yes=True)["ok"], False)  # no active archive anymore

        # Tampered archive is refused by checksum verification.
        sk2 = os.path.join(proj, ".opencode", "skills", "rogue2")
        os.makedirs(sk2, exist_ok=True)
        with open(os.path.join(sk2, "SKILL.md"), "w") as f:
            f.write("rogue2 body\n")
        guard.guard(enforce=True, home=self.home)
        a2 = [a for a in guard.list_archive() if a.get("original_path") == sk2][0]
        with open(os.path.join(a2["archived_path"], "SKILL.md"), "w") as f:
            f.write("tampered in archive\n")
        r_bad = guard.restore_archive(sk2, yes=True)
        self.assertFalse(r_bad["ok"])
        self.assertIn("checksum", r_bad["error"])
        self.assertFalse(os.path.exists(sk2))

    def test_apply_profile_updates_runtime_even_when_config_is_noop(self):
        r1 = installer.apply_profile("balanced", yes=True)
        self.assertIn(r1["status"], ("applied", "noop"))
        with open(self.cfgp, "rb") as f:
            cfg_bytes = f.read()
        rt_plugin = os.path.join(installer.config.plugin_runtime_dir(), "index.ts")
        with open(rt_plugin, "w") as f:
            f.write("BROKEN RUNTIME")
        # Dry run reports runtime update needed without touching it.
        d = installer.apply_profile("balanced", yes=False)
        self.assertEqual(d["status"], "dry-run")
        self.assertTrue(d.get("runtime_only"))
        self.assertEqual(open(rt_plugin).read(), "BROKEN RUNTIME")
        # Apply fixes runtime without changing unchanged config, and creates a backup.
        r2 = installer.apply_profile("balanced", yes=True)
        self.assertEqual(r2["status"], "applied")
        self.assertTrue(r2["runtime_only"])
        self.assertTrue(os.path.isfile(os.path.join(r2["backup_dir"], "manifest.json")))
        self.assertEqual(open(rt_plugin, "rb").read(),
                         open(os.path.join(ROOT, "plugin", "index.ts"), "rb").read())
        self.assertEqual(open(self.cfgp, "rb").read(), cfg_bytes)

    def test_apply_profile_creates_missing_config_file(self):
        fresh_cfg = os.path.join(self.tmp, "brand-new-config")
        os.makedirs(fresh_cfg, exist_ok=True)
        with mock.patch.dict(os.environ, {"OPENCODE_CONFIG_DIR": fresh_cfg,
                                          "XDG_CONFIG_HOME": os.path.join(self.home, "nonexistent-xdg")}):
            # Ensure no pre-existing config file in fresh_cfg
            missing = os.path.join(fresh_cfg, "opencode.json")
            self.assertFalse(os.path.exists(missing))
            d = installer.apply_profile("observe", yes=False)
            self.assertEqual(d["status"], "dry-run")
            self.assertFalse(os.path.exists(missing), "dry-run created config file")
            r = installer.apply_profile("observe", yes=True)
            self.assertEqual(r["status"], "applied", r)
            self.assertTrue(os.path.isfile(missing))
            u = installer.uninstall(yes=True)
            self.assertEqual(u["status"], "applied", u)

    def test_audit_log_private_and_secret_scrubbed(self):
        audit.log("unit-test", token="ghp_" + "z" * 30, content="PRIVATE FILE BODY", detail="/safe/path")
        p = audit.log_path()
        self.assertTrue(os.path.isfile(p))
        mode = stat.S_IMODE(os.stat(p).st_mode)
        self.assertEqual(mode, 0o600)
        last = json.loads(open(p).read().strip().splitlines()[-1])
        self.assertNotIn("content", last)
        self.assertNotIn("PRIVATE FILE BODY", json.dumps(last))
        self.assertNotIn("ghp_", json.dumps(last))

    def test_bulk_approval_requires_explicit_yes_via_cli(self):
        sk = os.path.join(self.cfg, "skills", "long-bulk")
        os.makedirs(sk, exist_ok=True)
        with open(os.path.join(sk, "SKILL.md"), "w") as f:
            f.write("---\nname: long-bulk\ndescription: " + "b" * 260 + "\n---\nbody\n")
        _, _, plan = planner.scan_and_plan("opencode", home=self.home, tier=2)
        ppath = planner.save_plan(plan)
        rc = cli.main(["approve-plan", ppath, "--all"])
        self.assertEqual(rc, 2)
        self.assertEqual(planner.load_plan(ppath)["approvals"], {})
        rc2 = cli.main(["approve-plan", ppath, "--all", "--yes"])
        self.assertEqual(rc2, 0)
        self.assertTrue(planner.load_plan(ppath)["approvals"])


if __name__ == "__main__":
    unittest.main()
