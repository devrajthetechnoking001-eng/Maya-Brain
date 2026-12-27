#!/usr/bin/env bash
set -euo pipefail
# Run coder API (operator-run). Does NOT install deps or start system services.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
export MAYA_CONFIG_PATH="${MAYA_CONFIG_PATH:-${ROOT_DIR}/configs/coder.yaml}"
export MAYA_HOST="${MAYA_HOST:-127.0.0.1}"
export MAYA_PORT="${MAYA_PORT:-9001}"
cd "${ROOT_DIR}"
exec python3 -m uvicorn api.coder.app:app --host "${MAYA_HOST}" --port "${MAYA_PORT}"
