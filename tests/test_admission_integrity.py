import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from tokensaver import admission, config, guard, jsonc


class AdmissionIntegrityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, ".config", "opencode")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(os.path.join(self.data, "runtime", "skills", "tokensaver"), exist_ok=True)
        self.cfgp = os.path.join(self.cfg, "opencode.json")
        with open(self.cfgp, "w") as f:
            json.dump({"model": "opencode-go/deepseek-v4.1-flash"}, f)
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

    def _skill(self, name, desc):
        d = os.path.join(self.tmp, f"src-{name}-{desc[:4]}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "SKILL.md"), "w") as f:
            f.write(f"---\nname: {name}\ndescription: {desc}\n---\nbody\n")
        return d

    def test_scope_integrity_policy_removal_and_guard(self):
        proj_a = os.path.join(self.home, "projA")
        proj_b = os.path.join(self.home, "projB")
        os.makedirs(proj_a, exist_ok=True)
        os.makedirs(proj_b, exist_ok=True)
        src = self._skill("shared-name", "Shared name helper.")
        m = admission.evaluate("skill", src, scope="project", project=proj_a, use_model=False)
        res = admission.approve_skill(m, install=True)
        self.assertEqual(res["policy_sync"], "applied")
        self.assertTrue(res["installed_sha256"])
        self.assertEqual(admission.unapproved_project_skills(projects=[proj_a]), [])

        # Same skill name in another project is NOT approved just by name.
        rogue_b = os.path.join(proj_b, ".opencode", "skills", "shared-name")
        os.makedirs(rogue_b, exist_ok=True)
        shutil.copyfile(os.path.join(src, "SKILL.md"), os.path.join(rogue_b, "SKILL.md"))
        un_b = admission.unapproved_project_skills(projects=[proj_b])
        self.assertEqual(len(un_b), 1)
        self.assertEqual(un_b[0]["reason"], "not-approved")

        with mock.patch.object(admission, "discover_projects", return_value=[proj_a, proj_b]):
            g1 = guard.guard(enforce=True, home=self.home)
        self.assertFalse(os.path.exists(rogue_b))
        self.assertTrue(os.path.isdir(res["installed_path"]))
        self.assertTrue(any(r.get("project") == proj_b and r.get("reason") == "not-approved" for r in g1["actions"]))

        # Tampering an approved skill removes skill.use allow and is archived by guard.
        with open(os.path.join(res["installed_path"], "SKILL.md"), "a") as f:
            f.write("modified after approval\n")
        ok, why = admission.skill_integrity(admission.load_registry()["capabilities"][res["id"]])
        self.assertFalse(ok)
        self.assertEqual(why, "hash-mismatch")
        pol = {(p["action"], p["resource"], p["effect"]) for p in admission.policy_list()}
        self.assertNotIn(("skill.use", "shared-name", "allow"), pol)
        un_a = admission.unapproved_project_skills(projects=[proj_a])
        self.assertEqual(len(un_a), 1)
        self.assertEqual(un_a[0]["reason"], "hash-mismatch")
        with mock.patch.object(admission, "discover_projects", return_value=[proj_a, proj_b]):
            guard.guard(enforce=True, home=self.home)
        self.assertFalse(os.path.exists(res["installed_path"]))

    def test_policy_sync_failure_is_loud_and_runtime_stays_fail_closed(self):
        src = self._skill("sync-fail-skill", "Sync failure helper.")
        m = admission.evaluate("skill", src, scope="global", use_model=False)
        with mock.patch.object(admission, "sync_policies", side_effect=OSError("disk write error")):
            with self.assertRaises(RuntimeError):
                admission.approve_skill(m, install=True)
        # Config on disk was not given an allow for the new skill (default deny stays in force).
        disk = jsonc.loads(open(self.cfgp).read())
        pol = disk.get("policies") or []
        self.assertFalse(any(p.get("resource") == "sync-fail-skill" and p.get("effect") == "allow" for p in pol))

    def test_sync_timer_units_and_interval(self):
        dry = guard.sync_timer(yes=False, interval_minutes=2)
        self.assertEqual(dry["status"], "dry-run")
        s_unit, t_unit = guard.unit_paths()
        self.assertFalse(os.path.exists(t_unit))
        ok_cp = subprocess.CompletedProcess(args=[], returncode=0, stdout="active", stderr="")
        with mock.patch("tokensaver.guard.subprocess.run", return_value=ok_cp) as run:
            res = guard.sync_timer(yes=True, interval_minutes=2)
        self.assertTrue(res["systemd_ok"], res)
        self.assertEqual(run.call_count, 3)
        timer_txt = open(t_unit).read()
        srv_txt = open(s_unit).read()
        self.assertIn("OnUnitActiveSec=2min", timer_txt)
        self.assertIn("AccuracySec=15s", timer_txt)
        self.assertNotIn("StandardOutput=null", srv_txt)
        exec_line = next(l for l in srv_txt.splitlines() if l.startswith("ExecStart="))
        exe = exec_line.split("=", 1)[1].split()[0]
        self.assertTrue(os.path.isfile(exe) and os.access(exe, os.X_OK))


@unittest.skipUnless(shutil.which("opencode"), "opencode binary not installed; isolated e2e skipped")
class LiveOpenCodeAdmissionGateTest(unittest.TestCase):
    """Real OpenCode server test in an isolated HOME/TOKENSAVER_DATA_DIR.

    Never imports tokensaver in this process to write admission state; setup runs
    in child processes that assert their data/config dirs are inside the tmp root.
    Also asserts the user's live config and registry are byte-identical afterward.
    """

    def test_real_server_permission_hook_and_skill_tool_gating(self):
        real_cfg = os.path.expanduser("~/.config/opencode/opencode.json")
        real_reg = os.path.expanduser("~/.local/share/ai-agent-token-saver/admission/registry.json")

        def fhash(p):
            return hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else None

        before_cfg, before_reg = fhash(real_cfg), fhash(real_reg)
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        plugin_dir = os.path.join(repo, "plugin")
        base_dir = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir()
        tmp = tempfile.mkdtemp(prefix="oc-gate-e2e-", dir=base_dir)
        home = os.path.join(tmp, "home")
        cfgdir = os.path.join(home, ".config", "opencode")
        tsdata = os.path.join(tmp, "tsdata")
        proj = os.path.join(tmp, "proj")
        os.makedirs(os.path.join(cfgdir, "skills"), exist_ok=True)
        os.makedirs(os.path.join(tsdata, "runtime", "profiles"), exist_ok=True)
        os.makedirs(proj, exist_ok=True)
        shutil.copy2(os.path.join(repo, "profiles", "balanced.json"),
                     os.path.join(tsdata, "runtime", "profiles", "balanced.json"))

        rogue = os.path.join(proj, ".opencode", "skills", "rogue")
        os.makedirs(rogue, exist_ok=True)
        with open(os.path.join(rogue, "SKILL.md"), "w") as f:
            f.write("---\nname: rogue\ndescription: rogue\n---\nsecret\n")
        appr_src = os.path.join(tmp, "appr-src")
        os.makedirs(appr_src, exist_ok=True)
        with open(os.path.join(appr_src, "SKILL.md"), "w") as f:
            f.write("---\nname: approved\ndescription: approved helper\n---\napproved body\n")
        cfgp = os.path.join(cfgdir, "opencode.json")
        cfg = {
            "$schema": "https://opencode.ai/config.json",
            "model": "opencode-go/deepseek-v4.1-flash",
            "update": "disable",
            "plugins": [{"package": plugin_dir, "options": {"profile": "balanced"}}],
            # Explicitly allow read/edit/shell in static config: proves the permission hook
            # overrides static allow rules for unapproved skills.
            "permissions": [
                {"action": "read", "resource": "*", "effect": "allow"},
                {"action": "edit", "resource": "*", "effect": "allow"},
                {"action": "shell", "resource": "*", "effect": "allow"},
            ],
        }
        with open(cfgp, "w") as f:
            json.dump(cfg, f)

        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                   XDG_DATA_HOME=os.path.join(home, ".local", "share"), OPENCODE_CONFIG_DIR=cfgdir,
                   TOKENSAVER_DATA_DIR=tsdata, PYTHONPATH=repo, OPENCODE_PASSWORD="isolated-test-password")
        setup_py = (
            "import os,sys,shutil\n"
            f"assert os.path.realpath(os.environ['TOKENSAVER_DATA_DIR']).startswith({os.path.realpath(tmp)!r})\n"
            "from tokensaver import admission, config\n"
            "assert config.primary_config_file().startswith(os.environ['OPENCODE_CONFIG_DIR']), config.primary_config_file()\n"
            "assert os.path.realpath(config.data_dir()).startswith(os.environ['TOKENSAVER_DATA_DIR'])\n"
            "plugin_dir, appr_src, cfgdir = sys.argv[1:4]\n"
            "reg = admission.load_registry()\n"
            "appr_inst = os.path.join(cfgdir, 'skills', 'approved')\n"
            "shutil.copytree(appr_src, appr_inst, dirs_exist_ok=True)\n"
            "reg['capabilities'] = {\n"
            "  'skill-approved': {'id':'skill-approved','kind':'skill','name':'approved','scope':'global','status':'approved','installed_path':appr_inst,'installed_sha256':admission._sha_tree(appr_inst)},\n"
            "  'plugin-self': {'id':'plugin-self','kind':'plugin','name':plugin_dir,'status':'approved'},\n"
            "}\n"
            "admission.save_registry(reg)\n"
            "admission.sync_policies(yes=True)\n"
            "print(os.path.join(cfgdir, 'skills', 'approved'))\n"
        )
        r = subprocess.run(["python3", "-c", setup_py, plugin_dir, appr_src, cfgdir],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        appr_inst = r.stdout.strip().splitlines()[-1]

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        logp = os.path.join(tmp, "server.log")
        logf = open(logp, "w")
        proc = subprocess.Popen(["opencode", "serve", "--hostname", "127.0.0.1", "--port", str(port), "--log-level", "warn"],
                                cwd=proj, env=env, stdout=logf, stderr=logf, start_new_session=True)
        server_url = f"http://127.0.0.1:{port}"

        def api(op, data=None, param=None):
            cmd = ["opencode", "api", "--server", server_url, op]
            for k, v in (param or {}).items():
                cmd += ["--param", f"{k}={v}"]
            if data is not None:
                cmd += ["--data", json.dumps(data)]
            rr = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
            if rr.returncode != 0:
                raise AssertionError(f"api failed {op}: {rr.returncode} {rr.stderr[-500:]}")
            return json.loads(rr.stdout) if rr.stdout.strip() else {}

        try:
            ready = False
            for _ in range(100):
                rr = subprocess.run(["opencode", "api", "--server", server_url, "skill.list"],
                                    env=env, capture_output=True, text=True, timeout=10)
                if rr.returncode == 0:
                    ready = True
                    break
                time.sleep(0.2)
            self.assertTrue(ready, open(logp).read()[-1000:])
            sr = api("session.create", {"title": "adm-e2e", "location": {"directory": proj}})
            sess = sr.get("data") or sr
            sid = sess.get("id") or sess.get("sessionID")

            def effect(action, res):
                out = api("session.permission.create", {"action": action, "resources": res}, {"sessionID": sid})
                return (out.get("data") or out).get("effect")

            self.assertEqual(effect("read", [os.path.join(proj, "notes.txt")]), "allow")
            self.assertEqual(effect("read", [os.path.join(rogue, "SKILL.md")]), "deny")
            self.assertEqual(effect("edit", [os.path.join(rogue, "SKILL.md")]), "deny")
            self.assertEqual(effect("shell", [f"cat {rogue}/SKILL.md"]), "deny")
            self.assertEqual(effect("shell", [f"python3 -m tokensaver admit skill {rogue} --scope project --project {proj} --yes"]), "allow")
            self.assertEqual(effect("skill", ["approved"]), "allow")
            self.assertEqual(effect("read", [os.path.join(appr_inst, "SKILL.md")]), "allow")

            sk = api("skill.list")
            items = sk.get("data") if isinstance(sk, dict) and "data" in sk else sk
            if isinstance(items, dict):
                items = items.get("items", [])
            ids = {x.get("id") for x in (items or []) if isinstance(x, dict)}
            self.assertIn("approved", ids)
            self.assertNotIn("rogue", ids)

            # Tamper the approved skill: direct reads blocked immediately, policy sync drops skill.use allow.
            with open(os.path.join(appr_inst, "SKILL.md"), "a") as f:
                f.write("tampered\n")
            self.assertEqual(effect("read", [os.path.join(appr_inst, "SKILL.md")]), "deny")
            self.assertEqual(effect("shell", [f"cat {os.path.join(appr_inst, 'SKILL.md')}"]), "deny")
            pol_py = ("from tokensaver import admission; admission.sync_policies(yes=True); "
                      "print(any(p['action']=='skill.use' and p['resource']=='approved' and p['effect']=='allow' for p in admission.policy_list()))")
            rp = subprocess.run(["python3", "-c", pol_py], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(rp.returncode, 0, rp.stderr)
            self.assertEqual(rp.stdout.strip(), "False")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)
            except Exception:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass
            logf.close()
            shutil.rmtree(tmp, ignore_errors=True)

        self.assertEqual(fhash(real_cfg), before_cfg, "live opencode.json changed during isolated test")
        self.assertEqual(fhash(real_reg), before_reg, "live admission registry changed during isolated test")


if __name__ == "__main__":
    unittest.main()
