#!/usr/bin/env python3
"""Pre-commit/CI guard: reject personal paths, credentials, or private local files."""
from __future__ import annotations

import os
import re
import sys

PATTERNS = [
    (re.compile(r"/home/[A-Za-z0-9._-]+/"), "personal absolute home path"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@gmail\.com\b", re.I), "personal gmail address"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[abpr]-[0-9A-Za-z-]{10,})\b"), "credential-like token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key block"),
    (re.compile(r"(?i)authorization:\s*bearer\s+[A-Za-z0-9._-]{12,}"), "bearer token"),
]
FORBIDDEN_NAMES = {"auth.json", "service.json", "local-profile.json", "service.json.bak", ".env"}
FORBIDDEN_PREFIXES = ("local/",)
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".pytest_cache", "dist", "build"}


def main(root: str) -> int:
    root = os.path.abspath(root)
    problems = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir.startswith(FORBIDDEN_PREFIXES):
            dirnames[:] = []
            continue
        for fn in filenames:
            rel = os.path.normpath(os.path.join(rel_dir, fn))
            if fn in FORBIDDEN_NAMES:
                problems.append((rel, "forbidden local/secret filename"))
                continue
            if rel.endswith((".pyc", ".db", ".sqlite")):
                problems.append((rel, "binary/db artifact in repo"))
                continue
            p = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(p) > 2 * 1024 * 1024:
                    problems.append((rel, "file larger than 2MB"))
                    continue
                text = open(p, errors="ignore").read()
            except OSError:
                continue
            for rx, why in PATTERNS:
                m = rx.search(text)
                if m:
                    # allow the documented placeholder in check script itself
                    if rel == os.path.join("scripts", "check_privacy.py"):
                        continue
                    problems.append((rel, f"{why}: {m.group(0)[:12]}…"))
    if problems:
        for rel, why in problems:
            print(f"PRIVACY CHECK FAILED: {rel}: {why}")
        return 1
    print("privacy check OK: no personal paths, emails, credential patterns or private files found")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
