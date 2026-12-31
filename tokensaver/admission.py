"""Capability Admission Gate: quarantine, measure, review and approve skills/instructions/MCP/plugins.

Skills and instructions are fully measured and skills can be installed into the global OpenCode
skills dir after approval. MCP/plugin/agent entries are quarantined, statically checked and
registered so policies/guard can keep unapproved items out until explicitly approved.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import shlex
import sqlite3
from typing import Any

from . import audit, backup, bench, capabilities, config, jsonc

SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._\-]{16,})"
)
SUSPICIOUS_RE = [
    (re.compile(r"(?i)ignore (all )?previous instructions"), "prompt-injection phrase"),
    (re.compile(r"(?i)exfiltrat|send .* (to|via) (curl|http|webhook)"), "possible data exfiltration instruction"),
    (re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f]"), "hidden unicode control characters"),
    (re.compile(r"(?:[A-Za-z0-9+/]{400,}={0,2})"), "very large encoded payload"),
]


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _slug(s: str) -> str:
    x = re.sub(r"[^a-z0-9._-]+", "-", s.lower()).strip("-")
    return x[:60] or "capability"


def _sha_tree(path: str) -> str:
    h = hashlib.sha256()
    if os.path.isfile(path):
        with open(path, "rb") as f:
            h.update(f.read())
        return h.hexdigest()
    for dp, dn, fn in os.walk(path):
        dn[:] = sorted(d for d in dn if d not in (".git", "node_modules", "__pycache__"))
        for n in sorted(fn):
            p = os.path.join(dp, n)
            if os.path.islink(p):
                h.update(os.path.relpath(p, path).encode() + b"->" + os.readlink(p).encode())
            elif os.path.isfile(p):
                h.update(os.path.relpath(p, path).encode() + b"\0")
                with open(p, "rb") as f:
                    h.update(f.read())
    return h.hexdigest()


def base_dir() -> str:
    d = os.path.join(config.data_dir(), "admission")
    os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def registry_path() -> str:
    return os.path.join(base_dir(), "registry.json")


def load_registry() -> dict:
    p = registry_path()
    if not os.path.isfile(p):
        return {"version": 1, "capabilities": {}}
    try:
        with open(p) as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("capabilities"), dict):
            return d
    except Exception:
        pass
    return {"version": 1, "capabilities": {}}


def save_registry(reg: dict) -> None:
    p = registry_path()
    if os.path.isfile(p):
        try:
            shutil.copyfile(p, p + ".bak")
            os.chmod(p + ".bak", 0o600)
        except OSError:
            pass
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(reg, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def _files_in(path: str) -> list[str]:
    if os.path.isfile(path):
        return [path]
    out = []
    for dp, dn, fn in os.walk(path):
        dn[:] = [d for d in dn if d not in (".git", "node_modules", "__pycache__")]
        for n in fn:
            out.append(os.path.join(dp, n))
    return out


def _scan_text(text: str) -> dict:
    blockers: list[str] = []
    warnings: list[str] = []
    if SECRET_RE.search(text):
        blockers.append("contains credential-like secret pattern")
    for rx, why in SUSPICIOUS_RE:
        if rx.search(text):
            blockers.append(why)
    if re.search(r"(?i)curl\s+[^\n|]+\|\s*(sh|bash)", text):
        blockers.append("pipe-to-shell command pattern")
    return {"blockers": blockers, "warnings": warnings}


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    fm_raw = text[3:end]
    body = text[end + 4:]
    fm: dict[str, Any] = {}
    for line in fm_raw.splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip("'\"")
    return fm, body


def _footprint(text: str, desc: str, extra_chars: int = 0) -> dict:
    desc_chars = len(desc or "")
    body_chars = len(text or "") + extra_chars
    return {
        "description_chars": desc_chars,
        "description_tokens_est_per_step": round(desc_chars / 4),
        "body_chars": body_chars,
        "body_tokens_est_once": round(body_chars / 4),
        "note": "description is advertised per step; body/reference tokens persist in session history after load",
    }


def _find_skill_md(path: str) -> str:
    if os.path.isfile(path):
        return path
    cand = os.path.join(path, "SKILL.md")
    if os.path.isfile(cand):
        return cand
    for dp, dn, fn in os.walk(path):
        if "SKILL.md" in fn:
            return os.path.join(dp, "SKILL.md")
    raise ValueError("SKILL.md not found")


def _model_review(manifest: dict, model: str, timeout: int = 90) -> dict:
    """Run a bounded strong-model review in an isolated HOME; fail-closed on errors."""
    excerpt = ""
    for f in manifest.get("files", []):
        try:
            with open(f["quarantine_path"], errors="ignore") as fh:
                excerpt += fh.read(2500) + "\n"
        except OSError:
            pass
    prompt = (
        "You are a strict capability admission reviewer. Decide whether this OpenCode "
        "capability should be approved globally. Consider token footprint, overlap/replacement "
        "with simpler built-in/CLI alternatives, security/privacy/licensing, and whether trimming "
        "would lose required quality or triggers. Reply with one line: DECISION=APPROVE|REJECT "
        "then REASON=<max 30 words>.\n\nMANIFEST:\n" + json.dumps(manifest, ensure_ascii=False)[:2500] +
        "\n\nEXCERPT:\n" + excerpt[:3000]
    )
    iso = None
    try:
        iso = bench.make_isolated_home(profile=None, label="admission-review", copy_db=True)
        work = os.path.join(iso["root"], "work")
        os.makedirs(work, exist_ok=True)
        r = bench.run_prompt(iso["env"], work, prompt, model, timeout=timeout)
        text = str(r.get("text") or "")
        toks = r.get("tokens") or {}
        decision = "APPROVE" if re.search(r"DECISION\s*=\s*APPROVE", text, re.I) else "REJECT"
        m = re.search(r"REASON\s*=\s*(.+)", text, re.I)
        return {"ok": r.get("returncode") == 0, "decision": decision,
                "reason": (m.group(1).strip()[:240] if m else text[-240:]),
                "model": model, "tokens": toks, "checked_at": _now()}
    except Exception as e:
        return {"ok": False, "decision": "PENDING", "reason": f"review unavailable: {type(e).__name__}", "model": model}
    finally:
        if iso:
            bench.cleanup_isolated(iso)


def _parse_mcp_command(source: str) -> list[str] | None:
    raw = source.strip()
    if raw.startswith("{"):
        try:
            j = json.loads(raw)
            c = j.get("command")
            if isinstance(c, list) and c:
                return [str(x) for x in c]
            if isinstance(c, str) and c.strip():
                return shlex.split(c)
        except Exception:
            return None
    if raw.startswith(("http://", "https://")):
        return None
    if raw.startswith("cmd:"):
        raw = raw[4:].strip()
    try:
        return shlex.split(raw) if raw else None
    except ValueError:
        return None


def _probe_plugin(path: str) -> dict:
    """Smoke-load a local plugin in an isolated HOME with a zero-cost free model."""
    iso = None
    try:
        iso = bench.make_isolated_home(profile=None, label="plugin-probe", copy_db=False)
        cfgp = os.path.join(iso["env"]["XDG_CONFIG_HOME"], "opencode", "opencode.json")
        with open(cfgp) as f:
            d = json.load(f)
        d["plugins"] = [p for p in (d.get("plugins") or []) if not isinstance(p, dict) or p.get("package") != path]
        d["plugins"].append({"package": os.path.abspath(path)})
        with open(cfgp, "w") as f:
            json.dump(d, f, indent=2)
        work = os.path.join(iso["root"], "work")
        os.makedirs(work, exist_ok=True)
        r = bench.run_prompt(iso["env"], work, "Reply with exactly: PLUGIN_PROBE_OK", "opencode/deepseek-v4.1-flash-free#low", timeout=60)
        ok = r.get("returncode") == 0 and "PLUGIN_PROBE_OK" in str(r.get("text") or "")
        return {"ok": ok, "returncode": r.get("returncode"), "tokens": r.get("tokens"),
                "error": None if ok else (str(r.get("stderr_tail") or r.get("errors") or "")[:200])}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    finally:
        if iso:
            bench.cleanup_isolated(iso)


def evaluate(kind: str, source: str, name: str | None = None, scope: str = "global",
             use_model: bool = True, review_model: str | None = None, timeout: int = 90,
             project: str | None = None) -> dict:
    """Quarantine + statically analyze a candidate and decide pending/rejected/approved-candidate."""
    kind = kind.lower().strip()
    if kind not in ("skill", "instruction", "agent", "mcp", "plugin"):
        raise ValueError("kind must be skill|instruction|agent|mcp|plugin")
    source = os.path.abspath(source) if kind in ("skill", "instruction", "agent") else str(source)
    if kind in ("skill", "instruction", "agent") and not os.path.exists(source):
        raise FileNotFoundError(source)
    reg = load_registry()
    src_hash = _sha_tree(source) if os.path.exists(source) else hashlib.sha256(source.encode()).hexdigest()
    try:
        nm = name or (os.path.basename(source.rstrip("/")) if kind != "skill" else os.path.basename(os.path.dirname(_find_skill_md(source))))
    except Exception:
        nm = name or os.path.basename(source.rstrip("/"))
    cid = _slug(f"{kind}-{nm}")
    qdir = os.path.join(base_dir(), "quarantine", cid)
    if os.path.isdir(qdir):
        shutil.rmtree(qdir)
    os.makedirs(qdir, mode=0o700, exist_ok=True)
    manifest: dict[str, Any] = {
        "id": cid, "kind": kind, "name": nm, "scope": scope, "source": source,
        "source_sha256": src_hash, "created_at": _now(), "project": os.path.abspath(project) if project else None, "files": [],
        "blockers": [], "warnings": [], "footprint": {}, "decision": "pending",
        "reasons": [], "optimization": [], "model_review": None,
    }
    try:
        if kind in ("skill", "instruction", "agent"):
            src_files = _files_in(source)
            total_chars = 0
            text_all = ""
            for src in src_files:
                rel = os.path.relpath(src, source) if os.path.isdir(source) else os.path.basename(src)
                dst = os.path.join(qdir, "files", rel)
                os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
                shutil.copy2(src, dst)
                os.chmod(dst, 0o600)
                manifest["files"].append({"rel": rel, "quarantine_path": dst,
                                          "size": os.path.getsize(dst), "sha256": _sha_tree(dst)})
                try:
                    txt = open(dst, errors="ignore").read()
                except OSError:
                    txt = ""
                total_chars += len(txt)
                text_all += "\n" + txt
                sc = _scan_text(txt)
                manifest["blockers"].extend(f"{rel}: {x}" for x in sc["blockers"])
                manifest["warnings"].extend(f"{rel}: {x}" for x in sc["warnings"])
            if kind == "skill":
                md = _find_skill_md(source)
                text = open(md, errors="ignore").read()
                fm, body = _parse_frontmatter(text)
                desc = str(fm.get("description") or "")
                nm = name or str(fm.get("name") or nm)
                manifest["name"] = nm
                cid = _slug(f"skill-{nm}")
                manifest["id"] = cid
                manifest["skill_name"] = nm
                manifest["footprint"] = _footprint(text, desc, extra_chars=max(0, total_chars - len(text)))
                if not desc:
                    manifest["warnings"].append("missing description (skill will not be advertised correctly)")
                if len(desc) > 300:
                    manifest["warnings"].append("description > 300 chars (paid every step)")
                    manifest["optimization"].append("shorten description to <= ~200 chars while preserving trigger terms")
                if manifest["footprint"]["body_tokens_est_once"] > 2500:
                    manifest["optimization"].append("move long reference sections to files loaded on demand")
                if len(manifest["optimization"]) and not name:
                    manifest["reasons"].append("needs optimization/review before global install")
            elif kind == "instruction":
                manifest["footprint"] = _footprint(text_all, "", 0)
            else:
                manifest["footprint"] = _footprint(text_all, "", 0)
        elif kind == "mcp":
            manifest["spec"] = source
            cmd = _parse_mcp_command(source)
            if not cmd:
                manifest["footprint"] = {"note": "remote/unknown MCP needs manual sandbox protocol probe"}
                manifest["reasons"].append("pending sandbox protocol/schema measurement")
            else:
                try:
                    probe = capabilities.probe_mcp(cmd)
                except Exception as e:
                    probe = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
                manifest["sandbox"] = probe
                if probe.get("ok"):
                    manifest["footprint"] = {
                        "tools_count": probe.get("tools_count"),
                        "schema_chars_total": probe.get("schema_chars_total"),
                        "schema_tokens_est_per_step": round((probe.get("schema_chars_total") or 0) / 4),
                        "max_tool_schema_chars": probe.get("max_tool_schema_chars"),
                        "server_instructions_chars": probe.get("server_instructions_chars"),
                    }
                    if (probe.get("tools_count") or 0) > 40 or (probe.get("schema_chars_total") or 0) > 30000 or (probe.get("server_instructions_chars") or 0) > 4000:
                        manifest["reasons"].append("MCP footprint exceeds per-step thresholds; prefer CLI/subset/project-scope")
                        manifest["optimization"].append("filter tools, reduce schema/instructions, or use an ephemeral CLI capability")
                    if (probe.get("tools_count") or 0) == 0:
                        manifest["reasons"].append("MCP exposes no tools; component ineffective")
                else:
                    manifest["reasons"].append("MCP sandbox probe failed: " + str(probe.get("error"))[:160])
                    manifest["warnings"].append("MCP cannot be measured in scrubbed sandbox (may need auth/network)")
        else:  # plugin / agent file fallback
            manifest["spec"] = source
            if os.path.isdir(source) or os.path.isfile(source):
                try:
                    src_files = _files_in(source)[:80]
                    total = 0
                    for src in src_files:
                        try:
                            size = os.path.getsize(src)
                            total += size
                            if size < 2_000_000:
                                txt = open(src, errors="ignore").read()
                                sc = _scan_text(txt)
                                manifest["blockers"].extend(f"{os.path.relpath(src, source)}: {x}" for x in sc["blockers"])
                        except OSError:
                            pass
                    manifest["footprint"] = {"files": len(src_files), "bytes": total}
                except Exception as e:
                    manifest["warnings"].append(f"plugin static scan warning: {type(e).__name__}")
                if kind == "plugin":
                    try:
                        probe = _probe_plugin(source)
                    except Exception as e:
                        probe = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
                    manifest["sandbox"] = probe
                    if probe.get("ok"):
                        manifest["warnings"].append("plugin passed isolated smoke; review manifest/metrics before global scope")
                    else:
                        manifest["reasons"].append("plugin sandbox smoke failed: " + str(probe.get("error"))[:160])
                        manifest["warnings"].append("plugin smoke unavailable/failed (may need config/network)")
            else:
                manifest["reasons"].append("pending sandbox measurement (package not a local path)")
    except Exception as e:
        manifest["blockers"].append(f"evaluation error: {type(e).__name__}: {str(e)[:160]}")
    if manifest["blockers"]:
        manifest["decision"] = "rejected"
    elif kind in ("mcp", "plugin"):
        if manifest["reasons"]:
            manifest["decision"] = "pending"
        else:
            manifest["decision"] = "approved-candidate"
    elif "needs optimization/review before global install" in manifest["reasons"]:
        manifest["decision"] = "pending"
    else:
        manifest["decision"] = "approved-candidate"

    # Optional strong-model review; cached by source hash + model.
    if use_model and manifest["decision"] in ("approved-candidate", "pending"):
        model = review_model or _review_model()
        cache = reg.get("review_cache", {})
        key = hashlib.sha256(f"{model}:{src_hash}:{kind}".encode()).hexdigest()
        rv = cache.get(key)
        if not rv:
            rv = _model_review(manifest, model, timeout=timeout)
            cache[key] = rv
            reg["review_cache"] = cache
        manifest["model_review"] = rv
        if not rv.get("ok"):
            manifest["decision"] = "pending"
            manifest["reasons"].append("strong-model review unavailable (fail-closed)")
        elif rv.get("decision") != "APPROVE":
            manifest["decision"] = "rejected"
            manifest["reasons"].append("model review rejected: " + str(rv.get("reason"))[:200])
        elif manifest["decision"] == "pending":
            manifest["reasons"].append("model approved; remaining deterministic optimization/sandbox warning")
        else:
            manifest["decision"] = "approved-candidate"
    os.makedirs(os.path.join(base_dir(), "manifests"), mode=0o700, exist_ok=True)
    mp = os.path.join(base_dir(), "manifests", f"{cid}.json")
    with open(mp, "w") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    os.chmod(mp, 0o600)
    reg["capabilities"][cid] = {
        "id": cid, "kind": kind, "name": manifest["name"], "scope": scope,
        "status": "pending" if manifest["decision"] != "approved-candidate" else "quarantined",
        "decision": manifest["decision"], "source_sha256": src_hash,
        "manifest": mp, "updated_at": _now(),
    }
    save_registry(reg)
    return manifest


def _review_model() -> str:
    lp = config.local_profile_file()
    try:
        with open(lp) as f:
            local = json.load(f)
        m = local.get("review_model")
        if isinstance(m, str) and m:
            return m
    except Exception:
        pass
    return "opencode-go/kimi-k3.2-flash"


def approve_skill(manifest: dict, install: bool = True) -> dict:
    if manifest.get("kind") != "skill" or manifest.get("decision") != "approved-candidate":
        raise ValueError("only approved-candidate skills can be installed (run evaluate + review)")
    name = manifest.get("skill_name") or manifest.get("name")
    if manifest.get("scope") == "project":
        if not manifest.get("project"):
            raise ValueError("project-scoped skill requires --project PATH")
        cfg_skills = os.path.join(manifest["project"], ".opencode", "skills")
    else:
        cfg_skills = os.path.join(config.opencode_config_dir(), "skills")
    os.makedirs(cfg_skills, mode=0o700, exist_ok=True)
    target = os.path.join(cfg_skills, _slug(str(name)))
    src_md = _find_skill_md(manifest["source"])
    src_root = os.path.dirname(src_md) if os.path.isfile(src_md) else src_md
    in_place = os.path.realpath(src_root) == os.path.realpath(target)
    if os.path.exists(target) and not in_place:
        raise FileExistsError(f"skill already installed: {target}")
    backup.create_backup()
    if install and not in_place:
        shutil.copytree(src_root, target, dirs_exist_ok=True)
        for dp, dn, fn in os.walk(target):
            os.chmod(dp, 0o700)
            for n in fn:
                os.chmod(os.path.join(dp, n), 0o600)
    reg = load_registry()
    e = reg["capabilities"].setdefault(manifest["id"], {})
    inst_path = target if install else None
    inst_hash = _sha_tree(target) if install and os.path.isdir(target) else None
    e.update({"status": "approved", "installed_path": inst_path,
              "installed_sha256": inst_hash, "source_sha256": inst_hash or manifest.get("source_sha256"),
              "approved_at": _now(), "decision": "approved", "scope": manifest.get("scope", "global"),
              "project": os.path.abspath(manifest["project"]) if manifest.get("project") else None})
    if manifest.get("scope") == "project" and manifest.get("project"):
        projects = set(reg.get("projects") or [])
        projects.add(os.path.abspath(manifest["project"]))
        reg["projects"] = sorted(projects)
    reg["capabilities"][manifest["id"]] = e
    save_registry(reg)
    sync_state = _sync_policies_if_configured()
    audit.log("admission-approve-skill", cap_id=manifest["id"], name=str(name), scope=str(manifest.get("scope")),
              project=manifest.get("project"), installed_path=target, policy_sync=sync_state)
    return {"id": manifest["id"], "status": "approved", "installed_path": target,
            "installed_sha256": inst_hash, "policy_sync": sync_state}


def approve_capability(cid: str, force: bool = False) -> dict:
    reg = load_registry()
    e = reg["capabilities"].get(cid)
    if not e:
        raise KeyError(cid)
    if e.get("decision") not in ("approved-candidate",) and not force:
        raise ValueError("capability is not an approved-candidate; use force after review")
    e["status"] = "approved"
    e["approved_at"] = _now()
    if e.get("kind") == "skill" and e.get("installed_path") and os.path.isdir(e["installed_path"]):
        e["installed_sha256"] = _sha_tree(e["installed_path"])
    reg["capabilities"][cid] = e
    save_registry(reg)
    sync_state = _sync_policies_if_configured()
    audit.log("admission-approve-capability", cap_id=cid, kind=e.get("kind"), force=force, policy_sync=sync_state)
    return e


def _sync_policies_if_configured() -> str:
    """Sync policies after approval; fail loudly if config exists and sync fails.

    Failing loudly is safe because the default skill.use/mcp.use/plugin.use policy
    is deny, so an unsynced approved item stays blocked rather than leaking in.
    """
    if not os.path.isfile(config.primary_config_file()):
        return "skipped-no-config"
    try:
        sync_policies(yes=True)
    except Exception as e:
        raise RuntimeError(f"approved in registry, but admission policy sync failed: {e}") from e
    return "applied"


def skill_integrity(e: dict) -> tuple[bool, str]:
    """Verify installed skill bytes against the hash captured at approval."""
    p = e.get("installed_path")
    expected = e.get("installed_sha256") or (e.get("source_sha256") if e.get("decision") == "baseline-approved" else None)
    if not p or not os.path.isdir(p):
        return False, "installed-path-missing"
    if not expected:
        return False, "missing-approved-hash"
    try:
        cur = _sha_tree(p)
    except OSError as err:
        return False, f"hash-error:{err}"
    if cur != expected:
        return False, "hash-mismatch"
    return True, "ok"


def discover_projects() -> list[str]:
    """Registered projects plus OpenCode-known project directories (read-only)."""
    reg = load_registry()
    found = {os.path.abspath(p) for p in (reg.get("projects") or []) if isinstance(p, str) and p}
    db = config.opencode_db_path()
    if os.path.isfile(db):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
            try:
                for (d,) in con.execute("select directory from project_directory"):
                    if isinstance(d, str) and d:
                        found.add(os.path.abspath(d))
                for (d,) in con.execute("select worktree from project"):
                    if isinstance(d, str) and d and d != "/":
                        found.add(os.path.abspath(d))
            finally:
                con.close()
        except Exception:
            pass
    return sorted(found)


def unapproved_project_skills(reg: dict | None = None, projects: list[str] | None = None) -> list[dict]:
    """Project skill directories not explicitly approved at that exact path/hash.

    Matching only by skill name is unsafe: another project could reuse the name
    or an approved directory could be modified after approval.
    """
    reg = reg or load_registry()
    approved = [e for e in reg.get("capabilities", {}).values()
                if e.get("kind") == "skill" and e.get("status") == "approved"]
    out: list[dict] = []
    for proj in (projects if projects is not None else discover_projects()):
        sdir = os.path.join(proj, ".opencode", "skills")
        if not os.path.isdir(sdir):
            continue
        for n in sorted(os.listdir(sdir)):
            p = os.path.join(sdir, n)
            if not os.path.isdir(p) and not os.path.islink(p):
                continue
            rp = os.path.realpath(p)
            candidates = [e for e in approved if _slug(str(e.get("name") or n)) == _slug(n)
                          and e.get("installed_path") and os.path.realpath(e["installed_path"]) == rp]
            # If name matches only via directory slug (custom SKILL.md name),
            # still require the exact approved installed_path.
            if not candidates:
                candidates = [e for e in approved if e.get("installed_path")
                              and os.path.realpath(e["installed_path"]) == rp]
            reason = "not-approved"
            ok = False
            for e in candidates:
                scope = e.get("scope") or "global"
                if scope == "project" and e.get("project") and os.path.abspath(e["project"]) != os.path.abspath(proj):
                    reason = "project-scope-mismatch"
                    continue
                integ_ok, why = skill_integrity(e)
                if integ_ok:
                    ok = True
                    break
                reason = why
            if not ok:
                out.append({"name": n, "path": p, "project": proj, "reason": reason})
    return out


def bootstrap_baseline() -> dict:
    """Grandfather already-installed skills/plugins into the registry once."""
    reg = load_registry()
    if reg.get("capabilities"):
        return {"status": "already-bootstrapped", "capabilities": len(reg["capabilities"])}
    added = []
    for root in (os.path.join(config.opencode_config_dir(), "skills"),
                 os.path.join(config.runtime_dir(), "skills")):
        if not os.path.isdir(root):
            continue
        for n in sorted(os.listdir(root)):
            path = os.path.join(root, n)
            if os.path.isdir(path) and os.path.isfile(os.path.join(path, "SKILL.md")):
                cid = _slug(f"skill-{n}")
                if cid in reg["capabilities"]:
                    continue
                reg["capabilities"][cid] = {
                    "id": cid, "kind": "skill", "name": n, "scope": "global",
                    "status": "approved", "decision": "baseline-approved",
                    "source_sha256": _sha_tree(path), "installed_sha256": _sha_tree(path), "installed_path": path,
                    "updated_at": _now(), "manifest": None,
                }
                added.append(cid)
    try:
        cfgp = config.primary_config_file()
        with open(cfgp) as f:
            d = jsonc.loads(f.read())
        for i, p in enumerate(d.get("plugins", []) or []):
            pkg = p.get("package") if isinstance(p, dict) else p
            if isinstance(pkg, str) and pkg:
                cid = _slug(f"plugin-{os.path.basename(pkg)}")
                if cid not in reg["capabilities"]:
                    reg["capabilities"][cid] = {
                        "id": cid, "kind": "plugin", "name": pkg, "scope": "global",
                        "status": "approved", "decision": "baseline-approved",
                        "updated_at": _now(), "manifest": None,
                    }
                    added.append(cid)
    except Exception:
        pass
    save_registry(reg)
    return {"status": "bootstrapped", "added": added, "capabilities": len(reg["capabilities"])}


def policy_list(reg: dict | None = None) -> list[dict]:
    reg = reg or load_registry()
    approved = [e for e in reg.get("capabilities", {}).values() if e.get("status") == "approved"]
    pol: list[dict] = [
        {"action": "mcp.use", "resource": "*", "effect": "deny"},
        {"action": "skill.use", "resource": "*", "effect": "deny"},
        {"action": "plugin.use", "resource": "*", "effect": "deny"},
    ]
    # Built-in/application skills and the package's own runtime skill are baseline-safe.
    skill_ids = {"browser", "opencode", "report", "tokensaver"}
    plugin_paths = {os.path.abspath(config.plugin_runtime_dir())}
    for e in approved:
        if e.get("kind") == "skill" and e.get("name"):
            # Tampered/unverified skill files are not allowlisted for skill.use.
            if e.get("installed_path") and skill_integrity(e)[0]:
                skill_ids.add(_slug(e["name"]))
        elif e.get("kind") == "mcp" and e.get("name"):
            pol.append({"action": "mcp.use", "resource": e["name"], "effect": "allow"})
        elif e.get("kind") == "plugin" and e.get("name"):
            plugin_paths.add(e["name"])
    for s in sorted(x for x in skill_ids if x):
        pol.append({"action": "skill.use", "resource": s, "effect": "allow"})
    for p in sorted(x for x in plugin_paths if x):
        pol.append({"action": "plugin.use", "resource": p, "effect": "allow"})
    return pol


def sync_policies(yes: bool = False) -> dict:
    cfgp = config.primary_config_file()
    if not os.path.isfile(cfgp):
        raise FileNotFoundError(cfgp)
    with open(cfgp) as f:
        text = f.read()
    if not load_registry().get("capabilities"):
        bootstrap_baseline()
    pol = policy_list()
    new_text = jsonc.set_object_key(text, ["policies"], pol)
    jsonc.loads(new_text)  # validate before touching user config
    out = {"status": "applied" if yes else "dry-run", "config_file": cfgp, "policies": len(pol), "policies_preview": pol}
    if yes:
        bdir = backup.create_backup(extra_paths=[registry_path()])
        tmp = cfgp + ".tokensaver.tmp"
        with open(tmp, "w") as f:
            f.write(new_text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, cfgp)
        out["backup_dir"] = bdir
        audit.log("admission-sync-policies", config_file=cfgp, policies=len(pol), backup_dir=bdir)
    return out


def status() -> dict:
    reg = load_registry()
    caps = reg.get("capabilities", {})
    out = {"capabilities": len(caps), "by_status": {}, "items": list(caps.values())}
    for e in caps.values():
        st = e.get("status", "?")
        out["by_status"][st] = out["by_status"].get(st, 0) + 1
    return out
