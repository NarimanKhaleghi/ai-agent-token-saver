#!/usr/bin/env python3
"""Restore a pre-change snapshot produced by tokensaver backup.

Usage:
  python3 scripts/rollback.py [--backup-dir DIR] [--target-prefix DIR] [--dry-run]

Default backup dir: latest directory under $XDG_DATA_HOME/ai-agent-token-saver/backups
(or ~/.local/share/ai-agent-token-saver/backups).

Default target prefix: "/" (the real home directory).  Use a temporary prefix
to rehearse a rollback against a disposable copy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def default_backup_root() -> str:
    data = os.environ.get("XDG_DATA_HOME")
    if data:
        return os.path.join(data, "ai-agent-token-saver", "backups")
    return os.path.expanduser("~/.local/share/ai-agent-token-saver/backups")


def latest_backup(root: str) -> str:
    if not os.path.isdir(root):
        raise SystemExit(f"backup root not found: {root}")
    dirs = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    if not dirs:
        raise SystemExit(f"no backups under {root}")
    return os.path.join(root, dirs[-1])


def restore_file(src: str, dst: str, expected_sha: str | None, dry: bool) -> None:
    if dry:
        print(f"DRY file   {dst}")
        return
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    if os.path.lexists(dst):
        if os.path.isdir(dst) and not os.path.islink(dst):
            shutil.rmtree(dst)
        else:
            os.unlink(dst)
    shutil.copy2(src, dst, follow_symlinks=False)
    if expected_sha and sha256_file(dst) != expected_sha:
        raise SystemExit(f"checksum mismatch after restore: {dst}")


def restore_symlink(target: str, dst: str, dry: bool) -> None:
    if dry:
        print(f"DRY link   {dst} -> {target}")
        return
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    if os.path.lexists(dst):
        if os.path.isdir(dst) and not os.path.islink(dst):
            shutil.rmtree(dst)
        else:
            os.unlink(dst)
    os.symlink(target, dst)


def restore_tree(src_root: str, dst_root: str, dry: bool) -> int:
    count = 0
    if dry:
        for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
            rel = os.path.relpath(dirpath, src_root)
            for n in list(dirnames) + filenames:
                s = os.path.join(dirpath, n)
                d = os.path.normpath(os.path.join(dst_root, rel, n))
                if os.path.islink(s):
                    print(f"DRY link   {d} -> {os.readlink(s)}")
                elif os.path.isdir(s):
                    print(f"DRY dir    {d}")
                else:
                    print(f"DRY file   {d}")
                count += 1
        return count
    parent = os.path.dirname(dst_root)
    os.makedirs(parent, mode=0o700, exist_ok=True)
    if os.path.lexists(dst_root):
        if os.path.isdir(dst_root) and not os.path.islink(dst_root):
            shutil.rmtree(dst_root)
        else:
            os.unlink(dst_root)
    shutil.copytree(src_root, dst_root, symlinks=True, copy_function=shutil.copy2)
    # tighten backup-sourced permissions: keep exec bit, clear group/other bits
    for dirpath, dirnames, filenames in os.walk(dst_root, followlinks=False):
        for n in dirnames:
            p = os.path.join(dirpath, n)
            if not os.path.islink(p):
                os.chmod(p, 0o700)
        for n in filenames:
            p = os.path.join(dirpath, n)
            if not os.path.islink(p):
                cur = os.stat(p).st_mode
                os.chmod(p, 0o700 if (cur & 0o111) else 0o600)
            count += 1
    return count


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--backup-dir", default=None)
    ap.add_argument("--target-prefix", default="/")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    root = default_backup_root()
    bdir = os.path.abspath(args.backup_dir) if args.backup_dir else latest_backup(root)
    manifest_path = os.path.join(bdir, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise SystemExit(f"manifest missing: {manifest_path}")
    manifest = json.load(open(manifest_path))
    prefix = os.path.abspath(args.target_prefix)
    files_root = os.path.join(bdir, "files")

    restored = 0
    skipped = 0
    for e in manifest.get("entries", []):
        if e.get("missing") or e.get("recorded_only"):
            skipped += 1
            continue
        abs_src = e.get("source_abs") or e["source"]
        if prefix != "/" and abs_src.startswith("/"):
            dst = os.path.join(prefix, abs_src.lstrip("/"))
        else:
            dst = abs_src
        src_orig = e["source"]
        src_backup = os.path.join(bdir, e["backup_rel"])
        if "target" in e and os.path.islink(src_backup):
            restore_symlink(e["target"], dst, args.dry_run)
            restored += 1
        elif os.path.isdir(src_backup) and not os.path.islink(src_backup):
            n = restore_tree(src_backup, dst, args.dry_run)
            restored += 1
            print(f"{'DRY' if args.dry_run else 'OK ':3} tree   {src_orig} ({n} entries)")
        elif os.path.lexists(src_backup):
            restore_file(src_backup, dst, e.get("sha256"), args.dry_run)
            restored += 1
            print(f"{'DRY' if args.dry_run else 'OK ':3} file   {src_orig}")
        else:
            print(f"WARN missing backup item: {src_orig}")
            skipped += 1

    print(f"rollback {'preview' if args.dry_run else 'complete'}: {restored} restored, {skipped} skipped, backup={bdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
