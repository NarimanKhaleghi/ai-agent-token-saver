"""Protected snapshots of OpenCode configuration and related small files."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil

from . import config


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy(src: str, dst: str) -> str:
    if os.path.islink(src):
        os.symlink(os.readlink(src), dst)
        return "symlink"
    if os.path.isdir(src):
        os.makedirs(dst, mode=0o700, exist_ok=True)
        for entry in sorted(os.listdir(src)):
            _copy(os.path.join(src, entry), os.path.join(dst, entry))
        return "dir"
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    shutil.copy2(src, dst)
    mode = os.stat(src).st_mode
    os.chmod(dst, 0o700 if mode & 0o111 else 0o600)
    return "file"


def create_backup(extra_paths: list[str] | None = None, home: str | None = None,
                  config_dir: str | None = None) -> str:
    home = os.path.abspath(home or config.home())
    cfg = os.path.abspath(config_dir or config.opencode_config_dir())
    root = config.backup_dir()
    os.makedirs(root, mode=0o700, exist_ok=True)
    os.chmod(root, 0o700)
    ts = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    bdir = os.path.join(root, ts)
    n = 1
    while os.path.exists(bdir):
        n += 1
        bdir = os.path.join(root, f"{ts}-{n}")
    os.makedirs(bdir, mode=0o700)
    os.chmod(bdir, 0o700)
    files = os.path.join(bdir, "files")
    os.makedirs(files, mode=0o700)

    sources: list[str] = []
    if os.path.isdir(cfg):
        for name in sorted(os.listdir(cfg)):
            if name == "node_modules":
                continue
            sources.append(os.path.join(cfg, name))
    for p in extra_paths or []:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.lexists(p):
            sources.append(p)

    entries = []
    for src in sources:
        if not os.path.lexists(src):
            continue
        try:
            rel = os.path.relpath(src, home)
        except ValueError:
            rel = src.lstrip("/")
        if rel.startswith(".."):
            backup_rel = os.path.join("files", "external", src.lstrip("/"))
        else:
            backup_rel = os.path.join("files", "home", os.path.basename(home), rel)
        dst = os.path.join(bdir, backup_rel)
        os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
        kind = _copy(src, dst)
        entry = {"source": rel, "source_abs": src, "backup_rel": backup_rel, "type": kind}
        if kind == "file":
            entry.update({"size": os.path.getsize(dst), "sha256": _sha256(dst),
                          "mode": oct(os.stat(dst).st_mode & 0o777)})
        elif kind == "dir":
            entry["tree_sha256"] = _tree_sha256(dst)
        elif kind == "symlink":
            entry["target"] = os.readlink(src)
        entries.append(entry)

    manifest = {"created_at": datetime.datetime.now().astimezone().isoformat(), "backup_dir": bdir,
                "home": home, "entries": entries}
    mp = os.path.join(bdir, "manifest.json")
    tmp = mp + ".tmp"
    raw = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, mp)
    with open(mp + ".sha256", "w") as f:
        f.write(__import__("hashlib").sha256(raw).hexdigest() + "\n")
    os.chmod(mp + ".sha256", 0o600)
    from . import audit as _audit
    _audit.log("backup-create", backup_dir=bdir, entries=len(entries))
    return bdir


def _tree_sha256(root: str) -> str:
    h = hashlib.sha256()
    entries: list[tuple[str, str]] = []
    for dp, dn, fn in os.walk(root, followlinks=False):
        dn[:] = sorted(d for d in dn if not os.path.islink(os.path.join(dp, d)))
        for n in sorted(fn):
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                entries.append((rel + "->" + os.readlink(p), "link"))
            elif os.path.isfile(p):
                entries.append((rel, _sha256(p)))
    for k, val in sorted(entries, key=lambda x: x[0].encode()):
        h.update((k + "\0" + val + "\n").encode())
    return h.hexdigest()


def list_backups() -> list[str]:
    root = config.backup_dir()
    if not os.path.isdir(root):
        return []
    return sorted(os.path.join(root, d) for d in os.listdir(root)
                  if os.path.isdir(os.path.join(root, d)) and os.path.isfile(os.path.join(root, d, "manifest.json")))
