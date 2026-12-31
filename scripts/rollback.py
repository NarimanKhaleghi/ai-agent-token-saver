#!/usr/bin/env python3
"""Restore a pre-change snapshot produced by tokensaver backup — safely and only with --yes.

Usage:
  python3 scripts/rollback.py [--backup-dir DIR] [--target-prefix DIR] --yes
  python3 scripts/rollback.py [--backup-dir DIR] [--dry-run]   # explicit preview

Safety guarantees:
- Default (without --yes) is PREVIEW ONLY: nothing is written.
- Manifest checksum (manifest.sha256) and every entry checksum/tree hash are
  verified BEFORE a single target file is touched. Any mismatch aborts.
- A pre-restore safety snapshot of every existing target is written first, so
  the rollback itself can be rolled back (`--backup-dir <safety_dir> --yes`).
- Directories are MERGED, never rmtree'd: files added by the user after the
  snapshot are kept untouched and counted. Existing real directories are never
  replaced by files, and symlinks are never followed through destination subdirs.
- Atomic file replacement (write temp -> os.replace) avoids partial files.

Default backup dir: latest directory under $TOKENSAVER_DATA_DIR/backups or
$XDG_DATA_HOME/ai-agent-token-saver/backups (or ~/.local/share/...).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import tempfile

BACKUP_ROOT_ENV = "TOKENSAVER_DATA_DIR"


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_sha256(root: str) -> str:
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
                entries.append((rel, sha256_file(p)))
    for k, val in sorted(entries, key=lambda x: x[0].encode()):
        h.update((k + "\0" + val + "\n").encode())
    return h.hexdigest()


def data_dir() -> str:
    d = os.environ.get(BACKUP_ROOT_ENV)
    if d:
        return d
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(xdg, "ai-agent-token-saver")


def default_backup_root() -> str:
    return os.path.join(data_dir(), "backups")


def latest_backup(root: str) -> str:
    if not os.path.isdir(root):
        raise SystemExit(f"backup root not found: {root}")
    dirs = sorted(d for d in os.listdir(root)
                  if os.path.isfile(os.path.join(root, d, "manifest.json")))
    if not dirs:
        raise SystemExit(f"no backups under {root}")
    return os.path.join(root, dirs[-1])


def _audit(bdir: str, payload: dict) -> None:
    rec = {"ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), **payload}
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    try:
        lp = os.path.join(bdir, "rollback-log.jsonl")
        with open(lp, "a") as f:
            f.write(line)
        os.chmod(lp, 0o600)
    except OSError:
        pass
    try:
        ld = os.path.join(data_dir(), "logs")
        os.makedirs(ld, mode=0o700, exist_ok=True)
        lp = os.path.join(ld, "audit.jsonl")
        with open(lp, "a") as f:
            f.write(line)
        os.chmod(lp, 0o600)
    except OSError:
        pass


def restore_file(src: str, dst: str, expected_sha: str | None = None, dry: bool = False, mode: str | None = None) -> None:
    if dry:
        print(f"DRY file   {dst}")
        return
    parent = os.path.dirname(dst)
    os.makedirs(parent, mode=0o700, exist_ok=True)
    if os.path.isdir(dst) and not os.path.islink(dst):
        raise RuntimeError(f"refusing to overwrite existing directory with a file: {dst}")
    fd, tmp = tempfile.mkstemp(prefix=".tokensaver-restore-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            with open(src, "rb") as s:
                shutil.copyfileobj(s, f)
            f.flush()
            os.fsync(f.fileno())
        chmod_mode = int(mode, 8) & 0o777 if mode else (0o700 if (os.stat(src).st_mode & 0o111) else 0o600)
        os.chmod(tmp, chmod_mode or 0o600)
        os.replace(tmp, dst)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)
    if expected_sha and sha256_file(dst) != expected_sha:
        raise RuntimeError(f"checksum mismatch after restore: {dst}")


def restore_symlink(target: str, dst: str, dry: bool = False) -> None:
    if dry:
        print(f"DRY link   {dst} -> {target}")
        return
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    if os.path.lexists(dst):
        if os.path.isdir(dst) and not os.path.islink(dst):
            raise RuntimeError(f"refusing to delete directory to create symlink: {dst}")
        os.unlink(dst)
    os.symlink(target, dst)


def _existing_files(root: str) -> set[str]:
    out: set[str] = set()
    if not os.path.isdir(root) or os.path.islink(root):
        return out
    for dp, _, fn in os.walk(root, followlinks=False):
        for n in fn:
            out.add(os.path.relpath(os.path.join(dp, n), root))
    return out


def restore_tree(src_root: str, dst_root: str, dry: bool = False) -> tuple[int, int]:
    """Merge backup tree into destination without ever deleting extra files.

    Returns (restored_entries, kept_new_files).
    """
    extra_before = _existing_files(dst_root) - _existing_files(src_root)
    count = 0
    for dp, dn, fn in os.walk(src_root, followlinks=False):
        rel = os.path.relpath(dp, src_root)
        # Never traverse a symlinked source dir
        real_dn = []
        for d in sorted(dn):
            sdir = os.path.join(dp, d)
            target_dir = dst_root if rel == "." else os.path.join(dst_root, rel)
            dd = os.path.join(target_dir, d)
            if os.path.islink(sdir):
                restore_symlink(os.readlink(sdir), dd, dry)
                count += 1
            elif os.path.islink(dd):
                raise RuntimeError(f"refusing to restore through symlinked subdirectory: {dd}")
            else:
                if not dry:
                    os.makedirs(dd, mode=0o700, exist_ok=True)
                    os.chmod(dd, 0o700)
                real_dn.append(d)
        dn[:] = real_dn
        for n in sorted(fn):
            s = os.path.join(dp, n)
            d = dst_root if rel == "." else os.path.join(dst_root, rel)
            dst_p = os.path.join(d, n)
            if os.path.islink(s):
                restore_symlink(os.readlink(s), dst_p, dry)
            else:
                restore_file(s, dst_p, sha256_file(s), dry)
            count += 1
    return count, len(extra_before)


def _entry_dst(e: dict, prefix: str) -> str:
    abs_src = e.get("source_abs") or e.get("source")
    if not abs_src or not os.path.isabs(abs_src):
        raise SystemExit(f"manifest entry has non-absolute source_abs: {abs_src}")
    if abs_src in ("/",):
        raise SystemExit("refusing root path entry")
    if prefix != "/":
        dst = os.path.normpath(os.path.join(prefix, abs_src.lstrip("/")))
        if os.path.commonpath([dst, prefix]) != prefix:
            raise SystemExit(f"path escapes target-prefix: {dst}")
        return dst
    return abs_src


def _pre_verify(bdir: str, manifest: dict) -> None:
    sidecar = os.path.join(bdir, "manifest.json.sha256")
    mp = os.path.join(bdir, "manifest.json")
    if os.path.isfile(sidecar):
        with open(sidecar) as _sf:
            expected = _sf.read().strip().split()[0]
        actual = sha256_file(mp)
        if actual != expected:
            raise SystemExit("manifest integrity check failed (manifest.json changed since backup)")
    rb = os.path.realpath(bdir)
    for e in manifest.get("entries", []):
        if e.get("missing") or e.get("recorded_only"):
            continue
        src = os.path.realpath(os.path.join(bdir, e["backup_rel"]))
        if src != rb and not src.startswith(rb + os.sep):
            raise SystemExit(f"backup_rel escapes backup dir: {e.get('backup_rel')}")
        if not os.path.lexists(src):
            raise SystemExit(f"backup item missing (aborting before any change): {src}")
        kind = e.get("type")
        if kind == "file" and e.get("sha256") and sha256_file(src) != e["sha256"]:
            raise SystemExit(f"backup file checksum mismatch (nothing touched): {src}")
        if kind == "dir" and e.get("tree_sha256") and tree_sha256(src) != e["tree_sha256"]:
            raise SystemExit(f"backup directory checksum mismatch (nothing touched): {src}")


def _safety_snapshot(targets: list[str], bdir: str) -> str | None:
    existing = [t for t in dict.fromkeys(targets) if os.path.lexists(t)]
    if not existing:
        return None
    ts = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    sdir = os.path.join(bdir, "pre-restore-safety", ts)
    n = 1
    base = sdir
    while os.path.exists(sdir):
        n += 1
        sdir = f"{base}-{n}"
    os.makedirs(sdir, mode=0o700)
    os.chmod(sdir, 0o700)
    entries = []
    for i, src in enumerate(existing):
        backup_rel = os.path.join("files", f"{i}-{os.path.basename(src) or 'root'}")
        dst = os.path.join(sdir, backup_rel)
        os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
        if os.path.islink(src):
            os.symlink(os.readlink(src), dst)
            kind = "symlink"
            ent = {"source": src, "source_abs": src, "backup_rel": backup_rel, "type": kind, "target": os.readlink(src)}
        elif os.path.isdir(src):
            shutil.copytree(src, dst, symlinks=True, copy_function=shutil.copy2)
            for dp, dn, fn in os.walk(dst):
                for x in dn:
                    p = os.path.join(dp, x)
                    if not os.path.islink(p):
                        os.chmod(p, 0o700)
                for x in fn:
                    p = os.path.join(dp, x)
                    if not os.path.islink(p):
                        os.chmod(p, 0o700 if (os.stat(p).st_mode & 0o111) else 0o600)
            kind = "dir"
            ent = {"source": src, "source_abs": src, "backup_rel": backup_rel, "type": kind,
                   "tree_sha256": tree_sha256(dst)}
        else:
            shutil.copy2(src, dst)
            os.chmod(dst, os.stat(src).st_mode & 0o777 or 0o600)
            kind = "file"
            ent = {"source": src, "source_abs": src, "backup_rel": backup_rel, "type": kind,
                   "sha256": sha256_file(dst), "mode": oct(os.stat(dst).st_mode & 0o777)}
        entries.append(ent)
    raw = json.dumps({"created_at": datetime.datetime.now().astimezone().isoformat(),
                      "reason": "pre-restore safety snapshot", "entries": entries},
                     indent=2, ensure_ascii=False).encode()
    mp = os.path.join(sdir, "manifest.json")
    with open(mp, "wb") as f:
        f.write(raw)
    os.chmod(mp, 0o600)
    with open(mp + ".sha256", "w") as f:
        f.write(hashlib.sha256(raw).hexdigest() + "\n")
    os.chmod(mp + ".sha256", 0o600)
    return sdir


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--backup-dir", default=None)
    ap.add_argument("--target-prefix", default="/")
    ap.add_argument("--dry-run", action="store_true", help="preview only (also the default without --yes)")
    ap.add_argument("--yes", action="store_true", help="explicit confirmation required to write/restore")
    args = ap.parse_args()

    root = default_backup_root()
    bdir = os.path.abspath(args.backup_dir) if args.backup_dir else latest_backup(root)
    manifest_path = os.path.join(bdir, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise SystemExit(f"manifest missing: {manifest_path}")
    with open(manifest_path) as _mf:
        manifest = json.load(_mf)
    prefix = os.path.abspath(args.target_prefix)
    dry = args.dry_run or not args.yes

    # Verify EVERY backup artifact before touching a single target file.
    _pre_verify(bdir, manifest)

    planned = []
    for e in manifest.get("entries", []):
        if e.get("missing") or e.get("recorded_only"):
            continue
        planned.append((e, _entry_dst(e, prefix), os.path.join(bdir, e["backup_rel"])))

    safety_dir = None
    if not dry:
        safety_dir = _safety_snapshot([d for _, d, _ in planned], bdir)

    restored = 0
    skipped = 0
    kept_total = 0
    for e, dst, src_backup in planned:
        if os.path.islink(src_backup):
            restore_symlink(e.get("target") or os.readlink(src_backup), dst, dry)
            restored += 1
        elif (e.get("type") == "dir") or (os.path.isdir(src_backup) and not os.path.islink(src_backup)):
            n, kept = restore_tree(src_backup, dst, dry)
            kept_total += kept
            restored += 1
            print(f"{'DRY' if dry else 'OK ':3} tree   {e.get('source')} ({n} backed-up entries restored/merged; {kept} newer user files kept)")
        elif os.path.lexists(src_backup):
            restore_file(src_backup, dst, e.get("sha256"), dry, e.get("mode"))
            restored += 1
            print(f"{'DRY' if dry else 'OK ':3} file   {e.get('source')}")
        else:
            print(f"WARN missing backup item: {e.get('source')}")
            skipped += 1

    summary = {"restored": restored, "skipped": skipped, "kept_new_files": kept_total,
               "backup": bdir, "safety_backup": safety_dir, "dry_run": dry}
    _audit(bdir, {"event": "snapshot-rollback-dry-run" if dry else "snapshot-rollback-applied", **summary})
    print(f"rollback {'preview (no files changed; pass --yes to apply)' if dry else 'applied'}: "
          f"{restored} restored, {skipped} skipped, {kept_total} newer files kept, safety_backup={safety_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
