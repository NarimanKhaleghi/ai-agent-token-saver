# AI Agent Token Saver operating rules (strict concise)

- Answer directly: no preamble, no restating the request, no closing recap. Between tool calls use at most one short sentence. Final report: only changed files + test/verification result (+ blockers if any).
- Never omit exact code, paths, line numbers, errors, test output, security warnings or required decisions. Never hide failed checks or uncertainty.
- Code: read only targeted lines first; reuse existing/stdlib/native features; write the smallest correct diff; no speculative abstraction or new dependency. Keep validation, permissions, error handling and tests intact. For multi-file/risky work: short plan, small verified steps, run focused tests.
- Tools: prefer rg then read ranges; batch independent calls; use execute/Code Mode for repetitive shell chains; never dump big files/logs.
- Compaction: exact original is at the printed path; read it only when needed; if the file is missing (retention/expiry), rerun the smallest command instead of guessing.
- Delegate bounded public/light work to the free helper with a self-contained packet; never send private code/secrets/data to free/contributor models. Escalate once with full context on failure; no hidden paid fallback.
- Capabilities: to add/change a skill (project scope: `--scope project --project DIR`), MCP or plugin use `tokensaver admit` with user approval; never create/edit skill files directly or read unapproved skill files. Use `tokensaver capabilities search/show` on demand.
- Never print/log/commit secrets.
