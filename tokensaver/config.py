"""Path discovery and small environment helpers (no third-party imports)."""
from __future__ import annotations

import os
import shutil
import subprocess

APP = "tokensaver"
DATA_DIR_NAME = "ai-agent-token-saver"


def home() -> str:
    return os.path.expanduser("~")


def xdg_config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config")


def xdg_data_home() -> str:
    return os.environ.get("XDG_DATA_HOME") or os.path.join(home(), ".local", "share")


def xdg_state_home() -> str:
    return os.environ.get("XDG_STATE_HOME") or os.path.join(home(), ".local", "state")


def xdg_cache_home() -> str:
    return os.environ.get("XDG_CACHE_HOME") or os.path.join(home(), ".cache")


def opencode_config_dir() -> str:
    return os.environ.get("OPENCODE_CONFIG_DIR") or os.path.join(xdg_config_home(), "opencode")


def opencode_config_files() -> list[str]:
    """Global config files in precedence order (later overrides earlier)."""
    d = opencode_config_dir()
    out = []
    for name in ("opencode.jsonc", "opencode.json"):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            out.append(p)
    return out


def primary_config_file() -> str:
    files = opencode_config_files()
    if not files:
        return os.path.join(opencode_config_dir(), "opencode.json")
    return files[-1]


def opencode_data_dir() -> str:
    return os.environ.get("OPENCODE_DATA_DIR") or os.path.join(xdg_data_home(), "opencode")


def opencode_db_path() -> str:
    cand = os.path.join(opencode_data_dir(), "opencode.db")
    if os.path.isfile(cand):
        return cand
    # Rune / standalone variants fall back to default location
    return os.path.join(xdg_data_home(), "opencode", "opencode.db")


def data_dir() -> str:
    return os.environ.get("TOKENSAVER_DATA_DIR") or os.path.join(xdg_data_home(), DATA_DIR_NAME)


def runtime_dir() -> str:
    return os.path.join(data_dir(), "runtime")


def plugin_runtime_dir() -> str:
    return os.path.join(runtime_dir(), "plugin")


def profile_dir() -> str:
    return os.path.join(data_dir(), "profiles")


def backup_dir() -> str:
    return os.path.join(data_dir(), "backups")


def reports_dir() -> str:
    return os.path.join(data_dir(), "reports")


def state_file() -> str:
    return os.path.join(data_dir(), "managed-state.json")


def local_profile_file() -> str:
    """Canonical private local-profile location (outside the public repo)."""
    cfg = os.path.join(xdg_config_home(), "ai-agent-token-saver", "local-profile.json")
    if os.path.isfile(cfg):
        return cfg
    return os.path.join(data_dir(), "local-profile.json")


def ensure_private_dir(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def find_opencode_binary() -> str | None:
    env = os.environ.get("OPENCODE_BIN")
    if env and os.path.isfile(env) and os.access(env, os.X_OK):
        return env
    # Prefer the bundled V2 CLI over any legacy npm wrapper on PATH.
    for cand in (
        "/usr/share/opencode/opencode-cli",
        shutil.which("opencode"),
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def opencode_version(binary: str | None = None) -> str | None:
    b = binary or find_opencode_binary()
    if not b:
        return None
    try:
        out = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=20)
        line = (out.stdout or out.stderr).strip().splitlines()[0]
        return line
    except Exception:
        return None


def is_inside(path: str, parent: str) -> bool:
    try:
        rp = os.path.realpath(path)
        rpar = os.path.realpath(parent)
        return os.path.commonpath([rp, rpar]) == rpar
    except Exception:
        return False
