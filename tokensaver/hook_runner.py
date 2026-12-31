"""Consent-installed hook runner for non-OpenCode agents (Claude Code and Codex).

Implements:
- PreToolUse admission enforcement for direct skill creation/edit or unapproved
  SKILL.md reads (via file tools and shell/apply_patch), using the official
  hookSpecificOutput.permissionDecision = "deny" contract shared by Claude Code
  and Codex.
- Claude Code PostToolUse L1 shaping for Bash stdout using updatedToolOutput that
  preserves the exact Bash tool output object shape (stderr/interrupted/isImage
  untouched). Exact stdout is saved and SHA-256 verified before replacement.

All errors fail open (print {} and exit 0) so internal hook failures never break
a user's tool call. Skill tools (Skill in Claude, skills via harness) are never
blocked by PreToolUse here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
from typing import Any

from . import config

SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._\-]{16,})"
)
CODE_RE = re.compile(
    r"^\s*(?:def |class |function |import |from |const |let |var |return\b|if\s*\(|for\s*\(|while\s*\(|"
    r"public |private |async |export |package |#include|\bfn |\bstruct |\bimpl )"
)
ERR_RE = re.compile(r"\b(error|err!|failed|failure|exception|traceback|panic)\b", re.I)
SKILL_DIR_RE = re.compile(r"(?:/\.claude/skills(?:/|$)|/\.opencode/skills(?:/|$)|^\.claude/skills(?:/|$)|^\.opencode/skills(?:/|$))")
MUTATE_CMD_RE = re.compile(r"(?:^|[\s;&|])(rm|rmdir|mv|shred|chmod|chown|tee|truncate|dd|mkdir|touch|cp|rsync|ln)(?:\s|$)")
CAT_SKILL_MD_RE = re.compile(r"\b(cat|sed|awk|head|tail|less|more|nl|strings|python3?|node)\b")


def hook_command() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = f"import sys; sys.path.insert(0, {repo_root!r}); from tokensaver.hook_runner import main; main()"
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


def hook_target_path(agent: str, home: str | None = None) -> str:
    home = home or os.path.expanduser("~")
    if agent == "claude-code":
        base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
        return os.path.join(base, "settings.json")
    if agent == "codex":
        base = os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")
        return os.path.join(base, "hooks.json")
    raise ValueError(f"hooks not supported for adapter {agent}")


def hook_fragment(agent: str) -> dict[str, list[dict]]:
    cmd = hook_command()
    if agent == "claude-code":
        return {
            "PreToolUse": [{"matcher": "Read|Write|Edit|MultiEdit|Bash",
                            "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}],
            "PostToolUse": [{"matcher": "Bash",
                             "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}],
        }
    if agent == "codex":
        return {
            "PreToolUse": [{"matcher": "Bash|apply_patch",
                            "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}],
        }
    raise ValueError(f"hooks not supported for adapter {agent}")


def _norm_path(p: str) -> str:
    return str(p or "").replace("\\", "/")


def is_skill_path(p: str) -> bool:
    n = _norm_path(p)
    if "/.claude/skills" in n or "/.opencode/skills" in n or n.startswith(".claude/skills") or n.startswith(".opencode/skills"):
        return True
    # Also cover configured user skill roots for Claude (~/.claude/skills).
    claude_home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    claude_skills = _norm_path(os.path.join(claude_home, "skills")).rstrip("/")
    return n == claude_skills or n.startswith(claude_skills + "/")


def _clean_tokensaver_command(cmd: str) -> bool:
    s = str(cmd or "").strip()
    if not s or re.search(r"[;&|`$<>\\]", s):
        return False
    return bool(re.match(r"^(?:python3?(?:\.\d+)?\s+-m\s+tokensaver|tokensaver)\s+(admit|admission|capabilities|guard)\b", s))


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}


def handle_pre_tool(payload: dict) -> dict:
    tool = str(payload.get("tool_name") or "")
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    tl = tool.lower()
    if tool == "Skill" or tl == "skill":
        return {}  # native skill loader remains the gated path

    fp = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
    if isinstance(fp, str) and fp:
        if tl in ("read", "notebookread") and is_skill_path(fp):
            if os.path.basename(_norm_path(fp)) == "SKILL.md":
                return _deny("Direct SKILL.md reading is blocked by AI Agent Token Saver; use the native Skill tool for skills admitted via tokensaver.")
        if tl in ("write", "edit", "multiedit", "notebookedit") and is_skill_path(fp):
            return _deny("Direct skill-file edits/writes are blocked; use 'tokensaver admit' with explicit user approval.")
        if tl == "apply_patch":
            txt = str(inp.get("command") or inp.get("patch") or fp)
            if is_skill_path(txt) or SKILL_DIR_RE.search(_norm_path(txt)):
                return _deny("Patch edits inside skill directories are blocked; use 'tokensaver admit'.")

    cmd = inp.get("command") or (payload.get("tool_input") if isinstance(payload.get("tool_input"), str) else None)
    if isinstance(cmd, str) and cmd and (tl in ("bash", "shell", "apply_patch") or tl.startswith("bash")):
        n = _norm_path(cmd)
        if tl == "apply_patch":
            if ".claude/skills" in n or ".opencode/skills" in n:
                return _deny("Patch edits inside skill directories are blocked; use 'tokensaver admit'.")
            return {}
        if _clean_tokensaver_command(cmd):
            return {}
        if ".claude/skills" in n or ".opencode/skills" in n:
            if "SKILL.md" in n and CAT_SKILL_MD_RE.search(n):
                return _deny("Shell reading of unapproved SKILL.md files is blocked; use the native Skill tool or 'tokensaver capabilities show'.")
            if MUTATE_CMD_RE.search(n) or re.search(r"[<>]", n):
                return _deny("Shell commands that create/modify files in skill directories are blocked; use 'tokensaver admit' with approval.")
    return {}


def looks_protected(text: str) -> bool:
    trimmed = text.lstrip()
    if SECRET_RE.search(text) or "diff --git " in text:
        return True
    if trimmed.startswith("{") or trimmed.startswith("["):
        try:
            if isinstance(json.loads(text), (dict, list)):
                return True
        except Exception:
            pass
    if re.match(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b|<script\b|<style\b|<\?xml\b)", text, re.I):
        return True
    if re.match(r"^\s*(?:SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)\b", text, re.I):
        return True
    lines = text.splitlines()
    non = 0
    code = 0
    yaml_like = 0
    for l in lines[:200]:
        if not l.strip():
            continue
        non += 1
        clean = re.sub(r"^\s*\d+\s*[:|\t]\s?", "", l)
        if CODE_RE.search(clean):
            code += 1
        if re.match(r"^\s*[A-Za-z_][\w.-]*\s*:\s+[^,\[\]{}]+$", clean):
            yaml_like += 1
    if non >= 10 and code / non > 0.6:
        return True
    if non >= 12 and yaml_like / non > 0.7:
        return True
    return False


def store_exact(text: str, store_dir: str | None = None) -> tuple[str, str]:
    b = text.encode("utf-8")
    h = hashlib.sha256(b).hexdigest()
    sdir = store_dir or os.path.join(config.runtime_dir(), "store", "tool-results")
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    os.chmod(sdir, 0o700)
    dst = os.path.join(sdir, h + ".txt")
    if not (os.path.isfile(dst) and hashlib.sha256(open(dst, "rb").read()).hexdigest() == h):
        tmp = dst + f".{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(b)
        os.chmod(tmp, 0o600)
        if hashlib.sha256(open(tmp, "rb").read()).hexdigest() != h:
            os.remove(tmp)
            raise OSError("stored original failed sha256 verification")
        os.replace(tmp, dst)
    os.chmod(dst, 0o600)
    return dst, h


def shape_stdout(text: str, min_bytes: int = 16000, min_lines: int = 180, store_dir: str | None = None) -> tuple[str, dict]:
    info = {"shaped": False, "saved_chars": 0}
    if len(text.encode("utf-8")) < min_bytes or len(text.splitlines()) < min_lines or looks_protected(text):
        return text, info
    path, h = store_exact(text, store_dir=store_dir)
    lines = text.splitlines()
    header = (f"[tokensaver: large Bash stdout compacted; byte-exact original saved]\n"
              f"bytes={len(text.encode('utf-8'))} lines={len(lines)} sha256={h}\n"
              f"full: {path}\n--- head ---")
    tail_hdr = "\n--- tail (last 40 lines; errors preserved separately) ---\n"
    errs = [l for l in lines if ERR_RE.search(l)][:30]
    err_hdr = "\n--- notable error lines (up to 30) ---\n" + "\n".join(errs) if errs else ""
    out = header + "\n" + "\n".join(lines[:25]) + err_hdr + tail_hdr + "\n".join(lines[-40:])
    out += f"\n[full exact output: {path}]\n"
    if len(out.encode("utf-8")) >= min_bytes or len(out) >= len(text):
        return text, info
    info.update({"shaped": True, "saved_chars": len(text) - len(out)})
    return out, info


def handle_post_tool(payload: dict) -> dict:
    if str(payload.get("tool_name") or "") != "Bash":
        return {}
    tr = payload.get("tool_response")
    if not isinstance(tr, dict) or not isinstance(tr.get("stdout"), str):
        return {}
    shaped, info = shape_stdout(tr["stdout"])
    if not info.get("shaped"):
        return {}
    new_tr = dict(tr)
    new_tr["stdout"] = shaped  # preserve stderr, interrupted, isImage and any other keys
    return {"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "updatedToolOutput": new_tr,
    }}


def handle(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    ev = payload.get("hook_event_name")
    if ev == "PreToolUse":
        return handle_pre_tool(payload)
    if ev == "PostToolUse":
        return handle_post_tool(payload)
    return {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        out = handle(payload)
    except Exception:
        out = {}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    sys.stdout.flush()
    return 0
