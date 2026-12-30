"""Catalog-price cost estimates for benchmark/usage reporting (read-only, cached)."""
from __future__ import annotations

import datetime
import json
import os
import time
from typing import Any

from . import config, quota

# Small offline fallback so reports still work without network. Values are USD per 1M tokens,
# from the OpenCode Go catalog snapshot; live catalog overrides them when available.
FALLBACK = {
    "deepseek-v4.1-flash": {"input": 0.15, "cache_read": 0.003, "output": 0.60, "multiplier": 2.0},
    "hy4-flash": {"input": 0.07, "cache_read": 0.003, "output": 0.281, "multiplier": 1.0},
    "kimi-k3.2-flash": {"input": 0.30, "cache_read": 0.006, "output": 1.20, "multiplier": 1.0},
}
_CACHE_TTL = 24 * 3600


def _cache_path() -> str:
    return os.path.join(config.data_dir(), "catalog", "go-models.json")


def _load_cached() -> dict[str, dict] | None:
    p = _cache_path()
    try:
        if os.path.isfile(p) and time.time() - os.path.getmtime(p) < _CACHE_TTL:
            with open(p) as f:
                d = json.load(f)
            items = d.get("models") if isinstance(d, dict) else d
            if isinstance(items, list):
                return {m.get("id"): m for m in items if isinstance(m, dict) and m.get("id")}
    except Exception:
        pass
    return None


def catalog(refresh: bool = False) -> dict[str, dict]:
    if not refresh:
        c = _load_cached()
        if c is not None:
            return c
    live = quota.fetch_go_catalog()
    if isinstance(live, list):
        items = [m for m in live if isinstance(m, dict) and m.get("id")]
        try:
            p = _cache_path()
            os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"fetched_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "models": items}, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, p)
        except OSError:
            pass
        return {m["id"]: m for m in items}
    return {}


def _mid(model: str) -> str:
    m = model.split("/", 1)[-1] if "/" in model else model
    return m.split("#", 1)[0]


def _prices(model: str, cat: dict[str, dict]) -> dict[str, Any] | None:
    mid = _mid(model)
    prov = model.split("/", 1)[0] if "/" in model else ""
    if prov == "opencode" or mid.endswith("-free") or "contributor" in mid:
        return {"input": 0.0, "cache_read": 0.0, "cache_write": 0.0, "output": 0.0, "multiplier": 1.0, "source": "free"}
    m = cat.get(mid)
    if m:
        cost = m.get("cost") or {}
        text = cost.get("text") or {}
        def price(node: Any) -> float:
            if isinstance(node, (int, float)):
                return float(node)
            if isinstance(node, dict):
                v = node.get("price")
                return float(v) if isinstance(v, (int, float)) else 0.0
            return 0.0
        inp = text.get("input") or {}
        factors = [float(x.get("factor")) for x in (cost.get("multipliers") or [])
                   if isinstance(x, dict) and isinstance(x.get("factor"), (int, float))]
        return {
            "input": price(inp),
            "cache_read": price((inp.get("cache") or {}).get("read") if isinstance(inp, dict) else None),
            "cache_write": price((inp.get("cache") or {}).get("write") if isinstance(inp, dict) else None),
            "output": price(text.get("output")),
            "multiplier": max(factors) if factors else 1.0,
            "source": "live-catalog",
        }
    fb = FALLBACK.get(mid)
    if fb:
        return {**fb, "cache_write": fb.get("cache_write", 0.0), "source": "offline-fallback"}
    return None


def estimate(model: str, tokens: dict | None) -> dict[str, Any] | None:
    """Estimate USD cost for one result. Reasoning tokens are priced as output (conservative)."""
    if not isinstance(tokens, dict):
        return None
    p = _prices(model, catalog())
    if p is None:
        return None
    unc = float(tokens.get("input") or 0)
    cr = float(tokens.get("cache_read") or 0)
    cw = float(tokens.get("cache_write") or 0)
    out = float(tokens.get("output") or 0) + float(tokens.get("reasoning") or 0)
    base = (unc * p["input"] + cr * p["cache_read"] + cw * p["cache_write"] + out * p["output"]) / 1_000_000.0
    return {
        "usd": round(base, 6),
        "usd_worst_multiplier": round(base * float(p.get("multiplier", 1.0)), 6),
        "multiplier_max": p.get("multiplier", 1.0),
        "price_source": p.get("source"),
        "assumes_reasoning_as_output": True,
    }


def sum_tokens(items: list[dict]) -> dict[str, int]:
    out = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "reasoning": 0}
    for t in items:
        if isinstance(t, dict):
            for k in out:
                out[k] += int(t.get(k) or 0)
    return out


def summarize_result(result: dict) -> None:
    """Attach cost_estimate to each benchmark result (mutates report in place)."""
    for r in result.get("results", []) or []:
        toks = r.get("tokens")
        if not isinstance(toks, dict) and isinstance(r.get("turns"), list):
            toks = sum_tokens([(t.get("tokens") or {}) for t in r["turns"]])
        if isinstance(toks, dict):
            r["cost_estimate"] = estimate(str(r.get("model") or ""), toks)
