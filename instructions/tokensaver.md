# Tokensaver operating hints

- Locate before reading: prefer `grep`/`rg`, then `read` only the needed line ranges. Run focused tests before full suites.
- Compaction markers: when output contains `[tokensaver] ... Full output saved locally: <path>`, read that exact file
  with `read` (offset/limit) or `sed -n` when you need details that are not in the summary. Never guess missing lines.
- Delegation: bounded light/public work (summaries of public pages, log triage, metadata extraction, simple
  classification) belongs in the configured free helper subagent, not the main paid model. Send a self-contained
  task packet with exact paths/constraints/expected output. Never send secrets, credentials, or private code to
  free/contributor models unless the configured policy allows it.
- Escalate once with full context when a light attempt fails or the task turns risky; do not loop on weak attempts.
- Never print, log, or commit API keys, tokens, cookies, or other secrets.
