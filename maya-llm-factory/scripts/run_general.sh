#!/usr/bin/env bash
set -euo pipefail
# Run general API (operator-run). Does NOT install deps or start system services.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
export MAYA_CONFIG_PATH="${MAYA_CONFIG_PATH:-${ROOT_DIR}/configs/general.yaml}"
export MAYA_HOST="${MAYA_HOST:-127.0.0.1}"
export MAYA_PORT="${MAYA_PORT:-8002}"
cd "${ROOT_DIR}"
exec python3 -m uvicorn api.general.app:app --host "${MAYA_HOST}" --port "${MAYA_PORT}"
