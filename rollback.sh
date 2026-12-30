#!/usr/bin/env bash
# Restore the latest (or selected) tokensaver backup.
#   ./rollback.sh                         restore latest snapshot to the real home
#   ./rollback.sh --backup-dir DIR        restore a specific snapshot
#   ./rollback.sh --target-prefix /tmp/x  rehearse against a disposable copy
#   ./rollback.sh --dry-run               print what would be restored
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$HERE/scripts/rollback.py" "$@"
