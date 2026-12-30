"""Safe OpenCode upgrade wrapper: backup, official upgrade, isolated compatibility probe."""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from . import backup, bench, config, managed


def run(yes: bool = False, version: str | None = None, timeout: int = 600) -> dict[str, Any]:
    binary = config.find_opencode_binary()
    if not binary:
        return {"ok": False, "error": "opencode binary not found"}
    before = config.opencode_version(binary)
    cmd = [binary, "upgrade"] + ([version] if version else [])
    out: dict[str, Any] = {
        "ok": True, "dry_run": not yes, "command": cmd, "version_before": before,
        "version_after": before, "backup_dir": None, "probe": None,
    }
    if not yes:
        return out
    out["backup_dir"] = backup.create_backup()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out["upgrade_rc"] = r.returncode
        out["upgrade_stdout_tail"] = (r.stdout or "")[-400:]
        out["upgrade_stderr_tail"] = (r.stderr or "")[-400:]
        if r.returncode != 0:
            out["ok"] = False
            out["error"] = "official upgrade command failed"
            return out
    except Exception as e:
        out["ok"] = False
        out["error"] = f"upgrade failed: {type(e).__name__}: {str(e)[:200]}"
        return out
    after = config.opencode_version(binary)
    out["version_after"] = after
    # Isolated compatibility probe: parse config with the plugin registered and
    # instantiate it through the official standalone debug command.  No live
    # session or live config is touched.
    iso = None
    try:
        st = managed.load_state(config.state_file())
        probe_profile = st.get("profile") or "balanced"
        if not os.path.isfile(os.path.join(config.runtime_dir(), "profiles", f"{probe_profile}.json")):
            probe_profile = None
        iso = bench.make_isolated_home(profile=probe_profile, label="upgrade-probe", copy_db=False)
        pr = subprocess.run([binary, "--standalone", "debug", "config"], env=iso["env"],
                            cwd=iso["root"], capture_output=True, text=True, timeout=60)
        out["probe"] = {"returncode": pr.returncode, "stderr_tail": (pr.stderr or "")[-300:]}
        if pr.returncode != 0:
            out["ok"] = False
            out["error"] = "post-upgrade isolated probe failed; config backup preserved"
    except Exception as e:
        out["probe"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        out["ok"] = False
        out["error"] = "post-upgrade probe could not run; config backup preserved"
    finally:
        if iso:
            bench.cleanup_isolated(iso)
    return out
