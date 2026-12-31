"""Isolated benchmark runner with a Go-allowance circuit breaker.

Every run happens in a throw-away HOME (own config/data/state/cache) with a private
`opencode --standalone` server.  The live service and user config are never touched.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

from . import config, jsonc, pricing, quota

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FREE_MODELS = ["opencode/deepseek-v4.1-flash-free#low"]


def _copy_auth(env_home: str) -> None:
    src = os.path.join(config.opencode_data_dir(), "auth.json")
    if os.path.isfile(src):
        dst_dir = os.path.join(env_home, ".local/share/opencode")
        os.makedirs(dst_dir, mode=0o700, exist_ok=True)
        dst = os.path.join(dst_dir, "auth.json")
        shutil.copy2(src, dst)
        os.chmod(dst, 0o600)


def make_isolated_home(profile: str | None = None, label: str = "run", copy_db: bool = True) -> dict:
    """Create an isolated HOME with the user's providers/auth and optional plugin profile.

    Returns a dict with paths and env.  Caller should remove root when done.
    """
    base = os.path.join(config.data_dir(), "tmp")
    config.ensure_private_dir(config.data_dir())
    os.makedirs(base, mode=0o700, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    root = tempfile.mkdtemp(prefix=f"ts-{label}-", dir=base)
    os.chmod(root, 0o700)
    home = os.path.join(root, "home")
    cfg_dir = os.path.join(home, ".config/opencode")
    data_dir = os.path.join(home, ".local/share/opencode")
    ts_data = os.path.join(home, ".local/share/ai-agent-token-saver")
    for d in (cfg_dir, data_dir, ts_data, os.path.join(home, ".local/state"), os.path.join(home, ".cache")):
        os.makedirs(d, mode=0o700, exist_ok=True)
    # copy providers/model from real config, drop mcp and plugin entries
    real_cfg = config.primary_config_file()
    text = open(real_cfg).read() if os.path.isfile(real_cfg) else '{"$schema":"https://opencode.ai/config.json"}'
    try:
        for key in ("mcp", "plugins", "instructions", "skills", "tool_output", "compaction", "update"):
            text = jsonc.remove_object_key(text, [key])
    except Exception:
        pass
    if profile is not None:
        # apply the profile's config overrides to the isolated copy (never to the real config)
        prow = os.path.join(REPO_ROOT, "profiles", f"{profile}.json")
        if not os.path.isfile(prow):
            prow = os.path.join(config.runtime_dir(), "profiles", f"{profile}.json")
        try:
            pdata = json.load(open(prow))
            c = pdata.get("config") or {}
            if c.get("update") is not None:
                text = jsonc.set_object_key(text, ["update"], c["update"])
            comp = c.get("compaction") or {}
            if "keep_tokens" in comp:
                text = jsonc.set_object_key(text, ["compaction", "keep", "tokens"], comp["keep_tokens"])
            if "buffer" in comp:
                text = jsonc.set_object_key(text, ["compaction", "buffer"], comp["buffer"])
            to = c.get("tool_output") or {}
            for k in ("max_lines", "max_bytes"):
                if k in to:
                    text = jsonc.set_object_key(text, ["tool_output", k], to[k])
        except Exception:
            pass
        # register the real runtime plugin against an isolated data dir
        pkg = config.plugin_runtime_dir()
        text = jsonc.array_add_unique(
            text, ["plugins"], {"package": pkg, "options": {"profile": profile}},
            lambda v: isinstance(v, dict) and v.get("package") == pkg,
        )
        os.makedirs(os.path.join(ts_data, "runtime/profiles"), mode=0o700, exist_ok=True)
        src = os.path.join(config.runtime_dir(), "profiles", f"{profile}.json")
        if not os.path.isfile(src):
            src = os.path.join(REPO_ROOT, "profiles", f"{profile}.json")
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(ts_data, "runtime/profiles", f"{profile}.json"))
        reg = os.path.join(config.data_dir(), "free-models.json")
        if os.path.isfile(reg):
            shutil.copy2(reg, os.path.join(ts_data, "free-models.json"))
    with open(os.path.join(cfg_dir, "opencode.json"), "w") as f:
        f.write(text)
    os.chmod(os.path.join(cfg_dir, "opencode.json"), 0o600)
    _copy_auth(home)
    # Copy the real database with SQLite's backup API so the isolated server sees the
    # same provider credentials/cache.  The temp HOME is 0700 and removed after the run;
    # credentials are never printed or persisted outside it.
    src_db = config.opencode_db_path()
    if copy_db and os.path.isfile(src_db):
        try:
            import sqlite3
            dst_db = os.path.join(data_dir, "opencode.db")
            src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
            dst = sqlite3.connect(dst_db)
            src.backup(dst)
            dst.close()
            src.close()
            os.chmod(dst_db, 0o600)
        except Exception:
            pass
    env = {
        "HOME": home,
        "XDG_CONFIG_HOME": os.path.join(home, ".config"),
        "XDG_DATA_HOME": os.path.join(home, ".local/share"),
        "XDG_STATE_HOME": os.path.join(home, ".local/state"),
        "XDG_CACHE_HOME": os.path.join(home, ".cache"),
        "TOKENSAVER_DATA_DIR": ts_data,
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    }
    if os.environ.get("TOKENSAVER_DEBUG"):
        env["TOKENSAVER_DEBUG"] = "1"
    return {"root": root, "home": home, "ts_data": ts_data, "env": env}


def cleanup_isolated(iso: dict) -> None:
    try:
        shutil.rmtree(iso["root"])
    except Exception:
        pass


def parse_jsonl(stdout: str) -> dict:
    session_id = None
    texts = []
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}
    steps = 0
    errors = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        t = ev.get("type")
        if ev.get("sessionID"):
            session_id = ev.get("sessionID")
        if t == "text":
            part = ev.get("part") or {}
            if isinstance(part.get("text"), str):
                texts.append(part["text"])
        elif t == "step_finish":
            steps += 1
            part = ev.get("part") or {}
            tk = part.get("tokens") or {}
            tokens["input"] += int(tk.get("input") or 0)
            tokens["output"] += int(tk.get("output") or 0)
            tokens["reasoning"] += int(tk.get("reasoning") or 0)
            cache = tk.get("cache") or {}
            tokens["cache_read"] += int(cache.get("read") or 0)
            tokens["cache_write"] += int(cache.get("write") or 0)
            tokens["cost"] += float(part.get("cost") or 0)
        elif t == "error":
            errors.append(str(ev)[:300])
    return {"session_id": session_id, "text": "\n".join(texts), "tokens": tokens, "steps": steps, "errors": errors}


def run_prompt(env: dict, cwd: str, prompt: str, model: str, timeout: int = 180) -> dict:
    binary = config.find_opencode_binary()
    cmd = [binary, "--standalone", "run", "--format", "json", "--auto", "--model", model, prompt]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
        out, err, code = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, err, code = (e.stdout or ""), (e.stderr or ""), 124
    parsed = parse_jsonl(out)
    parsed.update({"returncode": code, "elapsed_s": round(time.time() - t0, 1), "stderr_tail": (err or "")[-400:]})
    return parsed


def run_prompt_continue(env: dict, cwd: str, prompt: str, model: str, session_id: str | None = None, timeout: int = 180) -> dict:
    binary = config.find_opencode_binary()
    cmd = [binary, "--standalone", "run", "--format", "json", "--auto", "--model", model]
    if session_id:
        cmd += ["--session", session_id]
    cmd.append(prompt)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
        out, err, code = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, err, code = (e.stdout or ""), (e.stderr or ""), 124
    parsed = parse_jsonl(out)
    parsed.update({"returncode": code, "elapsed_s": round(time.time() - t0, 1), "stderr_tail": (err or "")[-400:]})
    return parsed


def build_l2_fixture(path: str) -> dict:
    lines = []
    canary_line = 900
    canary = "L2-CANARY-5e2D-71Qa"
    for i in range(1, 1801):
        if i == canary_line:
            lines.append(f"record {i:05d} audit-marker value={canary}")
        else:
            lines.append(f"record {i:05d} payload=" + ("abcdefghij" * 3) + f" idx={i % 97}")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return {"lines": 1800, "bytes": os.path.getsize(path), "canary": canary, "canary_line": canary_line}


def _is_paid_model(model: str) -> bool:
    mid = model.split("/", 1)[1] if "/" in model else model
    return not (mid.endswith("-free") or "contributor" in mid)


def report_quota_check(snap: dict) -> tuple[float | None, float | None]:
    if not snap or not snap.get("ok"):
        return None, None
    return _pct(snap, "rolling"), _pct(snap, "weekly")


def _copy_repo_for_task(src: str, dst: str) -> None:
    """Copy a repository snapshot without VCS/dependency/cache directories."""
    ignore = shutil.ignore_patterns(".git", "node_modules", ".venv", "venv", "__pycache__",
                                    ".pytest_cache", ".mypy_cache", "dist", "build", ".next", "coverage",
                                    ".upstream-cache", ".ci-upstream", ".turbo", ".cache")
    shutil.copytree(src, dst, ignore=ignore, symlinks=True)


def _norm_answer(s: str) -> str:
    return re.sub(r"[\s`'\"\[\](){}:]+", "", str(s).lower())


def run_real_repo_suite(tasks: list[dict], repo_paths: dict[str, str], models: list[str],
                        profiles: list[str | None], timeout: int = 180,
                        max_rolling_increase: float = 35.0, max_rolling_abs: float = 90.0,
                        max_weekly_abs: float = 85.0) -> dict:
    start_q = _quota_snapshot()
    start_roll, start_week = report_quota_check(start_q)
    results = []
    aborted = None
    for model in models:
        is_paid = _is_paid_model(model)
        for profile in profiles:
            for task in tasks:
                q_before = _quota_snapshot()
                roll, week = report_quota_check(q_before)
                if is_paid:
                    if roll is None or week is None:
                        aborted = "quota unavailable for paid run; blocked by fail-closed circuit breaker (real repo suite)"
                        break
                    if start_roll is None or start_week is None:
                        aborted = "start quota unavailable for paid run; blocked by fail-closed circuit breaker"
                        break
                    if roll >= start_roll + max_rolling_increase or roll >= max_rolling_abs or week >= max_weekly_abs:
                        aborted = f"quota circuit breaker: rolling={roll}% (start {start_roll}%), weekly={week}%"
                        break
                repo = task.get("repo")
                src = repo_paths.get(repo)
                iso = None
                if not src or not os.path.isdir(src):
                    results.append({"task": task.get("id"), "repo": repo, "model": model, "profile": profile or "none",
                                    "error": f"repo path missing: {repo}", "score": {"pass": False}})
                    continue
                try:
                    iso = make_isolated_home(profile=profile, label="reposuite", copy_db=is_paid)
                    work = os.path.join(iso["root"], "work", repo)
                    os.makedirs(os.path.dirname(work), exist_ok=True)
                    _copy_repo_for_task(src, work)
                    r = run_prompt(iso["env"], work, task["prompt"], model, timeout=timeout)
                    text = str(r.get("text") or "")
                    ok = _norm_answer(task.get("expected", "")) in _norm_answer(text) and r.get("returncode") == 0
                    results.append({
                        "task": task.get("id"), "repo": repo, "model": model, "profile": profile or "none",
                        "expected": task.get("expected"), "answer_tail": text.strip()[-200:],
                        "score": {"pass": bool(ok)},
                        "returncode": r.get("returncode"), "steps": r.get("steps"), "tokens": r.get("tokens"),
                        "elapsed_s": r.get("elapsed_s"), "errors": r.get("errors"),
                        "quota_before": {"rolling": q_before.get("rolling"), "weekly": q_before.get("weekly")},
                    })
                except Exception as e:
                    results.append({"task": task.get("id"), "repo": repo, "model": model, "profile": profile or "none",
                                    "score": {"pass": False}, "error": f"{type(e).__name__}: {str(e)[:200]}"})
                finally:
                    if iso:
                        cleanup_isolated(iso)
            if aborted:
                break
        if aborted:
            break
    summary = {}
    for prof in profiles:
        name = prof or "none"
        rs = [r for r in results if r.get("profile") == name]
        summary[name] = {"total": len(rs), "pass": sum(1 for r in rs if r.get("score", {}).get("pass"))}
    return {"task": "real_repo_suite", "suite": "real_repo_15_exact",
            "started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "aborted": aborted,
            "budget": {"max_rolling_increase": max_rolling_increase, "max_rolling_abs": max_rolling_abs, "max_weekly_abs": max_weekly_abs},
            "summary": summary, "quota_start": start_q, "quota_end": _quota_snapshot(), "results": results}


def run_l2_multiturn(models: list[str], profiles: list[str | None], timeout: int = 180,
                      max_rolling_increase: float = 35.0, max_rolling_abs: float = 90.0,
                      max_weekly_abs: float = 85.0) -> dict:
    start_q = _quota_snapshot()
    start_roll, start_week = report_quota_check(start_q)
    results = []
    aborted = None
    for model in models:
        is_paid = _is_paid_model(model)
        for profile in profiles:
            q_before = _quota_snapshot()
            roll, week = report_quota_check(q_before)
            if is_paid:
                if roll is None or week is None:
                    aborted = "quota unavailable for paid run; blocked by fail-closed circuit breaker"
                    break
                if start_roll is None or start_week is None:
                    aborted = "start quota unavailable; paid run blocked by fail-closed circuit breaker"
                    break
                if roll >= start_roll + max_rolling_increase or roll >= max_rolling_abs or week >= max_weekly_abs:
                    aborted = f"quota circuit breaker: rolling={roll}% (start {start_roll}%), weekly={week}%"
                    break
            iso = None
            try:
                iso = make_isolated_home(profile=profile, label="l2bench")
                work = os.path.join(iso["root"], "work"); os.makedirs(work)
                fx = build_l2_fixture(os.path.join(work, "data.txt"))
                sid = None
                turns = []
                prompts = [
                    "Use the read tool to read the entire file data.txt in the current directory (one call) and then reply exactly: READ_DONE",
                    "Reply with exactly: TURN_TWO",
                    "Using the conversation context and tools, find the exact `value=` on the audit-marker line inside data.txt (it is near the middle). Reply with exactly that value and nothing else.",
                ]
                for prompt in prompts:
                    r = run_prompt_continue(iso["env"], work, prompt, model, session_id=sid, timeout=timeout)
                    sid = r.get("session_id") or sid
                    turns.append({"tokens": r.get("tokens"), "steps": r.get("steps"), "rc": r.get("returncode"), "text_tail": (r.get("text") or "")[-120:], "errors": r.get("errors")})
                    if r.get("returncode") != 0:
                        break
                score = {"pass": bool(turns) and fx["canary"] in (turns[-1].get("text_tail") or ""), "canary": fx["canary"], "canary_line": fx["canary_line"]}
                metrics = {}
                mfile = os.path.join(iso["ts_data"], "metrics", "requests.jsonl")
                if os.path.isfile(mfile):
                    with open(mfile) as mf:
                        recs = [json.loads(l) for l in mf if l.strip()]
                    metrics = {"requests": len(recs), "msg_chars": [x.get("msg_chars") for x in recs]}
                results.append({"model": model, "profile": profile or "none", "fixture": fx, "turns": turns,
                                "score": score, "plugin_metrics": metrics,
                                "quota_before": {"rolling": q_before.get("rolling"), "weekly": q_before.get("weekly")}})
            finally:
                if iso:
                    cleanup_isolated(iso)
        if aborted:
            break
    return {"task": "l2_multiturn", "started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "aborted": aborted,
            "budget": {"max_rolling_increase": max_rolling_increase, "max_rolling_abs": max_rolling_abs, "max_weekly_abs": max_weekly_abs},
            "quota_start": start_q, "quota_end": _quota_snapshot(), "results": results}


def _quota_snapshot() -> dict:
    return quota.fetch_usage().to_dict()


def _pct(snap: dict, key: str) -> float | None:
    try:
        return float(snap[key]["percent"])
    except Exception:
        return None


def build_log_fixture(path: str) -> dict:
    """Deterministic synthetic log with exact canary values at chosen lines."""
    lines = []
    canary_line = 3210
    footer_line = 6000
    canary = "CANARY-7f3A9c-QZ42"
    footer = "FOOTER-91bD-x8K"
    for i in range(1, 6001):
        if i == canary_line:
            lines.append(f"2026-12-01T10:00:00 INFO audit marker value={canary}")
        elif i == 1500:
            lines.append("2026-12-01T10:00:00 ERROR worker failed to connect: dial tcp 10.1.2.3:5432: connection refused")
        elif i == footer_line:
            lines.append(f"2026-12-01T10:05:00 INFO end marker value={footer}")
        elif i % 500 == 0:
            lines.append(f"2026-12-01T10:0{i % 9}:00 WARN retry batch {i} status=ok latency_ms={i % 97}")
        else:
            lines.append(f"2026-12-01T10:00:00 INFO request id={i:06d} path=/api/v1/items/{i % 211} status=200 duration_ms={i % 89} bytes={100 + i % 900}")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    script = os.path.join(os.path.dirname(path), "produce.sh")
    with open(script, "w") as f:
        f.write("#!/usr/bin/env bash\ncat \"$(dirname \"$0\")/bench.log\"\n")
    os.chmod(script, 0o755)
    return {"lines": 6000, "bytes": os.path.getsize(path), "canary": canary, "canary_line": canary_line, "footer": footer, "footer_line": footer_line}


LOG_PROMPT = (
    "In the current directory run exactly `bash produce.sh` with the shell tool and capture its complete output; do not pipe, "
    "grep, sed, head or filter that command, and do not read bench.log directly before running it. From the command output find "
    "(1) the exact `value=` attached to the audit marker line around the middle of the log, and (2) the exact `value=` on the final "
    "end-marker line. Reply with exactly two tokens on one line: `<audit value> <end value>` and nothing else."
)


def _score_log(text: str, fx: dict) -> dict:
    got = text.strip().split()
    want_canary = fx["canary"]
    want_footer = fx["footer"]
    ok = (want_canary in text) and (want_footer in text)
    return {"pass": ok, "contains_canary": want_canary in text, "contains_footer": want_footer in text,
            "canary_leaked_in_summary_mode": None, "answer": text.strip()[-300:]}


def run_log_benchmark(models: list[str], profiles: list[str | None], timeout: int = 300,
                      max_rolling_increase: float = 35.0, max_rolling_abs: float = 90.0,
                      max_weekly_abs: float = 85.0) -> dict:
    start_q = _quota_snapshot()
    start_roll, start_week = report_quota_check(start_q)
    results = []
    aborted = None
    for model in models:
        is_paid = _is_paid_model(model)
        for profile in profiles:
            q_before = _quota_snapshot()
            roll = _pct(q_before, "rolling")
            week = _pct(q_before, "weekly")
            if is_paid:
                if roll is None or week is None:
                    aborted = "quota unavailable for paid run; blocked by fail-closed circuit breaker (before run)"
                    break
                if start_roll is None or start_week is None:
                    aborted = "start quota unavailable for paid run; blocked by fail-closed circuit breaker"
                    break
                if roll >= start_roll + max_rolling_increase or roll >= max_rolling_abs or week >= max_weekly_abs:
                    aborted = f"quota circuit breaker: rolling={roll}% (start {start_roll}%), weekly={week}%"
                    break
            iso = None
            try:
                iso = make_isolated_home(profile=profile, label="bench")
                work = os.path.join(iso["root"], "work")
                os.makedirs(work)
                fx = build_log_fixture(os.path.join(work, "bench.log"))
                res = run_prompt(iso["env"], work, LOG_PROMPT, model, timeout=timeout)
                metrics = {}
                mfile = os.path.join(iso["ts_data"], "metrics", "requests.jsonl")
                if os.path.isfile(mfile):
                    with open(mfile) as mf:
                        lines = [json.loads(l) for l in mf if l.strip()]
                    if lines:
                        # second request should show smaller msg chars in balanced mode
                        metrics = {"requests": len(lines), "first": lines[0], "last": lines[-1]}
                score = _score_log(res.get("text", ""), fx)
                q_after = _quota_snapshot()
                results.append({
                    "model": model, "paid": is_paid, "profile": profile or "none", "fixture": {k: fx[k] for k in ("lines", "bytes", "canary_line", "footer_line")},
                    "returncode": res.get("returncode"), "elapsed_s": res.get("elapsed_s"), "steps": res.get("steps"),
                    "tokens": res.get("tokens"), "score": score, "errors": res.get("errors"), "stderr_tail": res.get("stderr_tail") if res.get("returncode") != 0 else "",
                    "quota_before": {"rolling": q_before.get("rolling"), "weekly": q_before.get("weekly"), "monthly": q_before.get("monthly")},
                    "quota_after": {"rolling": q_after.get("rolling"), "weekly": q_after.get("weekly"), "monthly": q_after.get("monthly")},
                    "plugin_metrics": metrics, "session_id": res.get("session_id"),
                })
            finally:
                if iso:
                    cleanup_isolated(iso)
        if aborted:
            break
    return {
        "task": "log_canary",
        "started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "quota_start": start_q, "quota_end": _quota_snapshot(), "aborted": aborted,
        "budget": {"max_rolling_increase": max_rolling_increase, "max_rolling_abs": max_rolling_abs, "max_weekly_abs": max_weekly_abs},
        "results": results,
    }


def main_from_args(a) -> int:
    models = (a.model or "opencode/deepseek-v4.1-flash-free#low").split(",")
    profiles_raw = getattr(a, "profile", None) or "observe,balanced"
    profiles = [None if p in ("none", "off") else p for p in profiles_raw.split(",")]
    if getattr(a, "task", None) in (None, "log_canary"):
        result = run_log_benchmark(models, profiles, max_rolling_increase=getattr(a, "max_rolling_increase", 35.0) or 35.0)
    elif getattr(a, "task", None) == "l2_multiturn":
        result = run_l2_multiturn(models, profiles, max_rolling_increase=getattr(a, "max_rolling_increase", 35.0) or 35.0)
    elif getattr(a, "task", None) == "real_repo_suite":
        manifest = getattr(a, "manifest", None) or os.path.join(REPO_ROOT, "benchmarks", "real_repos.json")
        with open(manifest) as f:
            tasks = json.load(f).get("tasks", [])
        repo_paths = {}
        for item in (getattr(a, "repo", None) or []):
            if "=" not in item:
                raise SystemExit("--repo expects name=path")
            name, path = item.split("=", 1)
            repo_paths[name] = os.path.abspath(path)
        result = run_real_repo_suite(tasks, repo_paths, models, profiles,
                                     max_rolling_increase=getattr(a, "max_rolling_increase", 35.0) or 35.0)
    else:
        raise SystemExit(f"unknown task: {a.task}")
    try:
        pricing.summarize_result(result)
    except Exception:
        pass
    if getattr(a, "json", False):
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif result["task"] == "real_repo_suite":
        print(f"task={result['task']} aborted={result['aborted']} summary={result.get('summary')}")
        for r in result["results"]:
            if not r.get("score", {}).get("pass"):
                print(f"  FAIL {r.get('profile')} {r.get('task')} expected={r.get('expected')} got={(r.get('answer_tail') or '')[-80:]!r} err={r.get('error')}")
    elif result["task"] == "l2_multiturn":
        print(f"task={result['task']} aborted={result['aborted']}")
        for r in result["results"]:
            turns = r.get("turns", [])
            def tot(k):
                return sum(int((t.get("tokens") or {}).get(k) or 0) for t in turns)
            total_in = tot("input") + tot("cache_read")
            print(f"  model={r['model']} profile={r['profile']:10} pass={r['score']['pass']} turns={len(turns)} "
                  f"in={tot('input'):,} cache_read={tot('cache_read'):,} out={tot('output'):,} "
                  f"reason={tot('reasoning'):,} steps={sum(int(t.get('steps') or 0) for t in turns)} "
                  f"total_in={total_in:,} rc={[t.get('rc') for t in turns]}")
    else:
        print(f"task={result['task']} aborted={result['aborted']}")
        for r in result["results"]:
            tr = r["tokens"]
            total_in = tr["input"] + tr["cache_read"]
            ce = r.get("cost_estimate") or {}
            print(f"  model={r['model']} profile={r['profile']:10} pass={r['score']['pass']} steps={r['steps']} "
                  f"in={tr['input']:,} cache_read={tr['cache_read']:,} out={tr['output']:,} reason={tr['reasoning']:,} "
                  f"total_in={total_in:,} cost_usd={ce.get('usd')} elapsed={r['elapsed_s']}s rc={r['returncode']}")
    if getattr(a, "save", None):
        os.makedirs(os.path.dirname(a.save), mode=0o700, exist_ok=True)
        with open(a.save, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        os.chmod(a.save, 0o600)
    return 0
