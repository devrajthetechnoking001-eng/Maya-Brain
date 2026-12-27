#!/usr/bin/env bash
set -euo pipefail

# Phase 3 runtime verification (operator-run, no install/no service changes).
# Verifies llama-server binary and model file metadata only.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"

LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-llama-server}"
FAILURES=0
pass() { echo "[PASS] $*"; }
fail() { echo "[FAIL] $*"; FAILURES=$((FAILURES+1)); }
warn() { echo "[WARN] $*"; }

echo "== Maya LLM Factory Runtime Verification =="

if command -v "${LLAMA_SERVER_BIN}" >/dev/null 2>&1 || [[ -x "${LLAMA_SERVER_BIN}" ]]; then
  pass "llama-server found: ${LLAMA_SERVER_BIN}"
else
  fail "llama-server not found: ${LLAMA_SERVER_BIN}"
fi

if [[ ${FAILURES} -eq 0 ]]; then
  echo "-- version --"
  "${LLAMA_SERVER_BIN}" --version 2>&1 | head -n 5 || warn "could not read --version"
  echo "-- help flags (sample) --"
  "${LLAMA_SERVER_BIN}" --help 2>&1 | grep -E "(-m,|--model|--host|--port|--alias|--ctx-size|-ngl)" | head -n 20 || warn "help output not matched"
fi

for model in \
  "${ROOT_DIR}/models/coder/granite-4.2-3b-Q4_K_M.gguf" \
  "${ROOT_DIR}/models/general/Qwen3.5-4B-Q4_K_M.gguf"; do
  if [[ -f "$model" ]]; then
    size=$(stat -c%s "$model")
    pass "model exists: $(basename "$model") size=${size}"
  else
    fail "model missing: $model"
  fi
done

if bash "${ROOT_DIR}/scripts/verify_models.sh" >/tmp/maya_verify_models_runtime.out 2>&1; then
  pass "model checksums verified"
else
  fail "model checksums failed"
  tail -n 20 /tmp/maya_verify_models_runtime.out || true
fi

echo
if (( FAILURES > 0 )); then
  echo "RUNTIME VERIFY: FAIL (${FAILURES})"
  exit 1
fi
echo "RUNTIME VERIFY: PASS"
echo "NOTE: This does not prove granite/qwen35 runtime load success. Operator must run the manual load tests in PHASE3_DEPLOYMENT_RUNBOOK.md."
