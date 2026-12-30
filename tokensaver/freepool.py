"""Free-model pool registry: live catalogs, privacy/region gates, health lanes."""
from __future__ import annotations

import base64
import datetime
import gzip
import json
import os
import sqlite3
import subprocess
from typing import Any

from . import config, quota


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _models_dev_catalog(db_path: str) -> dict | None:
    if not os.path.isfile(db_path):
        return None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        row = con.execute("SELECT value FROM kv WHERE key='models-dev:v11:catalog'").fetchone()
        con.close()
        if not row:
            return None
        d = json.loads(row[0])
        return json.loads(gzip.decompress(base64.b64decode(d["base"])).decode())
    except Exception:
        return None


def _opencode_free_models(binary: str | None, catalog: list | None, model_ids: list[str]) -> list[dict]:
    """Return metadata for cost-zero models under the official `opencode` provider."""
    meta = {}
    if catalog:
        for e in catalog:
            pid = ((e.get("info") or {}).get("id") if isinstance(e, dict) else None)
            if pid == "opencode":
                ms = e.get("models") or []
                if isinstance(ms, dict):
                    ms = list(ms.values())
                for m in ms:
                    c = m.get("cost") or []
                    free = False
                    if isinstance(c, list) and c:
                        free = all((x.get("input", 0) == 0 and x.get("output", 0) == 0) for x in c if isinstance(x, dict))
                    elif isinstance(c, dict):
                        free = c.get("input") == 0 and c.get("output") == 0
                    if free:
                        meta[m.get("id")] = m
    out = []
    for mid in model_ids:
        if mid not in meta:
            continue
        m = meta[mid]
        out.append({
            "id": mid, "provider": "opencode", "lane": "opencode-native",
            "name": m.get("name") or mid, "free": True, "training": m.get("training"),
            "zdr": m.get("zdr"), "limited_regions": m.get("limited_regions"),
            "context": (m.get("limit") or {}).get("context"), "tools": True,
            "source": "opencode-cli+models-dev-cache",
        })
    return out


def _go_free_models(go_catalog: list[dict] | None) -> list[dict]:
    out = []
    for m in go_catalog or []:
        if not isinstance(m, dict) or m.get("type") != "chat":
            continue
        cost = ((m.get("cost") or {}).get("text")) or {}
        pin = ((cost.get("input") or {}).get("price"))
        pout = ((cost.get("output") or {}).get("price"))
        mid = m.get("id", "")
        is_free = (pin == 0 and pout == 0) or mid.endswith("-free") or mid.startswith("iceman")
        if not is_free:
            continue
        go = m.get("go") or {}
        mu = go.get("monthly_usage")
        limit_go = (mu or {}).get("go") if isinstance(mu, dict) else mu
        out.append({
            "id": mid, "provider": "opencode-go", "lane": "opencode-go",
            "name": m.get("name") or mid, "free": pin == 0 and pout == 0,
            "training": go.get("training"), "zdr": go.get("zdr"),
            "limited_regions": go.get("limited_regions"),
            "context": (m.get("limit") or {}).get("context"),
            "output": (m.get("limit") or {}).get("output"),
            "tools": bool(((m.get("capabilities") or {}).get("tools") or {}).get("supported")),
            "effort": ((m.get("capabilities") or {}).get("reasoning") or {}).get("effort"),
            "monthly_usage_go": limit_go,
            "release_date": m.get("release_date"),
            "source": "go-v1-models",
        })
    return out


def _free_oc_lane(opencode_config_text: str | None, home: str) -> list[dict]:
    if not opencode_config_text:
        return []
    from . import jsonc
    try:
        data = jsonc.loads(opencode_config_text)
    except Exception:
        return []
    prov = ((data.get("providers") or {}).get("free-oc") or {})
    base = ((prov.get("settings") or {}).get("baseURL")) or ""
    if "127.0.0.1" not in base and "localhost" not in base:
        return []
    lanes = []
    for mid, m in (prov.get("models") or {}).items():
        lanes.append({
            "id": mid, "provider": "free-oc", "lane": "free-oc",
            "name": m.get("name") or mid, "free": True, "training": None, "zdr": None,
            "limited_regions": None, "context": (m.get("limit") or {}).get("context"),
            "tools": True, "source": "custom-provider",
        })
    return lanes


def _health_from_free_oc(home: str, now_ms: float) -> dict[str, dict]:
    p = os.path.join(home, ".local/state/free-oc/quota.json")
    out = {}
    try:
        q = json.load(open(p))
        buckets = q.get("buckets") or {}
        for k, v in buckets.items():
            mid = v.get("model") or k.split("|")[0]
            until = v.get("until") or 0
            st = v.get("status")
            entry = out.setdefault(mid, {"status": "healthy", "cooldown_until": None, "last_error": None})
            if until > now_ms:
                entry.update({"status": "cooldown", "cooldown_until": until, "last_error": f"{st} {v.get('type')}"})
            elif st and st >= 400:
                entry.update({"status": "unknown", "last_error": f"{st} {v.get('type')} (cooldown expired)"})
    except Exception:
        pass
    return out


def build_registry(profile_free_pool: dict, home: str | None = None, offline: bool = False) -> dict:
    home = os.path.abspath(home or config.home())
    now = datetime.datetime.now().astimezone()
    now_ms = now.timestamp() * 1000

    go_cat = None if offline else quota.fetch_go_catalog()
    if go_cat:
        os.makedirs(config.data_dir(), mode=0o700, exist_ok=True)
        snap = os.path.join(config.data_dir(), "catalog", f"go-models-{now.strftime('%Y%m%d')}.json")
        os.makedirs(os.path.dirname(snap), mode=0o700, exist_ok=True)
        with open(snap, "w") as f:
            json.dump({"fetched_at": _now(), "data": go_cat}, f)
        os.chmod(snap, 0o600)

    # official opencode CLI model list (free models offered directly by the client)
    model_ids: list[str] = []
    binary = config.find_opencode_binary()
    if binary:
        try:
            env = dict(os.environ)
            if home != config.home():
                env.update({"HOME": home, "XDG_DATA_HOME": os.path.join(home, ".local/share"),
                            "XDG_CONFIG_HOME": os.path.join(home, ".config"),
                            "XDG_STATE_HOME": os.path.join(home, ".local/state")})
            r = subprocess.run([binary, "models"], capture_output=True, text=True, timeout=30, env=env)
            for line in (r.stdout or "").splitlines():
                line = line.strip()
                if line.startswith("opencode/"):
                    model_ids.append(line.split("/", 1)[1])
        except Exception:
            pass
    catalog = _models_dev_catalog(config.opencode_db_path())

    cfg_text = None
    for p in config.opencode_config_files():
        try:
            cfg_text = open(p).read()
        except Exception:
            pass

    models: list[dict] = []
    seen = set()

    def add(m: dict, source_default: str) -> None:
        key = (m["provider"], m["id"])
        if key in seen:
            return
        seen.add(key)
        m.setdefault("source", source_default)
        models.append(m)

    for m in _opencode_free_models(binary, catalog, model_ids):
        add(m, "opencode-native")
    for m in _go_free_models(go_cat):
        add(m, "go")
    for m in _free_oc_lane(cfg_text, home):
        add(m, "free-oc")

    free_oc_health = _health_from_free_oc(home, now_ms)
    probe_cache = {}
    try:
        probe_cache = json.load(open(os.path.join(config.data_dir(), "free-probes.json")))
    except Exception:
        probe_cache = {}

    allow_training = profile_free_pool.get("allow_training", "off")
    allow_regions = bool(profile_free_pool.get("allow_limited_regions", False))

    for m in models:
        status = "eligible"
        reasons = []
        if not m.get("tools", True):
            status = "excluded"
            reasons.append("no tool calling")
        tr = m.get("training")
        if tr is True and allow_training == "off":
            status = "excluded" if status == "eligible" else status
            reasons.append("training data use not allowed by profile")
        elif tr is True and allow_training == "public-only":
            m["data_scope"] = "public-only"
        elif tr is False:
            m["data_scope"] = "any"
        else:
            if m.get("data_scope") is None:
                m["data_scope"] = "public-only"
            if tr is None:
                reasons.append("data-use terms unknown; treated as public-only")
        if m.get("limited_regions") is True and not allow_regions:
            status = "excluded" if status == "eligible" else status
            reasons.append("limited regions (never bypassed)")
        if m.get("lane") == "free-oc":
            h = free_oc_health.get(m["id"])
            if h:
                if h["status"] == "cooldown":
                    if status == "eligible":
                        status = "cooldown"
                    m["cooldown_until"] = h["cooldown_until"]
                    reasons.append(h["last_error"] or "cooldown")
                elif h["status"] == "unknown" and status == "eligible":
                    status = "unknown"
                    reasons.append(h["last_error"] or "last probe failed")
            else:
                if status == "eligible":
                    status = "unprobed"  # never used until qualified
                    reasons.append("not yet qualified by health+tools probe")
        else:
            if status == "eligible":
                status = "unprobed"
                reasons.append("not yet qualified by health+tools probe")
        pc = probe_cache.get(f"{m['provider']}/{m['id']}")
        if pc and pc.get("status") == "healthy" and status in ("unprobed", "unknown"):
            status = "healthy"
            reasons = [r for r in reasons if "probe" not in r]
            m["qualified"] = {"checked_at": pc.get("checked_at"), "tests": pc.get("tests"), "evidence": pc.get("evidence")}
        elif pc and pc.get("status") == "failed" and status == "unprobed":
            status = "failed"
            reasons.append(pc.get("error") or "probe failed")
        m["status"] = status
        m["reasons"] = reasons
        m["checked_at"] = now.isoformat(timespec="seconds")

    registry = {
        "version": 1,
        "generated_at": now.isoformat(timespec="seconds"),
        "policy": {
            "allow_training": allow_training,
            "allow_limited_regions": allow_regions,
        },
        "catalog_source": {"go_models": "live" if go_cat else "unavailable/offline",
                           "opencode_native": len(model_ids)},
        "models": models,
    }
    reg_path = os.path.join(config.data_dir(), "free-models.json")
    os.makedirs(config.data_dir(), mode=0o700, exist_ok=True)
    tmp = reg_path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(registry, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, reg_path)
    return registry


def select_helper(registry: dict, data_scope: str = "public") -> dict | None:
    """Deterministic pick among qualified/healthy models for light tasks."""
    cands = []
    for m in registry.get("models", []):
        if m.get("status") != "healthy":
            continue
        ds = m.get("data_scope", "public-only")
        if data_scope != "public" and ds != "any":
            continue
        cands.append(m)
    def score(m: dict) -> tuple:
        # prefer native official lane, non-training, zdr, big context, small id for determinism
        lane_rank = {"opencode-native": 0, "opencode-go": 1, "free-oc": 2}.get(m.get("lane"), 3)
        return (lane_rank, 1 if m.get("training") else 0, 1 if m.get("zdr") else 0,
                -(m.get("context") or 0), m["id"])
    cands.sort(key=score)
    return cands[0] if cands else None
