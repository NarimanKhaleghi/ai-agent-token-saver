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
      protect_recent_turns: number
      min_bytes: number
      max_summary_bytes: number
      store_retention_hours: number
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

const SECRET_RE = /(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._\-]{16,}|xox[abpr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_\-]{20,})/
const ERROR_RE = /(?:\berror\b|\bfail(?:ed|ure|ing|s)?\b|\bexception\b|traceback|assert(?:ion)?|\bpanic\b|\bfatal\b|\bERR(?:OR)?\b|\b(?:4|5)\d{2}\b|not ok|✗|×|FAIL|Error:|E\d{2,}|TS\d{4,}|exit code|Exit code|segmentation|expected|received)/i
const CODE_RE = /^(?:\s*(?:def |class |func |import |from |const |let |var |function |export |package |return |#include|using |interface |type |async |await |if\s*\(|for\s*\(|while\s*\(|case |switch |try\s*\{|catch\s*\())/

function dataDir(): string {
  if (process.env.TOKENSAVER_DATA_DIR) return process.env.TOKENSAVER_DATA_DIR
  const xdg = process.env.XDG_DATA_HOME || path.join(os.homedir(), ".local", "share")
  return path.join(xdg, "opencode-tokensaver")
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
  if (prov === "free-oc") return true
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
  const lines = content.split(/\r?\n/)
  const sample = lines.slice(0, 200)
  let code = 0
  let nonEmpty = 0
  for (const l of sample) {
    if (!l.trim()) continue
    nonEmpty++
    if (CODE_RE.test(l)) code++
  }
  return nonEmpty >= 10 && code / nonEmpty > 0.6
}

function ensureStore(storeDir: string): void {
  try {
    fs.mkdirSync(storeDir, { recursive: true, mode: 0o700 })
    try {
      fs.chmodSync(storeDir, 0o700)
    } catch {}
  } catch {}
}

function storeOriginal(storeDir: string, hash: string, content: string): string {
  ensureStore(storeDir)
  const file = path.join(storeDir, `${hash}.txt`)
  try {
    if (!fs.existsSync(file)) {
      fs.writeFileSync(file, content, { mode: 0o600 })
      try {
        fs.chmodSync(file, 0o600)
      } catch {}
    }
  } catch {}
  return file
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
    try {
      const reg = JSON.parse(fs.readFileSync(path.join(dir, "free-models.json"), "utf8"))
      for (const m of reg.models || []) {
        if (m?.free) registryFree.add(`${m.provider}/${m.id}`)
      }
    } catch {}

    const sessionModel = new Map<string, AnyRecord>()
    const counters = { requests: 0, shaped: 0, ccr: 0, errors: 0, savedChars: 0 }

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

    // ---------- context hook: metrics + L2 history CCR ----------
    await ctx.session.hook("context", (event: AnyRecord) => {
      try {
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
        const messages: AnyRecord[] = Array.isArray(event.messages) ? event.messages : []
        let msgBytes = 0
        const roles: Record<string, number> = {}
        for (const m of messages) {
          const s = JSON.stringify(m)
          msgBytes += s.length
          const r = String(m?.role ?? "?")
          roles[r] = (roles[r] ?? 0) + 1
        }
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
        })

        // L2 history CCR
        const hc = profile.plugin.history_ccr
        if (profile.plugin.observe_only || !hc?.enabled || free) return
        const minBytes = hc.min_bytes ?? 4000
        const protectTurns = hc.protect_recent_turns ?? 2
        let userSeen = 0
        let protectFrom = messages.length
        if (protectTurns > 0) {
          for (let i = messages.length - 1; i >= 0; i--) {
            if (messages[i]?.role === "user") {
              userSeen++
              if (userSeen === protectTurns) {
                protectFrom = i
                break
              }
            }
          }
          if (userSeen < protectTurns) protectFrom = 0
        }
        const next = messages.slice()
        let changed = false
        for (let mi = 0; mi < protectFrom; mi++) {
          const msg = messages[mi]
          if (!msg || msg.role !== "tool" || !Array.isArray(msg.content)) continue
          let msgChanged = false
          const newContent = msg.content.map((part: AnyRecord) => {
            try {
              if (!part || part.type !== "tool-result") return part
              const res = part.result
              if (!res || res.type !== "text" || typeof res.value !== "string") return part
              const val: string = res.value
              if (val.startsWith("[tokensaver")) return part
              if (Buffer.byteLength(val, "utf8") < minBytes) return part
              if (SECRET_RE.test(val) || looksProtected(val)) return part
              const h = sha256(val)
              const file = storeOriginal(storeDir, h, val)
              const summary = pointerSummary(val, { max_summary_bytes: hc.max_summary_bytes ?? 1200 }, file, h)
              if (summary.length >= val.length) return part
              counters.ccr++
              counters.savedChars += val.length - summary.length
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
        if (changed) event.messages = next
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
        if (event.tool !== "shell" && event.tool !== "execute") return
        const ts = profile.plugin.tool_result_shaping
        if (profile.plugin.observe_only || !ts?.enabled) return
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
