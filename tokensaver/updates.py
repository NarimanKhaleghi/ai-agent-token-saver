"""Read-only update checker (no auto-install, no LLM calls)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from typing import Any

from . import config

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _npm_latest(pkg: str) -> str | None:
    url = "https://registry.npmjs.org/" + pkg.replace("/", "%2f") + "/latest"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tokensaver-update-check"})
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.load(r).get("version")
    except Exception:
        return None


def _run(cmd: list[str], cwd: str | None = None, timeout: int = 10) -> str | None:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def check() -> dict[str, Any]:
    opencode_installed = config.opencode_version()
    m = re.search(r"v?(\d+\.\d+\.\d+)", opencode_installed or "")
    opencode_cur = m.group(1) if m else None
    plugin_pkg = os.path.join(REPO_ROOT, "plugin", "package.json")
    plugin_pin = None
    try:
        plugin_pin = json.load(open(plugin_pkg)).get("devDependencies", {}).get("@opencode/plugin")
    except Exception:
        pass
    repo_dir = REPO_ROOT
    head = _run(["git", "-C", repo_dir, "rev-parse", "--short", "HEAD"])
    remote = _run(["git", "-C", repo_dir, "remote", "get-url", "origin"])
    remote_head = None
    if remote:
        out = _run(["git", "-C", repo_dir, "ls-remote", "origin", "HEAD"], timeout=12)
        if out:
            remote_head = out.split()[0][:7]
    return {
        "opencode": {"installed": opencode_cur or opencode_installed, "npm_latest": _npm_latest("@opencode/cli")},
        "plugin_package": {"pinned_for_types": plugin_pin, "installed_runtime": "bundled with OpenCode", "npm_latest": _npm_latest("@opencode/plugin")},
        "tokensaver_repo": {"local_head": head, "remote_head": remote_head, "has_remote": bool(remote)},
        "note": "Read-only check. Nothing is installed or upgraded automatically; use the official updater yourself after reviewing.",
    }
