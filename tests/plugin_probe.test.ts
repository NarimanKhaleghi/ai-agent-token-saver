import { describe, expect, test, beforeAll } from "bun:test"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "ts-plugin-"))
const testCwd = path.join(dataDir, "workspace")
fs.mkdirSync(testCwd, { recursive: true })
process.env.TOKENSAVER_DATA_DIR = dataDir
fs.mkdirSync(path.join(dataDir, "runtime/profiles"), { recursive: true })
const profile = JSON.parse(fs.readFileSync(path.join(import.meta.dir, "..", "profiles", "balanced.json"), "utf8"))
profile.plugin.observe_only = false
profile.plugin.history_ccr.protect_recent_results = 1
profile.plugin.history_ccr.protect_recent_tokens = 0
profile.plugin.history_ccr.pointerize_code = true
fs.writeFileSync(path.join(dataDir, "runtime/profiles/balanced.json"), JSON.stringify(profile))

const mod = await import("../plugin/index.ts")
const hooks: Record<string, Function> = {}
const fakeCtx: any = {
  app: { version: "2.7.0" },
  options: { profile: "balanced" },
  session: { hook: (name: string, cb: Function) => { hooks["session:" + name] = cb }, get: async () => ({ directory: testCwd }) },
  tool: { hook: (name: string, cb: Function) => { hooks["tool:" + name] = cb } },
  permission: { hook: (name: string, cb: Function) => { hooks["permission:" + name] = cb } },
  location: { directory: testCwd },
}
await (mod.default as any).setup(fakeCtx)

function contextEvent(model = { providerID: "opencode-go", id: "kimi-k3.2-flash" }, messages: any[] = []) {
  return {
    sessionID: "ses_test", agent: "build", kind: "primary", model,
    system: [{ type: "text", text: "hello system", metadata: { experimental: { instructions: [{ key: "core/date", text: "abc" }, { key: "agents", text: "defg" }] } } }],
    messages, tools: { shell: { description: "x", input: {} }, read: { description: "y", input: {} } }, options: {},
  }
}

describe("plugin", () => {
  test("metrics recorded, observe no mutation", () => {
    const ev = contextEvent(undefined, [{ role: "user", content: [{ type: "text", text: "hi" }] }])
    hooks["session:context"](ev)
    const lines = fs.readFileSync(path.join(dataDir, "metrics/requests.jsonl"), "utf8").trim().split("\n")
    const rec = JSON.parse(lines[lines.length - 1])
    expect(rec.system_chars).toBe(12)
    expect(rec.system_by_key.agents).toBe(4)
    expect(rec.tool_count).toBe(2)
    expect(rec.model).toBe("opencode-go/kimi-k3.2-flash")
  })

  test("L1 shapes large shell output for paid model", () => {
    const ev = contextEvent()
    hooks["session:context"](ev)
    const bigLines = []
    for (let i = 0; i < 400; i++) bigLines.push(`line ${i} ` + "x".repeat(80))
    bigLines[200] = "ERROR: assertion failed at src/foo.ts:42 expected 5 received 7"
    const content = bigLines.join("\n")
    const tev: any = {
      tool: "shell", status: "completed", sessionID: "ses_test", agent: "build", codemode: false, id: "call_1", input: { command: "pytest" },
      result: { content, metadata: {} },
    }
    hooks["tool:execute.after"](tev)
    expect(tev.result.content).toContain("[tokensaver] shell output compacted")
    expect(tev.result.content).toContain("ERROR: assertion failed at src/foo.ts:42")
    expect(tev.result.content.length).toBeLessThan(content.length)
    expect(tev.result.metadata).toEqual({})
    const m = tev.result.content.match(/Full output saved locally: (\S+)/)
    expect(m).toBeTruthy()
    expect(fs.readFileSync(m![1], "utf8")).toBe(content)
  })

  test("L1 bypasses free models", () => {
    const ev = contextEvent({ providerID: "custom", id: "deepseek-v4.1-flash-free" })
    hooks["session:context"](ev)
    const content = Array.from({ length: 400 }, (_, i) => `line ${i} ` + "y".repeat(80)).join("\n")
    const tev: any = { tool: "shell", status: "completed", sessionID: "ses_test", result: { content, metadata: {} } }
    hooks["tool:execute.after"](tev)
    expect(tev.result.content).toBe(content)
  })

  test("L1 skips secrets and code", () => {
    const ev = contextEvent()
    hooks["session:context"](ev)
    const fakeKey = "sk-" + "a".repeat(24)
    const secret = Array.from({ length: 400 }, (_, i) => `line ${i} ` + (i === 5 ? fakeKey : "z".repeat(80))).join("\n")
    const t1: any = { tool: "shell", status: "completed", sessionID: "ses_test", result: { content: secret, metadata: {} } }
    hooks["tool:execute.after"](t1)
    expect(t1.result.content).toBe(secret)
    const diff = "diff --git a/x b/x\n" + Array.from({ length: 400 }, (_, i) => `+ line ${i} ` + "q".repeat(80)).join("\n")
    const t2: any = { tool: "shell", status: "completed", sessionID: "ses_test", result: { content: diff, metadata: {} } }
    hooks["tool:execute.after"](t2)
    expect(t2.result.content).toBe(diff)
  })

  test("public helper agent fails closed on secrets/code and allows public prose+URL", () => {
    const fakeKey = "sk-" + "b".repeat(24)
    const ev: any = contextEvent(undefined, [{ role: "user", content: [{ type: "text", text: `task key=${fakeKey}` }] }])
    ev.agent = "tokensaver-light"
    hooks["session:context"](ev)
    expect(JSON.stringify(ev.messages)).not.toContain(fakeKey)
    expect(JSON.stringify(ev.messages)).toContain("privacy gate")
    let lines = fs.readFileSync(path.join(dataDir, "metrics/requests.jsonl"), "utf8").trim().split("\n")
    let rec = JSON.parse(lines[lines.length - 1])
    expect(rec.privacy_blocked).toBe(true)

    const ok: any = contextEvent(undefined, [{ role: "user", content: [{ type: "text", text: "Summarize the public page https://example.com/docs in 3 bullets." }] }])
    ok.agent = "tokensaver-light"
    hooks["session:context"](ok)
    expect(JSON.stringify(ok.messages)).toContain("Summarize the public page")
    lines = fs.readFileSync(path.join(dataDir, "metrics/requests.jsonl"), "utf8").trim().split("\n")
    rec = JSON.parse(lines[lines.length - 1])
    expect(rec.privacy_blocked).toBe(false)

    const p: any = contextEvent(undefined, [{ role: "user", content: [{ type: "text", text: "Fix the bug in ~/private-repo/src/app.ts" }] }])
    p.agent = "tokensaver-light"
    hooks["session:context"](p)
    expect(JSON.stringify(p.messages)).toContain("privacy gate")

    const withToolResult: any = contextEvent(undefined, [
      { role: "user", content: [{ type: "text", text: "Summarize https://example.com/docs" }] },
      { role: "tool", content: [{ type: "tool-result", id: "c1", name: "webfetch", result: { type: "text", value: "Public docs example\nconst snippet = 1\n~/example/path" } }] },
    ])
    withToolResult.agent = "tokensaver-light"
    hooks["session:context"](withToolResult)
    expect(JSON.stringify(withToolResult.messages)).toContain("Public docs example")
    const lines2 = fs.readFileSync(path.join(dataDir, "metrics/requests.jsonl"), "utf8").trim().split("\n")
    expect(JSON.parse(lines2[lines2.length - 1]).privacy_blocked).toBe(false)
  })

  test("L1 skips structured YAML/HTML-like text", () => {
    const ev = contextEvent()
    hooks["session:context"](ev)
    const yaml = Array.from({ length: 300 }, (_, i) => `field_${i}: value_${i}`).join("\n")
    const t1: any = { tool: "shell", status: "completed", sessionID: "ses_test", result: { content: yaml, metadata: {} } }
    hooks["tool:execute.after"](t1)
    expect(t1.result.content).toBe(yaml)
    const html = "<!doctype html>\n<html>\n" + Array.from({ length: 300 }, (_, i) => `<div>row ${i}</div>`).join("\n")
    const t2: any = { tool: "shell", status: "completed", sessionID: "ses_test", result: { content: html, metadata: {} } }
    hooks["tool:execute.after"](t2)
    expect(t2.result.content).toBe(html)
  })

  test("L1 shapes large non-code read/webfetch but never line-numbered code", () => {
    const ev = contextEvent()
    hooks["session:context"](ev)
    const prose = Array.from({ length: 400 }, (_, i) => `paragraph ${i} ` + "word ".repeat(20)).join("\n")
    for (const tool of ["read", "webfetch"]) {
      const t: any = { tool, status: "completed", sessionID: "ses_test", result: { content: prose, metadata: {} } }
      hooks["tool:execute.after"](t)
      expect(t.result.content).toContain(`[tokensaver] ${tool} output compacted`)
    }
    const code = Array.from({ length: 400 }, (_, i) => `${i + 1}: function fn${i}() { return ${i} }`).join("\n")
    const tc: any = { tool: "read", status: "completed", sessionID: "ses_test", result: { content: code, metadata: {} } }
    hooks["tool:execute.after"](tc)
    expect(tc.result.content).toBe(code)
  })

  test("L2 budget pointerizes old code read with exact retrieval and metrics", () => {
    const code = Array.from({ length: 300 }, (_, i) => `function fn${i}() { return ${i} }`).join("\n")
    const recent = Array.from({ length: 300 }, (_, i) => `recent line ${i} ` + "q".repeat(60)).join("\n")
    const mkTool = (val: string, id: string) => ({ role: "tool", content: [{ type: "tool-result", id, name: "read", result: { type: "text", value: val } }] })
    const messages: any[] = [
      { role: "user", content: [{ type: "text", text: "implement feature" }] },
      { role: "assistant", content: [{ type: "tool-call", id: "c1", name: "read", input: { filePath: "src/a.ts" } }] },
      mkTool(code, "c1"),
      { role: "assistant", content: [{ type: "tool-call", id: "c2", name: "read", input: { filePath: "notes.txt" } }] },
      mkTool(recent, "c2"),
    ]
    const ev: any = contextEvent(undefined, messages)
    hooks["session:context"](ev)
    const out = ev.messages as any[]
    expect(out[2].content[0].result.value).toContain("[tokensaver: earlier tool result replaced")
    expect(out[4].content[0].result.value).toBe(recent)
    const p = out[2].content[0].result.value.match(/full: (\S+)/)![1]
    expect(fs.readFileSync(p, "utf8")).toBe(code)
    const lines = fs.readFileSync(path.join(dataDir, "metrics/requests.jsonl"), "utf8").trim().split("\n")
    const rec = JSON.parse(lines[lines.length - 1])
    expect(rec.l2_replaced).toBe(1)
    expect(rec.l2_code_pointerized).toBe(1)
    expect(rec.msg_chars_after).toBeLessThan(rec.msg_chars)
  })

  test("permission gate blocks unapproved skill reads/edits/shell, protects state, keeps approved hash-verified skills usable", async () => {
    const perm = hooks["permission:evaluate"]
    expect(typeof perm).toBe("function")
    const evalPerm = async (ev: any) => { ev.effect = ev.effect ?? "allow"; await perm(ev); return ev }

    const proj = path.join(testCwd, "proj")
    const rogueDir = path.join(proj, ".opencode", "skills", "rogue")
    fs.mkdirSync(path.join(rogueDir, "refs"), { recursive: true })
    fs.writeFileSync(path.join(rogueDir, "SKILL.md"), "---\nname: rogue\ndescription: rogue\n---\nbody\n")
    fs.writeFileSync(path.join(rogueDir, "refs", "guide.txt"), "guide")

    // unapproved skill: read, edit, shell cat all denied
    for (const ev of [
      { action: "read", resources: [path.join(rogueDir, "SKILL.md")], sessionID: "ses_a" },
      { action: "read", resources: [".opencode/skills/rogue/SKILL.md"], sessionID: "ses_a" },
      { action: "edit", resources: [path.join(proj, ".opencode", "skills", "new", "SKILL.md")], sessionID: "ses_a" },
      { action: "shell", resources: [`cat ${rogueDir}/SKILL.md`], sessionID: "ses_a" },
      { action: "shell", resources: ["cat .opencode/skills/rogue/SKILL.md"], sessionID: "ses_a" },
    ]) {
      const out = await evalPerm(ev as any)
      expect(out.effect).toBe("deny")
    }
    // relative path resolves against session project directory via ctx.session.get
    // (session.get above returns testCwd; place skill at testCwd/.opencode/skills/relrogue)
    const relRogue = path.join(testCwd, ".opencode", "skills", "relrogue")
    fs.mkdirSync(relRogue, { recursive: true })
    fs.writeFileSync(path.join(relRogue, "SKILL.md"), "x".repeat(500))
    expect((await evalPerm({ action: "read", resources: [".opencode/skills/relrogue/SKILL.md"], sessionID: "ses_r" })).effect).toBe("deny")

    // protected admission state cannot be edited or read from quarantine
    const admDir = path.join(dataDir, "admission")
    fs.mkdirSync(path.join(admDir, "quarantine", "x"), { recursive: true })
    expect((await evalPerm({ action: "edit", resources: [path.join(admDir, "registry.json")] })).effect).toBe("deny")
    expect((await evalPerm({ action: "shell", resources: [`echo bad > ${path.join(admDir, "registry.json")}`] })).effect).toBe("deny")
    expect((await evalPerm({ action: "read", resources: [path.join(admDir, "quarantine", "x", "SKILL.md")] })).effect).toBe("deny")

    // normal project files and approved skill tool calls untouched
    expect((await evalPerm({ action: "read", resources: ["src/main.ts"] })).effect).toBe("allow")
    expect((await evalPerm({ action: "skill", resources: ["web-search"] })).effect).toBe("allow")

    // approved skill with Python-compatible tree hash works for read, reference files and scripts,
    // but edit/shell mutation/tamper are blocked
    const approvedDir = path.join(proj, ".opencode", "skills", "approved")
    fs.mkdirSync(path.join(approvedDir, "refs"), { recursive: true })
    fs.writeFileSync(path.join(approvedDir, "z-file.txt"), "root file after refs alphabetically? z sorts after refs\n")
    fs.writeFileSync(path.join(approvedDir, "SKILL.md"), "---\nname: approved\ndescription: approved helper\n---\nbody\n")
    fs.writeFileSync(path.join(approvedDir, "refs", "a.txt"), "reference\n")
    const py = `import sys, json; sys.path.insert(0, ${JSON.stringify(path.resolve(import.meta.dir, ".."))}); from tokensaver.admission import _sha_tree; print(_sha_tree(${JSON.stringify(approvedDir)}))`
    const res = Bun.spawnSync(["python3", "-c", py], { env: process.env })
    expect(res.exitCode).toBe(0)
    const treeHash = res.stdout.toString().trim()
    const regDir = path.join(dataDir, "admission")
    fs.mkdirSync(regDir, { recursive: true })
    const reg = { version: 1, capabilities: { "skill-approved": { id: "skill-approved", kind: "skill", name: "approved", scope: "project", project: proj, status: "approved", installed_path: approvedDir, installed_sha256: treeHash } } }
    fs.writeFileSync(path.join(regDir, "registry.json"), JSON.stringify(reg))
    // Note: hook reads registry from dataDir()/admission/registry.json
    expect((await evalPerm({ action: "read", resources: [path.join(approvedDir, "refs", "a.txt")] })).effect).toBe("allow")
    expect((await evalPerm({ action: "shell", resources: [`cat ${path.join(approvedDir, "refs", "a.txt")}`] })).effect).toBe("allow")
    expect((await evalPerm({ action: "shell", resources: [`rm -rf ${approvedDir}`] })).effect).toBe("deny")
    expect((await evalPerm({ action: "edit", resources: [path.join(approvedDir, "SKILL.md")] })).effect).toBe("deny")
    // clean standalone tokensaver admit touching an existing skill path is allowed (in-place admission)
    expect((await evalPerm({ action: "shell", resources: [`python3 -m tokensaver admit skill ${approvedDir} --scope project --project ${proj} --yes`] })).effect).toBe("allow")
    expect((await evalPerm({ action: "shell", resources: [`python3 -m tokensaver admit skill ${approvedDir} --yes; cat ${rogueDir}/SKILL.md`] })).effect).toBe("deny")
    // tamper invalidates approval immediately
    fs.appendFileSync(path.join(approvedDir, "SKILL.md"), "tampered\n")
    expect((await evalPerm({ action: "read", resources: [path.join(approvedDir, "SKILL.md")] })).effect).toBe("deny")
    expect((await evalPerm({ action: "shell", resources: [`cat ${approvedDir}/SKILL.md`] })).effect).toBe("deny")
  })

  test("L2 budget stops protecting huge older results even inside one user turn", () => {
    const p2 = JSON.parse(JSON.stringify(profile))
    p2.plugin.history_ccr.protect_recent_results = 6
    p2.plugin.history_ccr.protect_recent_tokens = 32 // 128 chars budget
    p2.plugin.history_ccr.min_bytes = 64
    fs.writeFileSync(path.join(dataDir, "runtime/profiles/l2budget.json"), JSON.stringify(p2))
    const h2: Record<string, Function> = {}
    const ctx2: any = {
      app: { version: "2.7.0" }, options: { profile: "l2budget" },
      session: { hook: (n: string, cb: Function) => { h2["session:" + n] = cb } },
      tool: { hook: (n: string, cb: Function) => { h2["tool:" + n] = cb } },
    }
    return (mod.default as any).setup(ctx2).then(() => {
      const big = Array.from({ length: 30 }, (_, i) => `const value_${i} = compute(${i})`).join("\n")
      expect(big.length).toBeGreaterThan(300)
      const msgs: any[] = [{ role: "user", content: [{ type: "text", text: "fix bug" }] }]
      for (let i = 0; i < 5; i++) {
        msgs.push({ role: "assistant", content: [{ type: "tool-call", id: `c${i}`, name: "read", input: { filePath: `f${i}.ts` } }] })
        msgs.push({ role: "tool", content: [{ type: "tool-result", id: `c${i}`, name: "read", result: { type: "text", value: big.replace("value_0", `value_${i}`) } }] })
      }
      const ev: any = contextEvent(undefined, msgs)
      h2["session:context"](ev)
      const out = ev.messages as any[]
      for (let i = 0; i < 4; i++) {
        expect(out[2 + i * 2].content[0].result.value).toContain("[tokensaver: earlier tool result replaced")
        const p = out[2 + i * 2].content[0].result.value.match(/full: (\S+)/)![1]
        expect(fs.readFileSync(p, "utf8")).toBe(big.replace("value_0", `value_${i}`))
      }
      expect(out[out.length - 1].content[0].result.value).toBe(big.replace("value_0", "value_4"))
    })
  })

  test("L2 history CCR replaces old large tool results deterministically and keeps recent", () => {
    const bigOld = Array.from({ length: 300 }, (_, i) => `old output ${i} ` + "a".repeat(80)).join("\n")
    const bigRecent = Array.from({ length: 300 }, (_, i) => `recent output ${i} ` + "b".repeat(80)).join("\n")
    const mkTool = (val: string, id: string) => ({ role: "tool", content: [{ type: "tool-result", id, name: "shell", result: { type: "text", value: val } }] })
    const messages: any[] = [
      { role: "user", content: [{ type: "text", text: "turn1" }] },
      { role: "assistant", content: [{ type: "reasoning", text: "keep me", encrypted: "enc" }, { type: "tool-call", id: "c1", name: "shell", input: { command: "x" } }] },
      mkTool(bigOld, "c1"),
      { role: "user", content: [{ type: "text", text: "turn2" }] },
      mkTool(bigRecent, "c2"),
      { role: "user", content: [{ type: "text", text: "turn3" }] },
    ]
    const ev1 = contextEvent(undefined, messages)
    hooks["session:context"](ev1)
    const out1 = ev1.messages as any[]
    // protect_recent_turns=2 -> protects from turn2 onward; old tool result (index 2) replaced
    expect(out1[2].content[0].result.value).toContain("[tokensaver: earlier tool result replaced")
    expect(out1[4].content[0].result.value).toBe(bigRecent)
    // reasoning and tool-call untouched
    expect(out1[1].content[0]).toEqual(messages[1].content[0])
    expect(out1[1].content[1]).toEqual(messages[1].content[1])
    // deterministic across calls
    const ev2 = contextEvent(undefined, messages)
    hooks["session:context"](ev2)
    expect((ev2.messages as any[])[2].content[0].result.value).toBe(out1[2].content[0].result.value)
    // original retrievable
    const p = out1[2].content[0].result.value.match(/full: (\S+)/)![1]
    expect(fs.readFileSync(p, "utf8")).toBe(bigOld)
    // free model: untouched
    const evFree = contextEvent({ providerID: "opencode", id: "deepseek-v4.1-flash-free" }, messages)
    hooks["session:context"](evFree)
    expect((evFree.messages as any[])[2].content[0].result.value).toBe(bigOld)
  })
})
