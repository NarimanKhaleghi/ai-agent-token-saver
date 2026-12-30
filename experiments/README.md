# Experiments (local, sanitized manifest)

Each benchmark/tuning experiment should be kept in a folder named by date and short task id, with a
`manifest.json` using this shape (no credentials, prompts with private code, or absolute home paths):

```json
{
  "id": "20261231-log-canary-l1",
  "task": "log_canary",
  "opencode_version": "opencode v2.7.0",
  "plugin_profile": "l1-only",
  "profile_sha256": "canonical-json-sha256",
  "catalog_snapshot": "go-models-YYYYMMDD.json hash",
  "model": "opencode-go/deepseek-v4.1-flash#low",
  "repetitions": 3,
  "attempts": [
    {"run": 1, "pass": true, "steps": 3, "input": 9234, "cache_read": 19200, "cache_write": 0,
     "output": 205, "reasoning": 192, "allowance_note": "multipliers considered"}
  ],
  "gates": {
    "exact_answer": true,
    "original_retrievable": true,
    "no_secret_stored": true,
    "tests_unmodified": true
  },
  "verdict": "promote|reject|inconclusive",
  "failed_attempts_included": true
}
```

Use `tokensaver bench --save` for machine-readable raw results and copy only sanitized fields here. Never
promote a profile on a single-iteration result; include failed/noisy runs in the report.
