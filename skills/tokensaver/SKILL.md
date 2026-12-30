---
name: tokensaver
description: How tokensaver compacts large tool outputs and how to retrieve exact originals or delegate light tasks to free helper subagents.
---

# tokensaver

Large shell outputs may be replaced by a compact summary that starts with `[tokensaver]` and names a local file
holding the byte-exact original. To inspect details that the summary omits, read that file directly:

- `read` with `file_path` and `offset`/`limit`, or
- `shell` with `sed -n 'START,ENDp' <file>` / `grep -n PATTERN <file>`.

The summary always keeps the original byte size, line count, sha256, first lines, last lines and lines matching
error/assertion patterns with their original line numbers. Compaction never applies to code diffs, structured JSON,
secret-bearing output, or free-tier model sessions.

For bounded light/public tasks, prefer the configured free helper subagent over the main paid model. Never pass
secrets or private code to contributor/training models. If a light attempt fails, escalate once with the full task
context instead of retrying repeatedly.
