"""Append-only, private audit log for state-changing operations.

Never logs file contents or secrets. Keys that could hold raw text/secrets are
omitted and string values are scrubbed for credential patterns and truncated.
Audit I/O failures never break or roll back a user operation.
"""
from __future__ import annotations

import datetime
import json
import os
import re
from typing import Any

from . import config

_DROP_KEYS = {"content", "body", "text", "raw", "secret", "token", "password", "api_key", "authorization", "env"}
_SECRET_VAL = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._\-]{16,})"
)


def _clean(v: Any, depth: int = 0) -> Any:
    if depth > 3:
        return None
    if isinstance(v, str):
        s = _SECRET_VAL.sub("[redacted]", v)
        return s[:500]
    if isinstance(v, (bool, int, float)) or v is None:
        return v
    if isinstance(v, dict):
        return {str(k)[:60]: _clean(val, depth + 1) for k, val in v.items()
                if str(k).lower() not in _DROP_KEYS}
    if isinstance(v, (list, tuple)):
        return [_clean(x, depth + 1) for x in list(v)[:100]]
    return str(type(v).__name__)


def log_path() -> str:
    return os.path.join(config.data_dir(), "logs", "audit.jsonl")


def log(event: str, **fields: Any) -> None:
    try:
        p = log_path()
        d = os.path.dirname(p)
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        rec = {"ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "event": str(event)[:80]}
        rec.update(_clean(fields))
        with open(p, "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        os.chmod(p, 0o600)
    except Exception:
        pass
