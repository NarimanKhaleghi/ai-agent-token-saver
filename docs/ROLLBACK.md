# Rollback, backup, consent and data-loss protection

## 1. Explicit consent is required before anything writes

- `adopt`, `scan`, `propose` are read-only and never modify agent configs.
- `approve-plan <plan> --items <ids>` approves specific items. Bulk `--all` is refused unless `--yes` is also
  given (`approve-plan <plan> --all --yes`), and agent rules in `SKILL.md` forbid an agent from approving on the
  user's behalf without an explicit user yes in the conversation.
- `apply-plan <plan>` is a dry-run unless `--yes` is passed and only touches approved, applicable items.
- **Snapshot rollback (`tokensaver rollback`, `./rollback.sh`, `scripts/rollback.py`) is PREVIEW-ONLY by
  default.** Without `--yes` it verifies backup checksums and prints what would change without writing a single
  byte. Add `--yes` to execute. `--dry-run` also forces preview.
- `guard --restore <path>` and `guard --restore ... --yes` follow the same dry-run/`--yes` rule.

## 2. Backups happen BEFORE writes — and failed backups abort the write

Private snapshots live in `$TOKENSAVER_DATA_DIR/backups/<timestamp>/` (or
`$XDG_DATA_HOME/ai-agent-token-saver/backups/<timestamp>/`, default `~/.local/share/ai-agent-token-saver/backups`)
with directories `0700` and files `0600`:

- `manifest.json` lists `source_abs`, `backup_rel`, type and hashes; `manifest.json.sha256` pins the exact
  `manifest.json` bytes. Files record `sha256` and `mode`; directories record `tree_sha256`.
- `apply_profile` snapshots config files plus the current runtime plugin, instructions and profiles.
- `apply-plan --yes` takes BOTH a full safety snapshot (`safety_backup_dir`) and per-item file backups, and stores
  `applied_sha256` of every file written. If the safety backup fails, **no item is applied**.
- `admission sync-policies --yes` snapshots config and `admission/registry.json` together and validates the
  resulting JSONC before replacing the file. Registry saves also keep `registry.json.bak` and atomic `os.replace`.

## 3. Snapshot rollback never destroys post-backup data and can itself be undone

`scripts/rollback.py` (invoked by `tokensaver rollback` and `./rollback.sh`):

1. Verifies `manifest.json.sha256` (when present) and **every** file/tree hash and path containment BEFORE touching
   any target file. A corrupted backup or tampered manifest aborts with nothing changed.
2. Writes a **pre-restore safety snapshot** of every currently existing target under
   `<backup_dir>/pre-restore-safety/<timestamp>/` — with a valid manifest so it can be rolled back with the very
   same tool.
3. Restores atomically (`tempfile` in target dir -> `fsync` -> `os.replace`).
   - **Directories are merged, never `rmtree`'d.** Files you added *after* the snapshot are left untouched and
     counted as `kept_new_files` in output and audit log. (To remove only tokensaver-managed keys added during
     install, use `tokensaver uninstall --yes`.)
   - Refuses to overwrite an existing real directory with a file, and refuses to traverse symlinked destination
     subdirectories.

Examples:

```sh
tokensaver rollback                                 # preview latest snapshot; writes nothing
tokensaver rollback --yes                           # restore latest snapshot (takes safety snapshot first)
./rollback.sh --backup-dir <dir> --dry-run          # explicit preview of a specific snapshot
./rollback.sh --backup-dir <dir> --yes              # apply snapshot restore
./rollback.sh --target-prefix /tmp/rehearsal --yes  # rehearse into a disposable prefix only

# Undo a snapshot rollback by restoring its safety snapshot:
python3 scripts/rollback.py --backup-dir <backup>/pre-restore-safety/<ts> --yes
```

## 4. `rollback-plan` never overwrites edits made after apply

- Dry-run (`rollback-plan <plan>`) shows which files would be restored and flags `drift: true` where a file
  changed after apply.
- `rollback-plan <plan> --yes` refuses to overwrite/remove any file whose current hash differs from the hash
  tokensaver wrote (`applied_sha256`): it reports `needs_confirmation` and leaves your edit intact.
- Even after you review and explicitly pass `--force` (`rollback-plan <plan> --yes --force`), the current file is
  copied first into `<plan_dir>/rollback-safety/` and its path is reported in `restore_details`.
- Rolled-back items are marked in `plan.json`, so running rollback again is idempotent (no errors, no re-restores).

## 5. Guard archives are restorable via CLI (with checksum + no-overwrite checks)

Guard never deletes archived items; it moves them to `<data>/guard-archive/` and records an append-only index at
`<data>/guard-archive/moves.jsonl` (original path, archived path, content hash):

```sh
tokensaver guard --list-archive                              # list active archived items
tokensaver guard --restore <original_or_archive_path>        # preview restore (writes nothing)
tokensaver guard --restore <original_or_archive_path> --yes  # restore
tokensaver guard --restore <path> --restore-dest /other/path --yes
```

Restore refuses if the archive hash no longer matches its recorded hash, if it lies outside `guard-archive`, or if
the destination already exists — so restoring can never overwrite current user data.

## 6. Audit logging (no secrets or file contents)

- `tokensaver/audit.py` appends JSONL events to `<data>/logs/audit.jsonl` (`0600`) for backup creation, apply-plan,
  rollback-plan, apply-profile, approval records, admission approvals/policy sync, guard archive/restore and
  snapshot rollbacks. Fields named `content`/`body`/`text`/`token`/`secret`/`password` are dropped; values are
  scrubbed for credential patterns and truncated.
- Guard also logs every move to `<data>/logs/guard.log` and stdout to the systemd user journal
  (`journalctl --user -u tokensaver-guard.service`). Permission Admission denials log counts/hashes only to
  `metrics/admission_denials.jsonl` (never raw shell command strings).

## 7. Other lifecycle safeguards

- `tokensaver uninstall --yes` reverts only managed keys/items whose current value is still what tokensaver wrote;
  user-modified values are preserved and reported.
- `tokensaver repair --yes` re-adds missing managed entries/runtime files without clobbering existing values and
  can recover a missing config from the newest snapshot. `tokensaver doctor` is read-only.
- Compaction originals live in `runtime/store/tool-results/` and expire after `store_retention_hours`; before
  expiry every L1/L2 pointer resolves to a SHA-256-verified exact original.
- Backups and archives are local filesystem protections (private permissions, hash checks), not a substitute for
  OS-level filesystem snapshots/sandboxing. Public GitHub releases never include private backups or local profiles.
