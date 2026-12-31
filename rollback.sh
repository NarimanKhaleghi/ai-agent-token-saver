#!/usr/bin/env bash
# Restore the latest (or selected) tokensaver backup.
# Preview is the DEFAULT (writes nothing). Add --yes to actually restore.
#   ./rollback.sh                                   preview latest snapshot restore
#   ./rollback.sh --yes                             restore latest snapshot (pre-backup current state first)
#   ./rollback.sh --backup-dir DIR --yes            restore a specific snapshot
#   ./rollback.sh --target-prefix /tmp/x --yes      restore into a disposable prefix
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$HERE/scripts/rollback.py" "$@"
