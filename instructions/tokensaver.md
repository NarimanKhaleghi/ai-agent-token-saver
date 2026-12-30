# Tokensaver operating hints

## Output discipline (quality-preserving)
- Answer directly. No preamble, no restating the request, no closing recap.
- Keep progress notes to one short line between tool calls; batch independent tool calls.
- Never omit exact code, file paths, line numbers, error text, test results, security warnings, or required
  user decisions just to be short. Do not hide failed checks or uncertainty.
- Prefer the smallest complete patch over speculative abstractions or new dependencies. Reuse existing
  utilities, stdlib and native features; add code only when it removes more complexity than it adds.
- For multi-file or risky work, state a short plan, implement in small verified steps, and report changed
  files plus verification results. Keep validation, permissions, error handling and tests intact.

## Context and tools
- Locate before reading: prefer `grep`/`rg`, then `read` only the needed line ranges. Run focused tests first.
- Use `execute`/Code Mode for repetitive shell sequences; never dump whole large files or logs.
- After compaction, the exact original is at the printed path; read it with `read` (offset/limit) or `sed -n`
  when details are needed. Never guess omitted lines.
- Compaction markers look like `[tokensaver] ... Full output saved locally: <path>`. If the file is missing,
  re-run the smallest command that produces the needed lines instead of inventing output.
- Store originals expire after the profile's retention window; for long-running or resumed sessions prefer
  copying a needed exact excerpt into the task notes before it ages out.

## Delegation and privacy
- Delegate bounded light/public work (public page summaries, field extraction, short log triage, simple
  classification) to the configured free helper subagent. Send a self-contained packet with objective, exact
  inputs, constraints and expected output; never send private code, customer data, secrets or full private
  conversations to free/contributor/training models.
- If a light/free attempt fails tests, tools or confidence, escalate once with full context to a paid/private
  agent; do not loop on weak attempts and do not rely on a hidden paid fallback.
- Never print, log or commit API keys, tokens, cookies or other secrets.
