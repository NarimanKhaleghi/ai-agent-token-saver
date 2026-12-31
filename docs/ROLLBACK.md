# Rollback and repair

- Before every apply/uninstall/repair, tokensaver creates `$XDG_DATA_HOME/ai-agent-token-saver/backups/<timestamp>/`
  (0700 dirs, 0600/0700 files) containing `manifest.json` and copies of the managed config/instruction/skill
  entries. `./rollback.sh --dry-run` prints the restore plan; `./rollback.sh` restores the latest (or
  `--backup-dir DIR`) snapshot; `--target-prefix /tmp/x` rehearses on a disposable copy.
- `tokensaver uninstall --yes` restores managed keys only if their current value is still what tokensaver
  wrote; user-modified values are preserved and reported. Pre-existing plugin/instruction/skill array items
  are restored/preserved by the ownership records.
- `tokensaver repair --yes` re-adds missing managed entries, restores missing runtime plugin/profile/skills,
  and if the OpenCode config file disappeared, prefers the newest snapshot's config (including user keys)
  before repairing. `tokensaver doctor` reports health issues without changing files.
- Guard removals are moved to `$XDG_DATA_HOME/ai-agent-token-saver/guard-archive/` rather than deleted, so an
  accidental tombstone hit can be recovered manually. Compaction originals live in
  `runtime/store/tool-results/` and expire after `store_retention_hours`.
- Use `tokensaver bypass on --yes` for a quick pass-through observe profile and `bypass off --yes` to restore
  the saved local profile. Public GitHub releases never include private local profiles or backups.
