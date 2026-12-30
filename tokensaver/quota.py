"""Read-only OpenCode Go usage snapshot.

The credential is read directly from the local OpenCode database (read-only
SQLite URI) into memory and never printed, logged or persisted anywhere.
"""
from __future__ import annotations

import json
import sqlite3
import urllib.request
from dataclasses import dataclass, asdict

from . import config

USAGE_URL = "https://opencode.ai/inference/go/v1/usage"
MODELS_URL = "https://opencode.ai/inference/go/v1/models"
UA = "opencode/2.7.0 tokensaver"


def _connect_ro(db: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def _go_access_token() -> str | None:
    db = config.opencode_db_path()
    if not __import__("os").path.isfile(db):
        return None
    try:
        con = _connect_ro(db)
    except Exception:
        return None
    try:
        row = con.execute(
            "SELECT value FROM credential WHERE integration_id='opencode' AND active=1 "
            "ORDER BY time_created DESC LIMIT 1"
        ).fetchone()
        if row:
            try:
                obj = json.loads(row[0])
                if isinstance(obj, dict):
                    return obj.get("access") or obj.get("access_token") or None
                if isinstance(row[0], str) and len(row[0]) > 20:
                    return row[0]
            except Exception:
                if isinstance(row[0], str) and len(row[0]) > 20:
                    return row[0]
    finally:
        con.close()
    # fallback: auth.json entry named opencode
    auth = __import__("os").path.join(config.opencode_data_dir(), "auth.json")
    try:
        data = json.load(open(auth))
        entry = data.get("opencode") if isinstance(data, dict) else None
        if isinstance(entry, dict):
            return entry.get("key") or entry.get("access") or entry.get("access_token")
    except Exception:
        pass
    return None


@dataclass
class UsageSnapshot:
    ok: bool
    error: str | None = None
    rolling: dict | None = None
    weekly: dict | None = None
    monthly: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def fetch_usage() -> UsageSnapshot:
    tok = _go_access_token()
    if not tok:
        return UsageSnapshot(False, "no opencode credential found")
    req = urllib.request.Request(USAGE_URL, headers={"Authorization": f"Bearer {tok}", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
        u = (data or {}).get("usage") or {}
        return UsageSnapshot(
            True,
            rolling=u.get("rolling"),
            weekly=u.get("weekly"),
            monthly=u.get("monthly"),
        )
    except Exception as e:  # never include the token in error text
        return UsageSnapshot(False, f"{type(e).__name__}")


def fetch_go_catalog() -> list[dict] | None:
    req = urllib.request.Request(MODELS_URL, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.load(r)
        items = d.get("data") if isinstance(d, dict) else d
        return items if isinstance(items, list) else None
    except Exception:
        return None
