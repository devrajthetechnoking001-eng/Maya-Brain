#!/usr/bin/env bash
set -euo pipefail

# Check whether dedicated ports are available BEFORE binding (operator-run only).
# Usage: bash scripts/deploy/check_ports.sh 9001 9002

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <port> [port...]" >&2
  exit 2
fi

fail=0
for port in "$@"; do
  echo "== port ${port} =="
  if command -v ss >/dev/null 2>&1; then
    out="$(ss -ltnpH "sport = :${port}" || true)"
    if [[ -n "${out}" ]]; then
      echo "IN USE:"
      echo "${out}"
      fail=1
    else
      echo "AVAILABLE (no listener)"
    fi
  else
    echo "ss not available; cannot verify"
    fail=1
  fi
  echo
done

exit ${fail}
