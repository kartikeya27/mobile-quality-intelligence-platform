#!/bin/bash
set -euo pipefail

export PATH="$HOME/.docker/bin:/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:/usr/bin:/bin:/usr/sbin:/sbin"

cd "${MQI_PROJECT_ROOT:-$(cd -- "$(dirname -- "$0")/.." && pwd)}"

echo "Synchronization started: $(date)"

WORK=$(mktemp -d "${TMPDIR:-/tmp}/mqi-sync.XXXXXX")
trap 'rm -rf "$WORK"' EXIT

OUTPUT="$WORK/synced-ci.json"
SYNC_STATUS=0

.venv/bin/python -m scripts.sync_github \
  --limit 5 \
  --output "$OUTPUT" || SYNC_STATUS=$?

if [ ! -s "$OUTPUT" ]; then
  echo "ERROR: No synchronization output"
  exit 1
fi

.venv/bin/python -c '
import json, sys
records = json.load(open(sys.argv[1]))
if not isinstance(records, list) or not records:
    sys.exit("ERROR: No valid execution records")
' "$OUTPUT"

docker compose exec -T api \
  python -m scripts.import_results seed /dev/stdin \
  < "$OUTPUT"

echo "Synchronization finished: $(date)"

if [ "$SYNC_STATUS" -ne 0 ]; then
  echo "WARNING: Partial synchronization; review errors."
  exit "$SYNC_STATUS"
fi
