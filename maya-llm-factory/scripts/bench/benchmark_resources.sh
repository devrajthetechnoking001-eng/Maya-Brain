#!/usr/bin/env bash
set -euo pipefail

# Sample CPU/RAM for a running service PID (operator-run only).
# Usage: bash scripts/bench/benchmark_resources.sh <pid> [seconds] [interval]

PID="${1:?Usage: $0 <pid> [seconds] [interval]}"
SECONDS_TOTAL="${2:-30}"
INTERVAL="${3:-2}"

if ! kill -0 "${PID}" 2>/dev/null; then
  echo "Process ${PID} is not running" >&2
  exit 1
fi

echo "timestamp,pid,%cpu,%mem,rss_kb,vsz_kb"
end=$(( $(date +%s) + SECONDS_TOTAL ))
while [[ $(date +%s) -le ${end} ]]; do
  if ! kill -0 "${PID}" 2>/dev/null; then
    echo "process exited" >&2
    exit 1
  fi
  ts="$(date -Iseconds)"
  ps -p "${PID}" -o pid=,%cpu=,%mem=,rss=,vsz= | awk -v ts="${ts}" '{gsub(/^ +| +$/,""); print ts","$1","$2","$3","$4","$5}'
  sleep "${INTERVAL}"
done
