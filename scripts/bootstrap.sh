#!/usr/bin/env sh
# AI Agent Token Saver read-only bootstrap: fetch/update the repo into a private cache and run adopt (audit only).
# It never installs packages and never edits any agent configuration.
set -eu

REPO_URL="${TOKENSAVER_REPO:-https://github.com/NarimanKhaleghi/ai-agent-token-saver.git}"
SRC="${TOKENSAVER_SRC:-${XDG_DATA_HOME:-$HOME/.local/share}/tokensaver-src}"
AGENT="auto"
TIER="2"
DAYS="14"
FORMAT="md"
JSON_FLAG=""
ROOT=""

usage() {
  cat <<'EOF'
Usage: scripts/bootstrap.sh [options]
  --agent NAME     auto|opencode|claude-code|codex|openclaw|hermes|zcode|zed|generic (default: auto)
  --root PATH      scan a specific config/profile root (generic/advanced)
  --tier N         plan tier 0..4 (default: 2)
  --days N         usage lookback window (default: 14)
  --json           machine-readable output (implies --format json)
  --help           show this help

Environment:
  TOKENSAVER_SRC   checkout/cache directory (default: ${XDG_DATA_HOME:-$HOME/.local/share}/tokensaver-src)
  TOKENSAVER_REPO  git URL or local path to the repository

This script only performs a READ-ONLY audit (scan + plan). It does not modify agent config.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --agent) AGENT="${2:?missing value}"; shift 2 ;;
    --root) ROOT="${2:?missing value}"; shift 2 ;;
    --tier) TIER="${2:?missing value}"; shift 2 ;;
    --days) DAYS="${2:?missing value}"; shift 2 ;;
    --json) FORMAT="json"; JSON_FLAG="--json"; shift ;;
    --help|-h) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

command -v git >/dev/null 2>&1 || { echo "git is required to fetch AI Agent Token Saver" >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 2; }

parent="$(dirname "$SRC")"
mkdir -p "$parent"
try_chmod() { chmod "$1" "$2" 2>/dev/null || true; }
try_chmod 700 "$parent"

if [ -d "$SRC/.git" ]; then
  GIT_TERMINAL_PROMPT=0 git -C "$SRC" pull --ff-only --quiet >/dev/null 2>&1 || \
    echo "warning: could not update $SRC (using existing checkout)" >&2
else
  GIT_TERMINAL_PROMPT=0 git clone --depth 1 --quiet "$REPO_URL" "$SRC"
fi
try_chmod 700 "$SRC"

cd "$SRC"
if [ -n "$ROOT" ]; then
  # shellcheck disable=SC2086
  exec python3 -m tokensaver adopt --agent "$AGENT" --root "$ROOT" --tier "$TIER" --days "$DAYS" --format "$FORMAT" $JSON_FLAG
else
  # shellcheck disable=SC2086
  exec python3 -m tokensaver adopt --agent "$AGENT" --tier "$TIER" --days "$DAYS" --format "$FORMAT" $JSON_FLAG
fi
