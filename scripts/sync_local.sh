#!/bin/bash
# MQI combined sync wrapper v1.5.1
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)" || exit 1
cd "$ROOT" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.docker/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
printf '\n[%s] GitHub execution sync\n' "$(date -u +%FT%TZ)"
/bin/bash "$ROOT/scripts/sync_local_runs.sh"
runs_status=$?
printf '\n[%s] Classified failure evidence sync\n' "$(date -u +%FT%TZ)"
"$ROOT/.venv/bin/python" -m scripts.sync_failure_evidence --limit 10
evidence_status=$?
printf '\n[%s] Individual test-case history sync\n' "$(date -u +%FT%TZ)"
"$ROOT/.venv/bin/python" -m scripts.sync_case_history --limit 10
case_status=$?
report_status=skipped
if [ "$runs_status" -eq 0 ] && [ "$evidence_status" -eq 0 ] && [ "$case_status" -eq 0 ]; then
  printf '\n[%s] Engineering quality report\n' "$(date -u +%FT%TZ)"
  (
    umask 077
    mkdir -p data/analysis || exit 1
    report_tmp=$(mktemp data/analysis/report.XXXXXX) || exit 1
    trap 'rm -f -- "$report_tmp"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    docker compose run --rm --no-deps -T api python -m scripts.quality_report > "$report_tmp" || exit $?
    if ! grep -q '^<!DOCTYPE html>' "$report_tmp" || ! grep -q '</html>' "$report_tmp"; then
      echo 'ERROR: Report is empty or incomplete; previous report preserved.' >&2
      exit 1
    fi
    mv -f -- "$report_tmp" data/analysis/engineering-quality-report.html || exit 1
    echo 'Published: data/analysis/engineering-quality-report.html'
  )
  report_status=$?
else
  echo 'WARNING: Report generation skipped after synchronization failure; previous report preserved.' >&2
fi
printf '[%s] Execution sync exit=%s; evidence sync exit=%s; case history sync exit=%s; report exit=%s\n' "$(date -u +%FT%TZ)" "$runs_status" "$evidence_status" "$case_status" "$report_status"
if [ "$runs_status" -ne 0 ]; then
  exit "$runs_status"
fi
if [ "$evidence_status" -ne 0 ]; then
  exit "$evidence_status"
fi
if [ "$case_status" -ne 0 ]; then
  exit "$case_status"
fi
exit "$report_status"
