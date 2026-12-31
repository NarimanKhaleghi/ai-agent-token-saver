#!/usr/bin/env bun
/**
 * Deterministic long-turn L2 benchmark (real plugin code, real filesystem store).
 *
 * Measures mechanism safety and context reduction on a failing-session-shaped
 * workload (9 user turns, 32 large code read results of ~160 KB each, plus shell
 * outputs). It is NOT a paid-model task-quality A/B: it verifies byte-exact
 * retrieval of every replaced original, recency protection and byte-identical
 * repeat output (prompt-cache stability), and reports exact context deltas.
 */
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import crypto from "node:crypto"

const root = path.resolve(import.meta.dir, "..")
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ts-long-turn-bench-"))
process.env.TOKENSAVER_DATA_DIR = tmp

function sha256(s: string | Buffer): string {
  return crypto.createHash("sha256").update(s).digest("hex")
}

const baseProfile = JSON.parse(fs.readFileSync(path.join(root, "profiles", "balanced.json"), "utf8"))
const scenarios = [
  { name: "baseline-observe", observe_only: true, pointerize_code: false },
  { name: "balanced-no-code-pointer", observe_only: false, pointerize_code: false },
  { name: "balanced-code-pointer", observe_only: false, pointerize_code: true },
]
for (const s of scenarios) {
  const p = JSON.parse(JSON.stringify(baseProfile))
  p.name = s.name
  p.plugin.observe_only = s.observe_only
  p.plugin.tool_result_shaping.enabled = false // isolate L2 history effect
  p.plugin.history_ccr.pointerize_code = s.pointerize_code
  fs.mkdirSync(path.join(tmp, "runtime", "profiles"), { recursive: true })
  fs.writeFileSync(path.join(tmp, "runtime", "profiles", `${s.name}.json`), JSON.stringify(p))
}

function makeCodeFile(fileIdx: number, lines: number): string {
  const out: string[] = []
  for (let i = 1; i <= lines; i++) {
    out.push(`${i}: export function compute_${fileIdx}_${i}(inputValue: number, factor: number): number { const intermediate = inputValue * factor + ${i}; return intermediate & 0x7fffffff } // fn_${fileIdx}_${i}`)
  }
  return out.join("\n")
}

// ~165 KB each (close to the 5.3M total read bytes of the failing session)
const codeOutputs: string[] = []
for (let f = 1; f <= 32; f++) {
  let txt = makeCodeFile(f, 1300)
  if (f === 3) txt = txt.replace("compute_3_600", 'CANARY_EARLY_7F3A9C = "CANARY-7F3A9C"; export function compute_3_600')
  if (f === 31) txt = txt.replace("compute_31_1250", 'CANARY_LATE_91B2 = "CANARY-91B2"; export function compute_31_1250')
  codeOutputs.push(txt)
}

// 9 user turns like the failing session; tool results spread across turns so turn-2 protection is stressed.
const messages: any[] = []
const expectedByCall: Record<string, string> = {}
let resultIdx = 0
for (let turn = 1; turn <= 9; turn++) {
  messages.push({ role: "user", content: [{ type: "text", text: `User task turn ${turn}: keep exact API semantics and canary behavior.` }] })
  const countThisTurn = turn === 9 ? 6 : 4
  for (let j = 0; j < countThisTurn && resultIdx < 32; j++) {
    const fi = resultIdx
    const cid = `call_read_${fi}`
    messages.push({ role: "assistant", content: [{ type: "tool-call", id: cid, name: "read", input: { filePath: `src/mod${fi}.ts` } }] })
    const val = codeOutputs[fi]
    expectedByCall[cid] = val
    messages.push({ role: "tool", content: [{ type: "tool-result", id: cid, name: "read", result: { type: "text", value: val } }] })
    resultIdx++
  }
}

const mod = await import(path.join(root, "plugin", "index.ts"))

function bytesOf(ms: any[]): number {
  return ms.reduce((acc, m) => acc + Buffer.byteLength(JSON.stringify(m), "utf8"), 0)
}

const results: any[] = []
try {
  for (const s of scenarios) {
    const hooks: Record<string, Function> = {}
    const ctx = {
      app: { version: "2.7.0" },
      options: { profile: s.name },
      session: { hook: (n: string, cb: Function) => { hooks["session:" + n] = cb } },
      tool: { hook: (n: string, cb: Function) => { hooks["tool:" + n] = cb } },
    }
    await (mod.default as any).setup(ctx)
    const ev: any = {
      sessionID: `ses_${s.name}`, agent: "build", kind: "primary",
      model: { providerID: "opencode-go", id: "deepseek-v4.1-flash" },
      system: [{ type: "text", text: "system prompt" }], messages: JSON.parse(JSON.stringify(messages)),
      tools: { read: { description: "r" } }, options: {},
    }
    hooks["session:context"](ev)
    const afterBytes = bytesOf(ev.messages)
    const beforeBytes = bytesOf(messages)
    const ev2: any = { ...ev, messages: JSON.parse(JSON.stringify(messages)) }
    hooks["session:context"](ev2)
    const deterministicRepeat = JSON.stringify(ev2.messages) === JSON.stringify(ev.messages)

    let pointerCount = 0
    let exactOk = true
    let recoverableText = ""
    for (const m of ev.messages) {
      if (m.role !== "tool") continue
      for (const part of m.content || []) {
        const v = part?.result?.value
        if (typeof v !== "string") continue
        recoverableText += "\n" + v
        const pm = v.match(/sha256=([0-9a-f]{64})\nfull: (\S+)/)
        if (pm) {
          pointerCount++
          const file = pm[2]
          if (!fs.existsSync(file) || sha256(fs.readFileSync(file)) !== pm[1]) exactOk = false
        }
      }
    }
    for (const cid of Object.keys(expectedByCall)) {
      // every original must be either present verbatim or pointerized to a verified file
      if (!recoverableText.includes(expectedByCall[cid].slice(0, 400))) {
        // verify by finding its sha256 among pointer files
        const want = sha256(expectedByCall[cid])
        const store = path.join(tmp, "runtime", "store", "tool-results", `${want}.txt`)
        if (!fs.existsSync(store) || sha256(fs.readFileSync(store)) !== want) exactOk = false
      }
    }
    const lastToolPart = (ms: any[]) => {
      for (let i = ms.length - 1; i >= 0; i--) {
        if (ms[i]?.role === "tool") return ms[i].content[0]?.result?.value
      }
      return null
    }
    const recentUntouched = lastToolPart(ev.messages) === lastToolPart(messages)
    const reductionPct = Math.round((1 - afterBytes / beforeBytes) * 1000) / 10
    results.push({
      scenario: s.name,
      before_bytes: beforeBytes,
      after_bytes: afterBytes,
      before_est_tokens: Math.round(beforeBytes / 4),
      after_est_tokens: Math.round(afterBytes / 4),
      reduction_pct: reductionPct,
      pointer_count: pointerCount,
      exact_retrieval_ok: exactOk,
      recent_last_result_untouched: recentUntouched,
      deterministic_repeat: deterministicRepeat,
      early_canary_in_context: recoverableText.includes("CANARY-7F3A9C"),
      early_canary_recoverable_from_pointer: (() => {
        const want = sha256(expectedByCall["call_read_2"])
        const st = path.join(tmp, "runtime", "store", "tool-results", `${want}.txt`)
        return fs.existsSync(st) && fs.readFileSync(st, "utf8").includes("CANARY-7F3A9C")
      })(),
    })
  }
} finally {
  fs.rmSync(tmp, { recursive: true, force: true })
}

const newRow = results.find((r) => r.scenario === "balanced-code-pointer")
const gates = {
  exact_retrieval_all: results.every((r) => r.exact_retrieval_ok),
  recent_protected: newRow.recent_last_result_untouched,
  deterministic_repeat: newRow.deterministic_repeat,
  reduction_at_least_80pct: newRow.reduction_pct >= 80,
}
const pass = Object.values(gates).every(Boolean)
console.log(JSON.stringify({ benchmark: "long_agent_turn_deterministic", kind: "mechanism_not_model_ab", pass, gates, results }, null, 2))
process.exit(pass ? 0 : 1)
