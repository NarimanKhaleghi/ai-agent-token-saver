// tokensaver V2 plugin.
// Two independent, fail-open layers:
//   L1 tool_result_shaping : compacts new very large shell/execute outputs for paid
//                            models, keeping exact originals retrievable by path.
//   L2 history_ccr          : deterministically replaces old large tool results in the
//                            outgoing request with a compact pointer (same bytes every
//                            time for identical content, so prompt-cache prefixes stay stable).
// Free models receive untouched context (bypass). Observe-only mode records metrics only.
import { Plugin } from "@opencode/plugin"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import crypto from "node:crypto"

type AnyRecord = Record<string, any>

interface Profile {
  name: string
  plugin: {
    enabled: boolean
    observe_only: boolean
    tool_result_shaping: {
      enabled: boolean
      min_bytes: number
      min_lines: number
      head_lines: number
      tail_lines: number
      max_error_lines: number
      max_summary_bytes: number
      free_models_bypass: boolean
      store_retention_hours: number
    }
    history_ccr: {
      enabled: boolean
      protect_recent_turns?: number
      protect_recent_results?: number
      protect_recent_tokens?: number
      pointerize_code?: boolean
      min_bytes: number
      max_summary_bytes: number
      store_retention_hours: number
    }
    admission_guard?: {
      enabled?: boolean
      block_direct_shell?: boolean
    }
  }
}

const DEFAULTS = {
  min_bytes: 16000,
  min_lines: 200,
  head_lines: 40,
  tail_lines: 60,
  max_error_lines: 80,
  max_summary_bytes: 16000,
  free_models_bypass: true,
  store_retention_hours: 72,
}

const SECRET_RE = /(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._\-]{16,}|xox[abpr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_\-]{20,}|(?:api[_-]?key|client[_-]?secret|access[_-]?token|password|passwd)\s*[:=]\s*["']?[A-Za-z0-9._\-]{12,})/i
const ERROR_RE = /(?:\berror\b|\bfail(?:ed|ure|ing|s)?\b|\bexception\b|traceback|assert(?:ion)?|\bpanic\b|\bfatal\b|\bERR(?:OR)?\b|\b(?:4|5)\d{2}\b|not ok|✗|×|FAIL|Error:|E\d{2,}|TS\d{4,}|exit code|Exit code|segmentation|expected|received)/i
const CODE_RE = /^(?:\s*(?:def |class |func |fn |impl |struct |enum |trait |pub |mod |use |package |import |from |const |let |var |function |export |return |#include|using |interface |type |async |await |if\s*\(|for\s*\(|while\s*\(|switch\s*\(|case |try\s*\{|catch\s*\(|public |private |protected |static |void |SELECT |INSERT |UPDATE |DELETE |CREATE TABLE ))/i

function dataDir(): string {
  if (process.env.TOKENSAVER_DATA_DIR) return process.env.TOKENSAVER_DATA_DIR
  const xdg = process.env.XDG_DATA_HOME || path.join(os.homedir(), ".local", "share")
  return path.join(xdg, "ai-agent-token-saver")
}

function loadProfile(name: string): Profile | null {
  try {
    const p = path.join(dataDir(), "runtime", "profiles", `${name}.json`)
    const raw = fs.readFileSync(p, "utf8")
    const j = JSON.parse(raw)
    if (!j || j.schema_version !== 1 || !j.plugin) return null
    return j as Profile
  } catch {
    return null
  }
}

function sha256(text: string): string {
  return crypto.createHash("sha256").update(text, "utf8").digest("hex")
}

function isFreeModel(model: AnyRecord | undefined | null, registryFree: Set<string>): boolean {
  if (!model) return false
  const id = String(model.id ?? model.modelID ?? "")
  const prov = String(model.providerID ?? "")
  if (id.endsWith("-free") || id.includes("contributor-free")) return true
  if (id === "big-pickle" || id === "grok-code") return true
  if (registryFree.has(`${prov}/${id}`)) return true
  return false
}

function looksProtected(content: string): boolean {
  const trimmed = content.trimStart()
  if (content.includes("diff --git ") || trimmed.startsWith("diff --git")) return true
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      JSON.parse(content)
      return true
    } catch {
      // not valid JSON
    }
  }
  if (/^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b|<script\b|<style\b|<\?xml\b)/i.test(content)) return true
  if (/^\s*(?:SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)\b/i.test(content)) return true
  const lines = content.split(/\r?\n/)
  const sample = lines.slice(0, 200)
  let code = 0
  let nonEmpty = 0
  let yamlLike = 0
  let cssLike = 0
  for (const l of sample) {
    if (!l.trim()) continue
    nonEmpty++
    // `read` results often prefix lines with numbers (e.g. "42: code"); strip
    // that prefix before code/YAML/CSS heuristics so source is still protected.
    const clean = l.replace(/^\s*\d+\s*[:|\t]\s?/, "")
    if (CODE_RE.test(clean)) code++
    if (/^\s*[A-Za-z_][\w.-]*\s*:\s+[^,\[\]{}]+$/.test(clean)) yamlLike++
    if (/^\s*[-A-Za-z_][\w-]*\s*:\s*[^;{}]+;\s*$/.test(clean)) cssLike++
  }
  if (nonEmpty >= 10 && code / nonEmpty > 0.6) return true
  // Conservative structured-text protection: YAML/TOML/CSS are not log output.
  if (nonEmpty >= 12 && yamlLike / nonEmpty > 0.7) return true
  if (nonEmpty >= 12 && cssLike / nonEmpty > 0.7) return true
  if (lines.length >= 12 && /^\s*\[[A-Za-z0-9_.-]+\]\s*$/m.test(content) && lines.filter((l) => /^\s*[A-Za-z0-9_.-]+\s*=/.test(l)).length > 3) return true
  return false
}

function redactSecrets(value: any, depth = 0): { value: any; count: number } {
  if (depth > 8) return { value, count: 0 }
  if (typeof value === "string") {
    const re = new RegExp(SECRET_RE.source, "gi")
    let count = 0
    const out = value.replace(re, () => {
      count++
      return "[tokensaver:secret-redacted]"
    })
    return { value: out, count }
  }
  if (Array.isArray(value)) {
    let count = 0
    const out = value.map((v) => {
      const r = redactSecrets(v, depth + 1)
      count += r.count
      return r.value
    })
    return { value: out, count }
  }
  if (value && typeof value === "object") {
    let count = 0
    const out: AnyRecord = {}
    for (const [k, v] of Object.entries(value)) {
      const r = redactSecrets(v, depth + 1)
      count += r.count
      out[k] = r.value
    }
    return { value: out, count }
  }
  return { value, count: 0 }
}

const EMAIL_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/
const PRIVATE_PATH_RE = /(^|[\s"'`(])(?:\/(?:home|Users)\/[A-Za-z0-9._-]+[^\s"'`)]*|~\/[^\s"'`)]*|[A-Za-z]:\\Users\\[^\s"'`)]*)/

function collectStrings(value: any, depth = 0, out: string[] = []): string[] {
  if (depth > 8) return out
  if (typeof value === "string") {
    out.push(value)
  } else if (Array.isArray(value)) {
    for (const v of value) collectStrings(v, depth + 1, out)
  } else if (value && typeof value === "object") {
    for (const v of Object.values(value)) collectStrings(v, depth + 1, out)
  }
  return out
}

function publicPacketViolation(messages: AnyRecord[]): string | null {
  for (const s of collectStrings(messages)) {
    if (!s) continue
    if (SECRET_RE.test(s)) return "secret-like token"
    if (PRIVATE_PATH_RE.test(s)) return "private filesystem path"
    if (EMAIL_RE.test(s)) return "email/personal identifier"
    if (/```|diff --git /.test(s)) return "code/diff block"
    if (s.length > 120 && looksProtected(s)) return "code/structured payload"
    if (/[A-Za-z0-9+/]{160,}={0,2}/.test(s) || /[0-9a-fA-F]{160,}/.test(s)) return "opaque encoded payload"
  }
  return null
}

function sanitizeHelperText(s: string): string {
  let out = redactSecrets(s).value
  out = out.replace(new RegExp(PRIVATE_PATH_RE.source, "g"), "$1[private-path]")
  out = out.replace(new RegExp(EMAIL_RE.source, "g"), "[email-redacted]")
  return out
}

function ensureStore(storeDir: string): void {
  try {
    fs.mkdirSync(storeDir, { recursive: true, mode: 0o700 })
    try {
      fs.chmodSync(storeDir, 0o700)
    } catch {}
  } catch {}
}

function storeOriginal(storeDir: string, hash: string, content: string): string | null {
  ensureStore(storeDir)
  const file = path.join(storeDir, `${hash}.txt`)
  const tmp = path.join(storeDir, `.${hash}.${process.pid}.${Date.now()}.tmp`)
  try {
    if (fs.existsSync(file)) {
      try {
        if (sha256(fs.readFileSync(file, "utf8")) === hash) return file
      } catch {}
    }
    fs.writeFileSync(tmp, content, { mode: 0o600 })
    try {
      fs.chmodSync(tmp, 0o600)
    } catch {}
    // verify the exact bytes/hash before exposing the path to the model
    if (sha256(fs.readFileSync(tmp, "utf8")) !== hash) throw new Error("store verification failed")
    try {
      const fd = fs.openSync(tmp, "r")
      try {
        fs.fsyncSync(fd)
      } finally {
        fs.closeSync(fd)
      }
    } catch {}
    fs.renameSync(tmp, file)
    try {
      fs.chmodSync(file, 0o600)
    } catch {}
    if (sha256(fs.readFileSync(file, "utf8")) !== hash) throw new Error("store read-back failed")
    return file
  } catch {
    try {
      if (fs.existsSync(tmp)) fs.unlinkSync(tmp)
    } catch {}
    return null
  }
}

function cleanupStore(storeDir: string, retentionHours: number): number {
  if (!retentionHours || retentionHours <= 0) return 0
  const cutoff = Date.now() - retentionHours * 3600 * 1000
  let removed = 0
  try {
    for (const name of fs.readdirSync(storeDir)) {
      if (!name.endsWith(".txt")) continue
      const p = path.join(storeDir, name)
      try {
        const st = fs.statSync(p)
        if (st.isFile() && st.mtimeMs < cutoff) {
          fs.unlinkSync(p)
          removed++
        }
      } catch {}
    }
  } catch {}
  return removed
}

function summarize(content: string, opts: typeof DEFAULTS, tool: string, file: string, hash: string): string {
  const lines = content.split(/\r?\n/)
  const totalLines = lines.length
  const bytes = Buffer.byteLength(content, "utf8")
  const headN = Math.max(0, opts.head_lines)
  const tailN = Math.max(0, opts.tail_lines)
  const head = lines.slice(0, headN)
  const tailStart = Math.max(headN, totalLines - tailN)
  const tail = lines.slice(tailStart)
  const covered = new Set<number>()
  for (let i = 0; i < headN && i < totalLines; i++) covered.add(i)
  for (let i = tailStart; i < totalLines; i++) covered.add(i)

  const errors: string[] = []
  if (opts.max_error_lines > 0) {
    for (let i = 0; i < totalLines && errors.length < opts.max_error_lines; i++) {
      if (covered.has(i)) continue
      const l = lines[i]
      if (ERROR_RE.test(l)) errors.push(`${i + 1}: ${l.length > 500 ? l.slice(0, 500) + "…" : l}`)
    }
  }

  const parts: string[] = []
  parts.push(`[tokensaver] ${tool} output compacted: ${totalLines} lines, ${bytes} bytes, sha256=${hash}`)
  parts.push(`Full output saved locally: ${file} (use read with offset/limit, or sed -n 'X,Yp', to retrieve any exact part).`)
  parts.push(`--- first ${head.length} lines ---`)
  parts.push(head.join("\n"))
  if (errors.length) {
    parts.push(`--- matching error/assertion lines (${errors.length}, with original line numbers) ---`)
    parts.push(errors.join("\n"))
  }
  if (tail.length) {
    parts.push(`--- last ${tail.length} lines ---`)
    parts.push(tail.join("\n"))
  }
  let out = parts.join("\n")
  // hard cap: if summary unexpectedly exceeds cap, keep header + as much head as fits + tail marker
  if (Buffer.byteLength(out, "utf8") > opts.max_summary_bytes) {
    const header = parts.slice(0, 2).join("\n") + "\n--- first lines (truncated) ---\n"
    const budget = Math.max(256, opts.max_summary_bytes - Buffer.byteLength(header, "utf8") - 80)
    let kept = ""
    for (const l of lines) {
      if (Buffer.byteLength(kept + l + "\n", "utf8") > budget) break
      kept += l + "\n"
    }
    out = header + kept + `\n[truncated summary; full output at ${file}]`
  }
  return out
}

function isUnderPath(absNorm: string, rootAbs: string): boolean {
  const r = rootAbs.replace(/\\/g, "/").replace(/\/+$/, "")
  return absNorm === r || absNorm.startsWith(r + "/")
}

function expandAndResolve(raw: string, cwd: string): string {
  let s = String(raw ?? "").trim()
  if (s.startsWith("~/")) s = path.join(os.homedir(), s.slice(2))
  return path.resolve(cwd, s).replace(/\\/g, "/")
}

function realpathSafe(p: string): string {
  try { return fs.realpathSync(p).replace(/\\/g, "/") } catch { return path.resolve(p).replace(/\\/g, "/") }
}

function shaTreeDir(root: string): string | null {
  try {
    const h = crypto.createHash("sha256")
    const skip = new Set([".git", "node_modules", "__pycache__"])
    // Match tokensaver.admission._sha_tree: per directory, sorted files hashed
    // first, then non-symlink sorted subdirectories (os.walk top-down).
    const cmp = (a: string, b: string) => Buffer.from(a, "utf8").compare(Buffer.from(b, "utf8"))
    const walk = (dir: string) => {
      const names = fs.readdirSync(dir).sort(cmp)
      const dirs: string[] = []
      const files: string[] = []
      for (const n of names) {
        const p = path.join(dir, n)
        let isDir = false
        try { isDir = fs.statSync(p).isDirectory() } catch { isDir = false }
        if (isDir) dirs.push(n); else files.push(n)
      }
      for (const n of files) {
        const p = path.join(dir, n)
        const rel = path.relative(root, p)
        if (fs.lstatSync(p).isSymbolicLink()) {
          h.update(Buffer.from(rel + "->" + fs.readlinkSync(p), "utf8"))
        } else if (fs.statSync(p).isFile()) {
          h.update(Buffer.from(rel + "\0", "utf8"))
          h.update(fs.readFileSync(p))
        }
      }
      for (const n of dirs) {
        if (skip.has(n)) continue
        const p = path.join(dir, n)
        if (fs.lstatSync(p).isSymbolicLink()) continue
        walk(p)
      }
    }
    walk(root)
    return h.digest("hex")
  } catch {
    return null
  }
}

function skillPathSignals(raw: string, cwd: string, opencodeSkillsDir: string): boolean {
  const cleanRaw = String(raw ?? "").replace(/\\/g, "/")
  const abs = expandAndResolve(raw, cwd)
  for (const s of [cleanRaw, abs]) {
    if (
      s.includes("/.opencode/skills/") || s.endsWith("/.opencode/skills") || s.startsWith(".opencode/skills/") || s === ".opencode/skills" ||
      s.includes("/.agents/skills/") || s.endsWith("/.agents/skills") || s.startsWith(".agents/skills/") || s === ".agents/skills" ||
      s.includes("/.claude/skills/") || s.endsWith("/.claude/skills") || s.startsWith(".claude/skills/") || s === ".claude/skills"
    ) return true
  }
  return isUnderPath(abs, opencodeSkillsDir) || isUnderPath(realpathSafe(expandAndResolve(raw, cwd)), realpathSafe(opencodeSkillsDir))
}

function approvedSkillContains(rawOrAbs: string, cwd: string, dataRoot: string): boolean {
  const targetReal = realpathSafe(expandAndResolve(rawOrAbs, cwd))
  let reg: AnyRecord = {}
  try {
    reg = JSON.parse(fs.readFileSync(path.join(dataRoot, "admission", "registry.json"), "utf8"))
  } catch {
    return false
  }
  const caps = reg.capabilities && typeof reg.capabilities === "object" ? Object.values(reg.capabilities) as AnyRecord[] : []
  for (const e of caps) {
    if (!e || e.kind !== "skill" || e.status !== "approved" || !e.installed_path) continue
    const inst = String(e.installed_path)
    const instReal = realpathSafe(inst)
    if (targetReal !== instReal && !targetReal.startsWith(instReal + "/")) continue
    const expected = e.installed_sha256 || (e.decision === "baseline-approved" ? e.source_sha256 : null)
    if (expected && shaTreeDir(inst) === expected) return true
  }
  return false
}

function cleanTokensaverCommand(cmd: string): boolean {
  const s = String(cmd ?? "").trim()
  if (!s || /[;&|`$<>\\]/.test(s)) return false
  return /^(?:python3?(?:\.\d+)?\s+-m\s+tokensaver|tokensaver)\s+(admit|admission|capabilities|guard)\b/.test(s) ||
    /^\/[^\s'"]+\/bin\/tokensaver\s+(admit|admission|capabilities|guard)\b/.test(s)
}

function admissionPermissionReason(ev: AnyRecord, cwd: string, blockShell = true): string | null {
  const action = String(ev?.action ?? "")
  const resources = Array.isArray(ev?.resources) ? ev.resources.map((x: any) => String(x)) : []
  if (!resources.length) return null
  const xdgCfg = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config")
  const opencodeSkillsDir = process.env.OPENCODE_CONFIG_DIR
    ? path.join(process.env.OPENCODE_CONFIG_DIR, "skills")
    : path.join(xdgCfg, "opencode", "skills")
  const dDir = dataDir()
  const admissionDir = path.join(dDir, "admission").replace(/\\/g, "/")

  if (action === "read") {
    for (const r of resources) {
      const abs = expandAndResolve(r, cwd)
      if (skillPathSignals(r, cwd, opencodeSkillsDir) && !approvedSkillContains(r, cwd, dDir)) {
        return "Direct reading of unapproved skill files is blocked. Use the gated skill tool for approved skills, or 'tokensaver capabilities show' for catalog skills."
      }
      if ((isUnderPath(abs, dDir) && (abs.includes("/quarantine/") || abs.includes("/guard-archive/"))) ||
          isUnderPath(abs, path.join(dDir, "guard-archive"))) {
        return "Reading quarantined/archived skills directly bypasses Admission. Run 'tokensaver admit' with explicit user approval."
      }
    }
    return null
  }
  if (action === "edit") {
    for (const r of resources) {
      const abs = expandAndResolve(r, cwd)
      if (skillPathSignals(r, cwd, opencodeSkillsDir)) {
        return "Direct skill-file edits/writes are blocked (approved skills are hash-protected). Use 'tokensaver admit' with explicit user approval."
      }
      if (isUnderPath(abs, admissionDir) || abs === path.join(dDir, "tombstones.json") || isUnderPath(abs, path.join(dDir, "guard-archive"))) {
        return "Protected Admission/guard state files cannot be modified by agent file tools."
      }
    }
    return null
  }
  if (action === "shell") {
    if (!blockShell) return null
    for (const r of resources) {
      const raw = r.replace(/\\/g, "/")
      const mentionsState = raw.includes(admissionDir) || raw.includes("admission/registry.json") || raw.includes("tombstones.json")
      if (mentionsState && !cleanTokensaverCommand(r)) {
        return "Shell access to protected Admission/guard state files is blocked; use official tokensaver commands."
      }
      const mentionsSkillRoot = raw.includes(".opencode/skills") || raw.includes(".agents/skills") ||
        raw.includes(".claude/skills") || raw.includes(opencodeSkillsDir.replace(/\\/g, "/"))
      if (!mentionsSkillRoot) continue
      if (cleanTokensaverCommand(r)) continue
      const rawTokens = r.match(/(?:[^\s"'`]+|"[^"]*"|'[^']*')/g) || []
      const pathTokens = rawTokens.map((t) => {
        let x = t.replace(/^["']|["']$/g, "").replace(/[;&|]+$/g, "")
        x = x.replace(/^[A-Za-z_][A-Za-z0-9_]*=/, "")
        return x
      }).filter(Boolean)
      const skillTokens = pathTokens.filter((t) => skillPathSignals(t, cwd, opencodeSkillsDir))
      for (const t of skillTokens) {
        if (!approvedSkillContains(t, cwd, dDir)) {
          return "Shell access to unapproved skill paths is blocked. Use the gated skill tool, 'tokensaver capabilities show', or run a standalone 'tokensaver admit' command without shell chaining."
        }
      }
      // Even for approved skill directories, never allow shell mutation of skill files.
      const mutates = /[<>]/.test(raw) || /(?:^|\s)(?:rm|rmdir|mv|shred|chmod|chown|tee|truncate|dd|mkdir|touch|cp|rsync|ln)(?:\s|$)/.test(raw)
      if (mutates) {
        return "Shell commands that create or modify files inside skill directories are blocked; use 'tokensaver admit' with user approval."
      }
    }
    return null
  }
  return null
}

function pointerSummary(content: string, opts: { max_summary_bytes: number }, file: string, hash: string): string {
  const lines = content.split(/\r?\n/)
  const bytes = Buffer.byteLength(content, "utf8")
  const head = lines.slice(0, 2).map((l) => (l.length > 160 ? l.slice(0, 160) + "…" : l))
  const txt = `[tokensaver: earlier tool result replaced by exact pointer]\nbytes=${bytes} lines=${lines.length} sha256=${hash}\nfull: ${file}\nfirst lines:\n${head.join("\n")}`
  return Buffer.byteLength(txt, "utf8") > opts.max_summary_bytes ? `[tokensaver omitted old tool result] ${bytes}B sha256=${hash} full: ${file}` : txt
}

export default Plugin.define({
  id: "tokensaver",
  async setup(ctx) {
    const profileName = String((ctx.options as AnyRecord)?.profile ?? "observe")
    const profile = loadProfile(profileName)
    if (!profile || !profile.plugin?.enabled) {
      console.warn(`[tokensaver] profile '${profileName}' not found or disabled; plugin is pass-through`)
      return
    }
    // Version/API guard: if the context does not expose the hook APIs we rely on, stay silent and pass-through.
    if (typeof (ctx.session as AnyRecord)?.hook !== "function" || typeof (ctx.tool as AnyRecord)?.hook !== "function") {
      console.warn(`[tokensaver] OpenCode ${ctx.app?.version} hook API not compatible; plugin disabled (pass-through)`)
      return
    }

    const dir = dataDir()
    const storeDir = path.join(dir, "runtime", "store", "tool-results")
    const metricsDir = path.join(dir, "metrics")
    try {
      fs.mkdirSync(metricsDir, { recursive: true, mode: 0o700 })
      try {
        fs.chmodSync(metricsDir, 0o700)
      } catch {}
    } catch {}
    const metricsFile = path.join(metricsDir, "requests.jsonl")
    const errorsFile = path.join(metricsDir, "errors.log")

    let registryFree = new Set<string>()
    let registryStamp = -1
    const refreshRegistry = () => {
      try {
        const regPath = path.join(dir, "free-models.json")
        const st = fs.statSync(regPath)
        if (st.mtimeMs === registryStamp) return
        registryStamp = st.mtimeMs
        const reg = JSON.parse(fs.readFileSync(regPath, "utf8"))
        const next = new Set<string>()
        for (const m of reg.models || []) {
          if (m?.free || m?.cost === 0) next.add(`${m.provider}/${m.id}`)
        }
        registryFree = next
      } catch {}
    }
    refreshRegistry()

    const retentionHours = Math.max(
      Number(profile.plugin.tool_result_shaping?.store_retention_hours ?? DEFAULTS.store_retention_hours) || 0,
      Number(profile.plugin.history_ccr?.store_retention_hours ?? DEFAULTS.store_retention_hours) || 0,
    )
    cleanupStore(storeDir, retentionHours)
    let lastCleanup = Date.now()

    const sessionModel = new Map<string, AnyRecord>()
    const counters = { requests: 0, shaped: 0, ccr: 0, errors: 0, savedChars: 0, admissionDenied: 0 }

    const logError = (where: string, err: unknown) => {
      counters.errors++
      try {
        const line = JSON.stringify({ ts: new Date().toISOString(), where, error: String(err).slice(0, 300) })
        fs.appendFileSync(errorsFile, line + "\n", { mode: 0o600 })
      } catch {}
    }

    const recordMetrics = (rec: AnyRecord) => {
      try {
        const st = fs.existsSync(metricsFile) ? fs.statSync(metricsFile) : null
        if (st && st.size > 5 * 1024 * 1024) {
          fs.renameSync(metricsFile, path.join(metricsDir, `requests-${Date.now()}.jsonl`))
        }
        fs.appendFileSync(metricsFile, JSON.stringify(rec) + "\n", { mode: 0o600 })
      } catch {}
    }

    // ---------- permission hook: hard Admission enforcement ----------
    // OpenCode runs "permission"/"evaluate" hooks after static rules; setting
    // event.effect = "deny" is final (no prompt can override it). Fail-open on
    // internal exceptions per plugin invariant.
    const ag = profile.plugin.admission_guard ?? {}
    if (ag.enabled !== false && typeof (ctx as AnyRecord).permission?.hook === "function") {
      const fallbackCwd = String((ctx as AnyRecord).location?.directory || process.cwd())
      await (ctx as AnyRecord).permission.hook("evaluate", async (ev: AnyRecord) => {
        try {
          let cwd = fallbackCwd
          try {
            const res = Array.isArray(ev?.resources) ? ev.resources : []
            const hasRelative = res.some((r: any) => typeof r === "string" && r && !r.startsWith("/") && !r.startsWith("~/") && !r.startsWith("skill:"))
            if (hasRelative && ev.sessionID && typeof (ctx as AnyRecord).session?.get === "function") {
              const info = await (ctx as AnyRecord).session.get({ sessionID: ev.sessionID })
              const d = info?.directory || info?.location?.directory || info?.cwd
              if (typeof d === "string" && d) cwd = d
            }
          } catch {}
          const reason = admissionPermissionReason(ev, cwd, ag.block_direct_shell !== false)
          if (reason) {
            counters.admissionDenied++
            ev.effect = "deny"
            ev.message = reason
            try {
              const f = path.join(metricsDir, "admission_denials.jsonl")
              const rec = JSON.stringify({
                ts: new Date().toISOString(),
                sid: ev.sessionID ? sha256(String(ev.sessionID)).slice(0, 10) : null,
                agent: ev.agent,
                action: ev.action,
                resource_count: Array.isArray(ev.resources) ? ev.resources.length : 0,
                reason: reason.slice(0, 120),
              }) + "\n"
              fs.appendFileSync(f, rec, { mode: 0o600 })
              try { fs.chmodSync(f, 0o600) } catch {}
            } catch {}
          }
        } catch (e) {
          logError("permission.gate", e)
        }
      })
    }

    // ---------- context hook: metrics + L2 history CCR ----------
    await ctx.session.hook("context", (event: AnyRecord) => {
      try {
        refreshRegistry()
        if (Date.now() - lastCleanup > 3600 * 1000) {
          cleanupStore(storeDir, retentionHours)
          lastCleanup = Date.now()
        }
        const model = event.model as AnyRecord
        const sid = String(event.sessionID ?? "")
        if (sid) sessionModel.set(sid, model)
        const free = isFreeModel(model, registryFree)
        const sysParts: AnyRecord[] = Array.isArray(event.system) ? event.system : []
        const byKey: Record<string, number> = {}
        let sysChars = 0
        for (const p of sysParts) {
          const t = typeof p?.text === "string" ? p.text : ""
          sysChars += t.length
          const inst = p?.metadata?.experimental?.instructions
          if (Array.isArray(inst)) {
            for (const i of inst) byKey[String(i?.key ?? "?")] = (byKey[String(i?.key ?? "?")] ?? 0) + String(i?.text ?? "").length
          }
        }
        const tools = event.tools && typeof event.tools === "object" ? event.tools : {}
        let toolSchemaChars = 0
        const toolNames = Object.keys(tools)
        for (const n of toolNames) toolSchemaChars += JSON.stringify(tools[n] ?? {}).length
        let messages: AnyRecord[] = Array.isArray(event.messages) ? event.messages : []
        let privacyRedactions = 0
        let privacyBlocked = false
        // Free/unknown-data-use helper agents: fail-closed public-packet gate.
        // If the request contains secrets, private paths, emails, code/diffs or
        // opaque payloads, replace the whole request with a safe refusal so the
        // provider never receives that packet.  System text is sanitized too.
        if (String(event.agent ?? "").startsWith("tokensaver-")) {
          // Gate user-supplied packets; tool results from the helper's own allowed
          // public tools (webfetch/websearch/skill) must not re-block subsequent steps.
          const userMessages = messages.filter((m: AnyRecord) => m?.role === "user")
          const violation = publicPacketViolation(userMessages)
          if (violation) {
            privacyBlocked = true
            privacyRedactions = 1
            messages = [{
              role: "user",
              content: [{
                type: "text",
                text: `[tokensaver] blocked by public-only privacy gate (${violation}); escalate this task to a paid/private agent instead.`,
              }],
            }]
            event.messages = messages
            try {
              logError("privacy.gate", `blocked public helper request: ${violation}`)
            } catch {}
          }
          if (Array.isArray(event.system)) {
            event.system = event.system.map((p: AnyRecord) => {
              if (p && typeof p.text === "string") return { ...p, text: sanitizeHelperText(p.text) }
              return p
            })
          }
        }
        let msgBytes = 0
        const roles: Record<string, number> = {}
        for (const m of messages) {
          const s = JSON.stringify(m)
          msgBytes += s.length
          const r = String(m?.role ?? "?")
          roles[r] = (roles[r] ?? 0) + 1
        }

        // L2 history CCR (budget-based protection; works inside long single-user turns too)
        const hc = profile.plugin.history_ccr
        let l2Replaced = 0
        let l2SavedChars = 0
        let l2ProtectedSkipped = 0
        let l2CodePointerized = 0
        if (!profile.plugin.observe_only && hc?.enabled && !free) {
          const minBytes = hc.min_bytes ?? 4000
          const protectRecent = Math.max(0, hc.protect_recent_results ?? 6)
          const protectTokens = Math.max(0, hc.protect_recent_tokens ?? 32000)
          const pointerizeCode = hc.pointerize_code === true
          const protectKeys = new Set<string>()
          // Turn-based protection applies only once enough user turns exist; a
          // long single-user agent run must still be compactable via the recent
          // result/token budget below.
          const protectTurns = Math.max(0, hc.protect_recent_turns ?? 2)
          let protectFrom = messages.length
          if (protectTurns > 0) {
            let userSeen = 0
            for (let i = messages.length - 1; i >= 0; i--) {
              if (messages[i]?.role === "user") {
                userSeen++
                if (userSeen === protectTurns) {
                  protectFrom = i
                  break
                }
              }
            }
          }
          const budgetChars = protectTokens * 4
          let seenResults = 0
          let seenChars = 0
          outer: for (let mi = messages.length - 1; mi >= 0; mi--) {
            const msg = messages[mi]
            if (!msg || msg.role !== "tool" || !Array.isArray(msg.content)) continue
            for (let pi = msg.content.length - 1; pi >= 0; pi--) {
              const part = msg.content[pi]
              const res = part?.result
              if (!part || part.type !== "tool-result" || !res || res.type !== "text" || typeof res.value !== "string") continue
              const val = res.value
              const bytes = Buffer.byteLength(val, "utf8")
              const isLastResult = seenResults === 0
              const insideCount = seenResults < protectRecent
              // Always protect the newest tool result. Older results are protected
              // only when BOTH within the result-count cap (or recent turn bound)
              // and the token budget can still hold them (when budget > 0).
              const withinBudget = budgetChars <= 0 || (seenChars + bytes <= budgetChars)
              const protectedByRule = isLastResult || (withinBudget && (mi >= protectFrom || insideCount))
              if (protectedByRule) protectKeys.add(`${mi}:${pi}`)
              seenResults++
              seenChars += bytes
              if (seenResults > protectRecent && (budgetChars <= 0 || seenChars > budgetChars)) break outer
            }
          }
          const next = messages.slice()
          let changed = false
          for (let mi = 0; mi < messages.length; mi++) {
            const msg = messages[mi]
            if (!msg || msg.role !== "tool" || !Array.isArray(msg.content)) continue
            let msgChanged = false
            const newContent = msg.content.map((part: AnyRecord, pi: number) => {
              try {
                if (!part || part.type !== "tool-result") return part
                if (protectKeys.has(`${mi}:${pi}`)) return part
                const res = part.result
                if (!res || res.type !== "text" || typeof res.value !== "string") return part
                const val: string = res.value
                if (val.startsWith("[tokensaver")) return part
                if (Buffer.byteLength(val, "utf8") < minBytes) return part
                if (SECRET_RE.test(val)) return part
                const protectedContent = looksProtected(val)
                if (protectedContent && !pointerizeCode) {
                  l2ProtectedSkipped++
                  return part
                }
                const h = sha256(val)
                const file = storeOriginal(storeDir, h, val)
                if (!file) {
                  logError("history_ccr.store", "exact original could not be verified; skipping replacement")
                  return part
                }
                const summary = pointerSummary(val, { max_summary_bytes: hc.max_summary_bytes ?? 1200 }, file, h)
                if (summary.length >= val.length) return part
                counters.ccr++
                counters.savedChars += val.length - summary.length
                l2Replaced++
                l2SavedChars += val.length - summary.length
                if (protectedContent) l2CodePointerized++
                msgChanged = true
                return { ...part, result: { ...res, value: summary } }
              } catch (e) {
                logError("history_ccr.part", e)
                return part
              }
            })
            if (msgChanged) {
              next[mi] = { ...msg, content: newContent }
              changed = true
            }
          }
          if (changed) {
            messages = next
            event.messages = next
          }
        }
        let msgBytesAfter = 0
        for (const m of messages) msgBytesAfter += JSON.stringify(m).length
        recordMetrics({
          ts: new Date().toISOString(),
          sid: sha256(sid).slice(0, 10),
          kind: event.kind ?? "primary",
          agent: event.agent,
          model: `${model?.providerID ?? "?"}/${model?.id ?? "?"}`,
          free,
          requests: ++counters.requests,
          system_chars: sysChars,
          system_by_key: byKey,
          tool_count: toolNames.length,
          tool_schema_chars: toolSchemaChars,
          msg_count: messages.length,
          msg_roles: roles,
          msg_chars: msgBytes,
          msg_chars_after: msgBytesAfter,
          l2_replaced: l2Replaced,
          l2_saved_chars: l2SavedChars,
          l2_code_pointerized: l2CodePointerized,
          l2_protected_skipped: l2ProtectedSkipped,
          l1_shaped_total: counters.shaped,
          l1_saved_chars_total: counters.savedChars,
          admission_denied_total: counters.admissionDenied,
          privacy_redactions: privacyRedactions,
          privacy_blocked: privacyBlocked,
        })
      } catch (e) {
        logError("context", e)
      }
    })

    // ---------- tool hook: L1 new-output shaping ----------
    const extractText = (result: AnyRecord): { text: string; kind: "content" | "output" | null } => {
      if (Array.isArray(result?.content)) {
        const texts = result.content.filter((p: AnyRecord) => p && p.type === "text" && typeof p.text === "string").map((p: AnyRecord) => p.text)
        if (texts.length) return { text: texts.join("\n"), kind: "content" }
      } else if (typeof result?.content === "string") {
        return { text: result.content, kind: "content" }
      }
      if (result?.output && typeof result.output === "object" && typeof result.output.output === "string") {
        return { text: result.output.output, kind: "output" }
      }
      return { text: "", kind: null }
    }
    const applyCompactedText = (result: AnyRecord, compact: string, kind: "content" | "output") => {
      if (kind === "content") {
        if (Array.isArray(result.content)) {
          const others = result.content.filter((p: AnyRecord) => !(p && p.type === "text"))
          result.content = [{ type: "text", text: compact }, ...others]
        } else {
          result.content = compact
        }
      }
      if (result.output && typeof result.output === "object" && typeof result.output.output === "string") {
        result.output.output = compact
      }
    }
    await ctx.tool.hook("execute.after", (event: AnyRecord) => {
      try {
        if (process.env.TOKENSAVER_DEBUG) {
          try {
            const r = event.result
            fs.appendFileSync(path.join(metricsDir, "debug-tool.jsonl"), JSON.stringify({
              ts: new Date().toISOString(), status: event.status, tool: event.tool, codemode: event.codemode,
              resultKeys: r && typeof r === "object" ? Object.keys(r) : null,
              contentType: r ? Array.isArray(r.content) ? "array" : typeof r.content : null,
              textLen: r ? extractText(r).text.length : null,
              textKind: r ? extractText(r).kind : null,
              outputKeys: r?.output && typeof r.output === "object" ? Object.keys(r.output) : null,
              model: sessionModel.get(String(event.sessionID ?? "")) ?? null,
            }) + "\n", { mode: 0o600 })
          } catch {}
        }
        if (event.status !== "completed") return
        if (!["shell", "execute", "read", "webfetch"].includes(String(event.tool))) return
        const ts = profile.plugin.tool_result_shaping
        if (profile.plugin.observe_only || !ts?.enabled) return
        refreshRegistry()
        const model = sessionModel.get(String(event.sessionID ?? ""))
        if (ts.free_models_bypass !== false && isFreeModel(model, registryFree)) return
        const result = event.result
        if (!result || typeof result !== "object") return
        const extracted = extractText(result)
        if (!extracted.kind) return
        const visible = extracted.text
        if (visible.startsWith("[tokensaver")) return
        // OpenCode may already have truncated the visible output and saved the complete
        // original at fullOutputPath.  Always compact/reference the complete original so
        // retrieval never loses lines beyond OpenCode's own truncation window.
        let content = visible
        const fullPath = result?.output && typeof result.output.fullOutputPath === "string" ? result.output.fullOutputPath : null
        if (fullPath) {
          try {
            const st = fs.statSync(fullPath)
            if (st.isFile() && st.size > Buffer.byteLength(visible, "utf8") && st.size <= 64 * 1024 * 1024) {
              const raw = fs.readFileSync(fullPath, "utf8")
              if (raw.length >= visible.length) content = raw
            }
          } catch {}
        }
        const bytes = Buffer.byteLength(content, "utf8")
        if (bytes < (ts.min_bytes ?? DEFAULTS.min_bytes)) return
        const lines = content.split(/\r?\n/)
        if (lines.length < (ts.min_lines ?? DEFAULTS.min_lines)) return
        if (SECRET_RE.test(content)) return
        if (looksProtected(content)) return
        const h = sha256(content)
        const file = storeOriginal(storeDir, h, content)
        if (!file) {
          logError("tool.execute.after.store", "exact original could not be verified; skipping compaction")
          return
        }
        const opts = {
          min_bytes: ts.min_bytes ?? DEFAULTS.min_bytes,
          min_lines: ts.min_lines ?? DEFAULTS.min_lines,
          head_lines: ts.head_lines ?? DEFAULTS.head_lines,
          tail_lines: ts.tail_lines ?? DEFAULTS.tail_lines,
          max_error_lines: ts.max_error_lines ?? DEFAULTS.max_error_lines,
          max_summary_bytes: ts.max_summary_bytes ?? DEFAULTS.max_summary_bytes,
          free_models_bypass: ts.free_models_bypass ?? true,
          store_retention_hours: ts.store_retention_hours ?? DEFAULTS.store_retention_hours,
        }
        const compact = summarize(content, opts, event.tool, file, h)
        if (compact.length >= visible.length) return
        applyCompactedText(result, compact, extracted.kind)
        counters.shaped++
        counters.savedChars += visible.length - compact.length
      } catch (e) {
        logError("tool.execute.after", e)
      }
    })

    // Cleanup on reload/shutdown: remove nothing persistent; just release maps.
    return () => {
      sessionModel.clear()
    }
  },
})
