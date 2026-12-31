"""Command line interface for tokensaver."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys

from . import audit as audit_mod
from . import diagnostics as diag_mod
from . import updates as updates_mod
from . import panel as panel_mod
from . import doctor as doctor_mod
from . import admission as admission_mod
from . import capabilities as cap_mod
from . import adapters as adapters_mod
from . import usage as usage_mod
from . import planner as planner_mod
from . import consent as consent_mod
from . import apply_plan as apply_mod
from . import verify as verify_mod
from . import report as report_mod
from . import skills_audit as skills_audit_mod
from . import backup, config, freepool, guard as guard_mod, installer, managed, profiles, quota

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _print(obj, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(obj, indent=2, ensure_ascii=False))


def _load_local_profile(path: str | None = None) -> dict | None:
    p = path or config.local_profile_file()
    if os.path.isfile(p):
        return json.load(open(p))
    return None


def cmd_status(a):
    st = installer.status()
    if a.json:
        _print(st, True)
        return 0
    for k, v in st.items():
        print(f"{k:24} {v}")
    return 0


def cmd_quota(a):
    snap = quota.fetch_usage().to_dict()
    if a.json:
        _print(snap, True)
    else:
        if not snap["ok"]:
            print("quota unavailable:", snap.get("error"))
        else:
            for k in ("rolling", "weekly", "monthly"):
                if snap.get(k):
                    print(f"{k:8} {snap[k].get('percent')}% resets {snap[k].get('resetsAt')} status={snap[k].get('status')}")
    return 0 if snap.get("ok") else 2


def cmd_backup(a):
    b = backup.create_backup(extra_paths=a.include)
    print(b)
    return 0


def cmd_rollback(a):
    args = [sys.executable, os.path.join(REPO_ROOT, "scripts", "rollback.py")]
    if a.backup_dir:
        args += ["--backup-dir", a.backup_dir]
    if a.target_prefix:
        args += ["--target-prefix", a.target_prefix]
    if a.yes and not a.dry_run:
        args += ["--yes"]
    else:
        args += ["--dry-run"]
    return subprocess.call(args)


def cmd_validate(a):
    name = a.profile
    if os.path.isfile(name):
        p = profiles.load_profile(name)
    else:
        runtime_p = os.path.join(config.runtime_dir(), "profiles", f"{name}.json")
        if os.path.isfile(runtime_p):
            p = json.load(open(runtime_p))
            profiles.validate_profile(p)
        elif name == "local":
            local = _load_local_profile()
            if not local:
                raise SystemExit("local profile not found")
            p, _ = installer.effective_profile(local.get("base_profile") or local.get("profile") or "balanced", local)
        else:
            p = profiles.load_profile(name)
    print(f"valid profile: {p['name']}")
    return 0


def cmd_install(a):
    local = None
    if getattr(a, "from_saved_profile", False):
        local = _load_local_profile()
        if local is None:
            raise SystemExit("saved local profile not found")
    elif a.local_profile:
        local = json.load(open(a.local_profile))
    elif a.use_local:
        local = _load_local_profile()
        if local is None:
            raise SystemExit("local profile not found")
    res = installer.apply_profile(a.profile, local_profile=local, yes=a.yes, repo_root=REPO_ROOT)
    if not a.yes:
        print("DRY RUN — no files were changed. Add --yes to apply.")
    if a.json:
        _print(res, True)
    else:
        print(json.dumps({k: v for k, v in res.items() if k != "new_text"}, indent=2, ensure_ascii=False))
        if res.get("status") == "dry-run" and res.get("new_text"):
            import difflib
            old = open(res["config_file"]).read() if os.path.isfile(res["config_file"]) else ""
            diff = difflib.unified_diff(old.splitlines(), res["new_text"].splitlines(), fromfile="current", tofile="proposed", lineterm="")
            print("\n".join(list(diff)[:200]))
    return 0


def cmd_apply_local(a):
    local = _load_local_profile(a.local_profile)
    if not local:
        raise SystemExit("local profile not found: " + (a.local_profile or config.local_profile_file()))
    base = local.get("base_profile") or local.get("profile") or "conservative"
    res = installer.apply_profile(base, local_profile=local, yes=a.yes, repo_root=REPO_ROOT)
    if not a.yes:
        print("DRY RUN — add --yes to apply")
    print(json.dumps({k: v for k, v in res.items() if k != "new_text"}, indent=2, ensure_ascii=False))
    return 0


def cmd_uninstall(a):
    res = installer.uninstall(yes=a.yes, purge_data=a.purge_data)
    if not a.yes:
        print("DRY RUN — add --yes to apply")
    print(json.dumps({k: v for k, v in res.items() if k != "new_text"}, indent=2, ensure_ascii=False))
    return 0


def cmd_repair(a):
    res = installer.repair(yes=a.yes)
    if not a.yes:
        print("DRY RUN — add --yes to apply")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_freepool(a):
    st = managed.load_state(config.state_file())
    local = _load_local_profile()
    fp_settings = {"enabled": True, "auto_update": True, "allow_training": "off", "allow_limited_regions": False}
    if local and isinstance(local.get("free_pool"), dict):
        fp_settings.update(local["free_pool"])
    elif st.get("profile"):
        try:
            p = profiles.load_profile(st["profile"], builtin_dir=config.profile_dir())
            fp_settings.update(p["free_pool"])
        except Exception:
            pass
    reg = freepool.build_registry(fp_settings, offline=a.offline)
    if getattr(a, "probe", False):
        ids = [x.strip() for x in (getattr(a, "ids", None) or "").split(",") if x.strip()]
        probe_res = freepool.probe_models(fp_settings, ids=ids or None, timeout=getattr(a, "timeout", 90) or 90)
        reg = probe_res["registry"]
        if not a.json:
            print(f"probed: {len(probe_res['probed'])} model(s): {probe_res['probed']}")
    if getattr(a, "apply", False):
        lp = config.local_profile_file()
        if not os.path.isfile(lp):
            raise SystemExit("local profile not found for --apply")
        diff = freepool.apply_helper_model(lp, reg, data_scope="public")
        local = json.load(open(lp))
        res = installer.apply_profile(local.get("base_profile") or local.get("profile") or "balanced",
                                      local_profile=local, yes=True, repo_root=REPO_ROOT)
        diff["installed"] = res.get("status")
        if a.json:
            _print(diff, True)
        else:
            print(f"helper model: {diff['previous']} -> {diff['model']} (installed={diff.get('installed')})")
    if a.json:
        _print(reg, True)
    else:
        print(f"registry: {len(reg['models'])} models, generated {reg['generated_at']}, policy={reg['policy']}")
        for m in reg["models"]:
            print(f"  {m['status']:10} {m['lane']:15} {m['id']:32} training={m.get('training')} zdr={m.get('zdr')} limited_regions={m.get('limited_regions')} scope={m.get('data_scope')}")
    return 0


def cmd_models(a):
    cat = quota.fetch_go_catalog()
    if not cat:
        raise SystemExit("could not fetch Go model catalog")
    rows = []
    for m in cat:
        if m.get("type") != "chat":
            continue
        cost = ((m.get("cost") or {}).get("text")) or {}
        pin = ((cost.get("input") or {}).get("price")) or 0
        pcache = ((cost.get("input") or {}).get("cache") or {}).get("read")
        pout = (cost.get("output") or {}).get("price") or 0
        go = m.get("go") or {}
        mu = go.get("monthly_usage")
        cap = (mu or {}).get("go") if isinstance(mu, dict) else mu
        def pct(price):
            if price is None:
                return None
            if not cap:
                return None if price else 0.0
            # monthly allowance consumed by $price of API usage, in percent
            return round(price / cap * 100, 3)
        multipliers = (m.get("cost") or {}).get("multipliers") or []
        factors = [float(x.get("factor")) for x in multipliers if isinstance(x, dict) and isinstance(x.get("factor"), (int, float))]
        max_factor = max(factors) if factors else 1.0
        rows.append({
            "id": m["id"], "context": (m.get("limit") or {}).get("context"),
            "price_in": pin, "price_cache_read": pcache, "price_out": pout,
            "go_monthly_usd": cap,
            "pct_monthly_per_1m_in": pct(pin),
            "pct_monthly_per_1m_cache_read": pct(pcache),
            "pct_monthly_per_1m_out": pct(pout),
            "multiplier_max": max_factor,
            "pct_monthly_per_1m_in_worst": (round(pct(pin) * max_factor, 3) if pct(pin) is not None else None),
            "training": go.get("training"), "zdr": go.get("zdr"),
            "limited_regions": go.get("limited_regions"),
            "effort": ((m.get("capabilities") or {}).get("reasoning") or {}).get("effort"),
            "tools": bool(((m.get("capabilities") or {}).get("tools") or {}).get("supported")),
        })
    rows.sort(key=lambda r: (r["pct_monthly_per_1m_in_worst"] if r["pct_monthly_per_1m_in_worst"] is not None else 999, r["id"]))
    if a.json:
        _print(rows, True)
    else:
        print(f"{'id':28} {'in$':>6} {'cache$':>7} {'out$':>6} {'cap$':>5} {'%Mo/1M in':>9} {'%Mo/1M cache':>12} {'%Mo/1M out':>10} {'mult':>4} {'%worst-in':>9} {'train':>5} {'limReg':>6}")
        for r in rows:
            print(f"{r['id']:28} {str(r['price_in']):>6} {str(r['price_cache_read']):>7} {str(r['price_out']):>6} {str(r['go_monthly_usd']):>5} "
                  f"{str(r['pct_monthly_per_1m_in']):>9} {str(r['pct_monthly_per_1m_cache_read']):>12} {str(r['pct_monthly_per_1m_out']):>10} "
                  f"{r['multiplier_max']:>4.1f} {str(r['pct_monthly_per_1m_in_worst']):>9} {str(r['training']):>5} {str(r['limited_regions']):>6}")
    if a.save:
        os.makedirs(os.path.dirname(a.save), mode=0o700, exist_ok=True)
        with open(a.save, "w") as f:
            json.dump({"fetched_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"), "models": rows}, f, indent=2)
        os.chmod(a.save, 0o600)
    return 0


def cmd_panel(a):
    return panel_mod.serve(host=a.host, port=a.port)


def cmd_updates(a):
    res = updates_mod.check()
    if a.json:
        _print(res, True)
    else:
        for k, v in res.items():
            print(f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v}")
    return 0


def cmd_diagnostics(a):
    d = diag_mod.run(days=a.days)
    md = diag_mod.to_markdown(d)
    if a.json:
        _print(d, True)
    else:
        print(md)
    if a.save:
        os.makedirs(os.path.dirname(a.save), mode=0o700, exist_ok=True)
        with open(a.save, "w") as f:
            f.write(md)
        os.chmod(a.save, 0o600)
    return 0


def cmd_audit(a):
    data = audit_mod.audit()
    if a.json:
        _print(data, True)
    else:
        print(audit_mod.audit_markdown(data))
    if a.save:
        os.makedirs(os.path.dirname(a.save), mode=0o700, exist_ok=True)
        with open(a.save, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.chmod(a.save, 0o600)
    return 0


def cmd_capabilities(a):
    act = a.action
    if act == "search":
        res = cap_mod.search_skills(a.query, limit=a.limit)
    elif act == "show":
        res = cap_mod.show_skill(a.name)
    elif act == "mcp-list":
        res = cap_mod.mcp_list(shlex.split(a.command), timeout=a.timeout)
    elif act == "mcp-inspect":
        res = cap_mod.mcp_inspect(shlex.split(a.command), a.tool, timeout=a.timeout)
    elif act == "mcp-call":
        res = cap_mod.mcp_call(shlex.split(a.command), a.tool, json.loads(a.args or "{}"), timeout=a.timeout)
    elif act == "mcp-catalog":
        res = cap_mod.approved_mcp_catalog()
    else:
        raise SystemExit("unknown capabilities action")
    if a.json:
        _print(res, True)
    else:
        if isinstance(res, list):
            for x in res:
                if isinstance(x, dict) and "name" in x and "description" in x:
                    print(f"{x['name']}: {x['description']} [{x.get('source','')}] {x.get('path','')}".rstrip())
                else:
                    print(json.dumps(x, ensure_ascii=False))
        elif isinstance(res, dict) and "content" in res:
            print(res["content"])
        else:
            print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_adapters(a):
    if getattr(a, "action", "list") == "detect":
        det = adapters_mod.detect_agents()
        res = {"detected": det, "adapters": adapters_mod.list_adapters()}
    else:
        res = adapters_mod.list_adapters()
    if getattr(a, "json", False):
        _print(res, True)
    else:
        if isinstance(res, dict) and "detected" in res:
            print("detected:", ", ".join(res["detected"]) or "(none; use --root or generic)")
            res = res["adapters"]
        for x in res:
            print(f"{x['id']:12} {x['support']:10} writable={x['writable']!s:5} {x['name']}")
    return 0


def _scan_plan(a):
    return planner_mod.scan_and_plan(agent=getattr(a, "agent", "auto"), home=getattr(a, "home", None),
                                     root=getattr(a, "root", None), tier=getattr(a, "tier", 2),
                                     days=getattr(a, "days", 14),
                                     include_quarantine=bool(getattr(a, "include_quarantine", False)))


def cmd_adopt(a):
    scan, usage, plan = _scan_plan(a)
    path = planner_mod.save_plan(plan)
    if getattr(a, "format", "md") == "json" or getattr(a, "json", False):
        out = {"plan_id": plan["plan_id"], "plan_path": path, "plan": plan, "scan": scan, "usage": usage,
               "notice": "READ-ONLY: no agent config was modified. Approve items explicitly, then apply-plan."}
        _print(out, True)
    else:
        print(report_mod.render_markdown(scan, usage, plan))
        print(f"\nPlan saved: {path}")
        print("READ-ONLY: no agent config was modified. Approve with `approve-plan <plan> --items ...`, then `apply-plan <plan> --yes`.")
    return 0


def cmd_scan(a):
    sc = adapters_mod.scan(agent=getattr(a, "agent", "auto"), home=getattr(a, "home", None), root=getattr(a, "root", None))
    us = usage_mod.collect(sc["agent"], sc, days=getattr(a, "days", 14))
    usage_mod.enrich(sc, us)
    out = {"scan": sc, "usage": us}
    if getattr(a, "json", False):
        _print(out, True)
    else:
        print(json.dumps({"agent": sc["agent"], "name": sc["name"], "support": sc["support"],
                          "skills": len(sc["skills"]), "mcp": len(sc["mcp"]),
                          "instructions": len(sc["instructions"]), "plugins": len(sc["plugins"]),
                          "usage_available": us.get("available"), "usage_source": us.get("source")}, indent=2))
    if getattr(a, "save", None):
        os.makedirs(os.path.dirname(os.path.abspath(a.save)), mode=0o700, exist_ok=True)
        with open(a.save, "w") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        os.chmod(a.save, 0o600)
    return 0


def cmd_propose(a):
    scan, usage, plan = _scan_plan(a)
    path = planner_mod.save_plan(plan)
    if getattr(a, "format", "md") == "json" or getattr(a, "json", False):
        _print({"plan_id": plan["plan_id"], "plan_path": path, "plan": plan}, True)
    else:
        print(consent_mod.format_plan(plan))
        print(f"\nPlan saved: {path}")
    return 0


def cmd_approve_plan(a):
    if getattr(a, "all", False) and not getattr(a, "yes", False):
        print("Refusing bulk approval without explicit --yes after reviewing the plan; use --items <ids> or --all --yes.")
        return 2
    res = consent_mod.approve_plan(a.plan, items=(a.items or "").split(",") if a.items else None,
                                   approve_all=bool(a.all), by=getattr(a, "by", None) or "user")
    if a.json:
        _print(res, True)
    else:
        print(f"approved {len(res['approved'])} item(s) in plan {res['plan_id']}: {', '.join(res['approved']) or '(none)'}")
    return 0


def cmd_apply_plan(a):
    res = apply_mod.apply_plan(a.plan, yes=bool(a.yes))
    if a.json:
        _print(res, True)
    else:
        print(("DRY RUN — add --yes to apply" if not a.yes else "APPLIED"))
        for c in res.get("changes", []):
            print("  change:", c)
        for e in res.get("errors", []):
            print("  error:", e)
        if res.get("skipped_unapproved"):
            print("  skipped (not approved):", ", ".join(res["skipped_unapproved"]))
    return 0 if not res.get("errors") else 2


def cmd_rollback_plan(a):
    res = apply_mod.rollback_plan(a.plan, yes=bool(a.yes), force=bool(getattr(a, "force", False)))
    if a.json:
        _print(res, True)
    else:
        print("DRY RUN — add --yes to restore" if not a.yes else "ROLLED BACK")
        print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if not res.get("errors") else 2


def cmd_verify_plan(a):
    res = verify_mod.verify_plan(a.plan)
    if a.json:
        _print(res, True)
    else:
        print("verify:", "OK" if res["ok"] else "FAILED")
        for c in res["checks"]:
            print(("OK  " if c["ok"] else "FAIL"), c["name"], c.get("detail"))
    return 0 if res["ok"] else 2


def cmd_skills(a):
    if getattr(a, "action", "audit") == "audit":
        data = skills_audit_mod.audit(agent=getattr(a, "agent", "auto"), home=getattr(a, "home", None),
                                      root=getattr(a, "root", None), days=getattr(a, "days", 14))
        if getattr(a, "json", False):
            _print(data, True)
        else:
            print(skills_audit_mod.audit_markdown(data))
    else:
        print("use `tokensaver skills audit`; for applying changes use adopt/propose + approval")
    return 0


def cmd_admit(a):
    man = admission_mod.evaluate(
        a.kind, a.source, name=a.name, scope=a.scope,
        use_model=not getattr(a, "no_review", False),
        review_model=getattr(a, "review_model", None) or None,
        timeout=getattr(a, "timeout", 90) or 90,
        project=getattr(a, "project", None) or None,
    )
    out = {k: man.get(k) for k in ("id", "kind", "name", "scope", "decision", "reasons", "blockers",
                                   "warnings", "footprint", "optimization", "source_sha256")}
    out["model_review"] = man.get("model_review")
    if a.yes:
        if man.get("kind") == "skill" and man.get("decision") == "approved-candidate":
            try:
                out["installed"] = admission_mod.approve_skill(man, install=True)
            except Exception as e:
                out["install_error"] = str(e)
                return 1
        elif man.get("kind") != "skill" and man.get("decision") == "approved-candidate":
            out["applied"] = admission_mod.approve_capability(man["id"], force=False)
        else:
            out["install_error"] = "candidate not approved-candidate; not installed"
            return 1
    if a.json:
        _print(out, True)
    else:
        print(f"{out['id']}: decision={out['decision']} kind={out['kind']} scope={out['scope']}")
        for r in out.get("reasons") or []:
            print("  reason:", r)
        for b in out.get("blockers") or []:
            print("  blocker:", b)
        for w in out.get("warnings") or []:
            print("  warning:", w)
        for o in out.get("optimization") or []:
            print("  optimize:", o)
        print("  footprint:", json.dumps(out.get("footprint"), ensure_ascii=False))
        if out.get("installed"):
            print("  installed:", out["installed"].get("installed_path"))
    return 0 if man.get("decision") != "rejected" else 1


def cmd_admission(a):
    act = getattr(a, "action", "status")
    if act == "status":
        res = admission_mod.status()
    elif act == "sync-policies":
        res = admission_mod.sync_policies(yes=a.yes)
    elif act == "approve":
        res = admission_mod.approve_capability(a.id, force=getattr(a, "force", False))
    else:
        res = admission_mod.status()
    if getattr(a, "json", False):
        _print(res, True)
    else:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_guard(a):
    if getattr(a, "list_tombstones", False):
        print(json.dumps(guard_mod.load_tombstones(), indent=2, ensure_ascii=False))
        return 0
    if getattr(a, "list_archive", False):
        print(json.dumps(guard_mod.list_archive(), indent=2, ensure_ascii=False))
        return 0
    if getattr(a, "restore", None):
        res = guard_mod.restore_archive(a.restore, dest=getattr(a, "restore_dest", None),
                                        yes=bool(getattr(a, "yes", False)))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 2
    if getattr(a, "install_timer", False):
        res = guard_mod.sync_timer(yes=bool(getattr(a, "yes", False)),
                                   interval_minutes=getattr(a, "interval_minutes", 2) or 2)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if (res.get("systemd_ok") or not getattr(a, "yes", False)) else 1
    res = guard_mod.guard(enforce=bool(getattr(a, "enforce", False)))
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_doctor(a):
    res = doctor_mod.run()
    if a.json:
        _print(res, True)
    else:
        for c in res["checks"]:
            mark = "OK  " if c["ok"] else ("FAIL" if c.get("critical") else "WARN")
            print(f"{mark} {c['name']}: {c['detail']}")
        print("doctor:", "OK" if res["ok"] else "ISSUES")
    return 0 if res["ok"] else 1


def cmd_bypass(a):
    if a.action == "off":
        local = _load_local_profile()
        if not local:
            raise SystemExit("local profile not found")
        base = local.get("base_profile") or local.get("profile") or "balanced"
        res = installer.apply_profile(base, local_profile=local, yes=a.yes, repo_root=REPO_ROOT)
        label = "optimizer restored"
    else:
        res = installer.apply_profile("observe", yes=a.yes, repo_root=REPO_ROOT)
        label = "bypass (observe) enabled"
    if not a.yes:
        print("DRY RUN — add --yes to apply")
    print(label, "->", res.get("status"), "profile=", res.get("profile"))
    return 0


def cmd_upgrade(a):
    from . import upgrade
    res = upgrade.run(yes=a.yes, version=a.version, timeout=a.timeout)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def cmd_tune(a):
    from . import tune
    res = tune.propose()
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_bench(a):
    from . import bench
    return bench.main_from_args(a)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tokensaver", description="Safe, reversible OpenCode context and allowance optimizer")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_status)
    p = sub.add_parser("quota"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_quota)
    p = sub.add_parser("backup"); p.add_argument("--include", action="append", default=[]); p.set_defaults(func=cmd_backup)
    p = sub.add_parser("rollback"); p.add_argument("--backup-dir"); p.add_argument("--target-prefix"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--yes", action="store_true"); p.set_defaults(func=cmd_rollback)
    p = sub.add_parser("validate"); p.add_argument("profile"); p.set_defaults(func=cmd_validate)
    p = sub.add_parser("install"); p.add_argument("--profile", default="observe"); p.add_argument("--local-profile"); p.add_argument("--use-local", action="store_true"); p.add_argument("--from-saved-profile", action="store_true"); p.add_argument("--yes", action="store_true"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_install, use_local=False, local_profile=None, from_saved_profile=False)
    p = sub.add_parser("apply-local"); p.add_argument("--local-profile"); p.add_argument("--yes", action="store_true"); p.set_defaults(func=cmd_apply_local)
    p = sub.add_parser("uninstall"); p.add_argument("--yes", action="store_true"); p.add_argument("--purge-data", action="store_true"); p.set_defaults(func=cmd_uninstall)
    p = sub.add_parser("repair"); p.add_argument("--yes", action="store_true"); p.set_defaults(func=cmd_repair)
    p = sub.add_parser("freepool"); p.add_argument("--json", action="store_true"); p.add_argument("--offline", action="store_true"); p.add_argument("--probe", action="store_true"); p.add_argument("--ids", default=""); p.add_argument("--timeout", type=int, default=90); p.add_argument("--apply", action="store_true"); p.set_defaults(func=cmd_freepool)
    p = sub.add_parser("models"); p.add_argument("--json", action="store_true"); p.add_argument("--save"); p.set_defaults(func=cmd_models)
    p = sub.add_parser("panel"); p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=47800); p.set_defaults(func=cmd_panel)
    p = sub.add_parser("updates"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_updates)
    p = sub.add_parser("diagnostics"); p.add_argument("--days", type=int, default=14); p.add_argument("--json", action="store_true"); p.add_argument("--save"); p.set_defaults(func=cmd_diagnostics)
    p = sub.add_parser("audit"); p.add_argument("--json", action="store_true"); p.add_argument("--save"); p.set_defaults(func=cmd_audit)
    p = sub.add_parser("guard"); p.add_argument("--enforce", action="store_true"); p.add_argument("--list-tombstones", action="store_true"); p.add_argument("--install-timer", action="store_true"); p.add_argument("--yes", action="store_true"); p.add_argument("--interval-minutes", type=int, default=2); p.add_argument("--restore"); p.add_argument("--restore-dest"); p.add_argument("--list-archive", action="store_true"); p.set_defaults(func=cmd_guard)
    p = sub.add_parser("capabilities"); p.add_argument("action", choices=["search", "show", "mcp-list", "mcp-inspect", "mcp-call", "mcp-catalog"]); p.add_argument("query", nargs="?"); p.add_argument("--name"); p.add_argument("--limit", type=int, default=5); p.add_argument("--command"); p.add_argument("--tool"); p.add_argument("--args", default="{}"); p.add_argument("--timeout", type=int, default=30); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_capabilities)
    p = sub.add_parser("adapters"); p.add_argument("action", nargs="?", default="list", choices=["list", "detect"]); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_adapters)
    p = sub.add_parser("adopt"); p.add_argument("--agent", default="auto"); p.add_argument("--home"); p.add_argument("--root"); p.add_argument("--tier", type=int, default=2); p.add_argument("--days", type=int, default=14); p.add_argument("--include-quarantine", action="store_true"); p.add_argument("--format", choices=["md", "json"], default="md"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_adopt)
    p = sub.add_parser("scan"); p.add_argument("--agent", default="auto"); p.add_argument("--home"); p.add_argument("--root"); p.add_argument("--days", type=int, default=14); p.add_argument("--json", action="store_true"); p.add_argument("--save"); p.set_defaults(func=cmd_scan)
    p = sub.add_parser("propose"); p.add_argument("--agent", default="auto"); p.add_argument("--home"); p.add_argument("--root"); p.add_argument("--tier", type=int, default=2); p.add_argument("--days", type=int, default=14); p.add_argument("--include-quarantine", action="store_true"); p.add_argument("--format", choices=["md", "json"], default="md"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_propose)
    p = sub.add_parser("approve-plan"); p.add_argument("plan"); p.add_argument("--items", default=""); p.add_argument("--all", action="store_true"); p.add_argument("--yes", action="store_true"); p.add_argument("--by", default="user"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_approve_plan)
    p = sub.add_parser("apply-plan"); p.add_argument("plan"); p.add_argument("--yes", action="store_true"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_apply_plan)
    p = sub.add_parser("rollback-plan"); p.add_argument("plan"); p.add_argument("--yes", action="store_true"); p.add_argument("--force", action="store_true"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_rollback_plan)
    p = sub.add_parser("verify-plan"); p.add_argument("plan"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_verify_plan)
    p = sub.add_parser("skills"); p.add_argument("action", nargs="?", default="audit", choices=["audit", "propose"]); p.add_argument("--agent", default="auto"); p.add_argument("--home"); p.add_argument("--root"); p.add_argument("--days", type=int, default=14); p.add_argument("--tier", type=int, default=2); p.add_argument("--format", default="md"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_skills)
    p = sub.add_parser("admit"); p.add_argument("kind", choices=["skill", "instruction", "agent", "mcp", "plugin"]); p.add_argument("source"); p.add_argument("--name"); p.add_argument("--scope", default="global"); p.add_argument("--project"); p.add_argument("--no-review", action="store_true"); p.add_argument("--review-model"); p.add_argument("--timeout", type=int, default=90); p.add_argument("--yes", action="store_true"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_admit)
    p = sub.add_parser("admission"); p.add_argument("action", nargs="?", default="status", choices=["status", "sync-policies", "approve"]); p.add_argument("id", nargs="?"); p.add_argument("--yes", action="store_true"); p.add_argument("--force", action="store_true"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_admission)
    p = sub.add_parser("doctor"); p.add_argument("--json", action="store_true"); p.set_defaults(func=cmd_doctor)
    p = sub.add_parser("bypass"); p.add_argument("action", choices=["on", "off"]); p.add_argument("--yes", action="store_true"); p.set_defaults(func=cmd_bypass)
    p = sub.add_parser("upgrade-opencode"); p.add_argument("--version"); p.add_argument("--timeout", type=int, default=600); p.add_argument("--yes", action="store_true"); p.set_defaults(func=cmd_upgrade)
    p = sub.add_parser("tune"); p.add_argument("--propose", action="store_true"); p.set_defaults(func=cmd_tune)
    p = sub.add_parser("bench"); p.add_argument("--task", default="log_canary"); p.add_argument("--model"); p.add_argument("--profile"); p.add_argument("--max-rolling-increase", type=float, default=35.0); p.add_argument("--json", action="store_true"); p.add_argument("--save"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--manifest"); p.add_argument("--repo", action="append"); p.set_defaults(func=cmd_bench)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
