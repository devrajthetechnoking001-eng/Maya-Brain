#!/usr/bin/env bash
set -euo pipefail

# Phase 3 preflight (read-only checks). Does NOT install/start/bind/modify services.
# Usage:
#   CODER_PORT=9001 GENERAL_PORT=9002 \
#   LLAMA_SERVER_BIN=/home/rai/projects/llama.cpp/build/bin/llama-server \
#   bash scripts/deploy/preflight.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
REPO_DIR="$(cd "${ROOT_DIR}/.." && pwd)"

CODER_PORT="${CODER_PORT:-}"
GENERAL_PORT="${GENERAL_PORT:-}"
LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-llama-server}"
ALLOW_PLACEHOLDER_PORTS="${ALLOW_PLACEHOLDER_PORTS:-0}"

pass() { echo "[PASS] $*"; }
warn() { echo "[WARN] $*"; }
fail() { echo "[FAIL] $*"; FAILURES=$((FAILURES+1)); }

FAILURES=0

echo "== Maya LLM Factory Phase 3 Preflight =="
echo "repo: ${REPO_DIR}"
echo "root: ${ROOT_DIR}"

# repo checks
if [[ -d "${REPO_DIR}/.git" ]]; then pass "git repo present"; else fail "not a git repo: ${REPO_DIR}"; fi
if git -C "${REPO_DIR}" remote -v | grep -q "Maya-Brain"; then pass "origin references Maya-Brain"; else warn "origin does not obviously reference Maya-Brain"; fi

# required files
for f in \
  "${ROOT_DIR}/configs/coder.yaml" \
  "${ROOT_DIR}/configs/general.yaml" \
  "${ROOT_DIR}/scripts/verify_models.sh" \
  "${ROOT_DIR}/api/coder/app.py" \
  "${ROOT_DIR}/api/general/app.py" \
  "${ROOT_DIR}/docs/PHASE2_RUNBOOK.md" \
  "${ROOT_DIR}/docs/PHASE3_DEPLOYMENT_RUNBOOK.md"; do
  if [[ -f "$f" ]]; then pass "exists: ${f#${ROOT_DIR}/}"; else fail "missing: ${f#${ROOT_DIR}/}"; fi
done

# model files/checksums
if bash "${ROOT_DIR}/scripts/verify_models.sh" >/tmp/maya_verify_models.out 2>&1; then
  pass "model checksums verified"
else
  fail "model checksum verification failed (see /tmp/maya_verify_models.out)"
  tail -n 20 /tmp/maya_verify_models.out || true
fi

# port checks (must be explicitly provided)
if [[ -z "${CODER_PORT}" || -z "${GENERAL_PORT}" ]]; then
  fail "CODER_PORT and GENERAL_PORT must be set to confirmed reserved ports (coder=9001, general=9002)"
else
  for p in "${CODER_PORT}" "${GENERAL_PORT}"; do
    if [[ ! "$p" =~ ^[0-9]+$ ]] || (( p < 1 || p > 65535 )); then
      fail "invalid port: $p"
    fi
  done
  if [[ "${CODER_PORT}" == "${GENERAL_PORT}" ]]; then
    fail "CODER_PORT and GENERAL_PORT must be different"
  fi
  # Confirmed reserved ports (VPS audit): coder=9001, general=9002.
  if [[ ("${CODER_PORT}" == "8001" || "${GENERAL_PORT}" == "8002" || "${CODER_PORT}" == "8002" || "${GENERAL_PORT}" == "8001") && "${ALLOW_PLACEHOLDER_PORTS}" != "1" ]]; then
    fail "old placeholder ports 8001/8002 detected; confirmed reserved ports are coder=9001 general=9002"
  elif [[ "${CODER_PORT}" != "9001" || "${GENERAL_PORT}" != "9002" ]]; then
    warn "ports differ from confirmed reserved ports (expected coder=9001 general=9002, got coder=${CODER_PORT} general=${GENERAL_PORT}); proceed only if VPS audit explicitly reserved these"
  else
    pass "confirmed reserved ports provided: coder=${CODER_PORT} general=${GENERAL_PORT}"
  fi
  if command -v ss >/dev/null 2>&1; then
    for p in "${CODER_PORT}" "${GENERAL_PORT}"; do
      out="$(ss -ltnpH "sport = :${p}" || true)"
      if [[ -n "$out" ]]; then
        fail "port ${p} is already in use:"; echo "$out"
      else
        pass "port ${p} is free"
      fi
    done
  else
    warn "ss not available; cannot verify port availability"
  fi
fi

# llama.cpp runtime
if command -v "${LLAMA_SERVER_BIN}" >/dev/null 2>&1 || [[ -x "${LLAMA_SERVER_BIN}" ]]; then
  pass "llama-server binary found: ${LLAMA_SERVER_BIN}"
  "${LLAMA_SERVER_BIN}" --version >/tmp/maya_llama_version.out 2>&1 || true
  if [[ -s /tmp/maya_llama_version.out ]]; then
    pass "llama-server --version captured (/tmp/maya_llama_version.out)"
    head -n 2 /tmp/maya_llama_version.out
  else
    warn "llama-server --version produced no output (may still be ok)"
  fi
else
  fail "llama-server binary not found: ${LLAMA_SERVER_BIN}"
fi

# python/venv readiness (non-destructive)
if command -v python3 >/dev/null 2>&1; then pass "python3 present: $(python3 --version 2>&1)"; else fail "python3 missing"; fi
if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then
  pass "project venv python exists: ${ROOT_DIR}/.venv/bin/python"
else
  warn "project venv not found at ${ROOT_DIR}/.venv (operator must create isolated venv)"
fi

# RAM/CPU safety
if [[ -r /proc/meminfo ]]; then
  mem_avail_kb=$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)
  mem_avail_mb=$((mem_avail_kb / 1024))
  if (( mem_avail_mb >= 3072 )); then
    pass "MemAvailable ${mem_avail_mb} MB (>= 3072 MB recommended before load)"
  else
    warn "MemAvailable ${mem_avail_mb} MB is low for safe model loading"
  fi
else
  warn "/proc/meminfo not readable; cannot verify RAM"
fi
if command -v nproc >/dev/null 2>&1; then
  cpus=$(nproc)
  if (( cpus >= 2 )); then pass "CPU cores visible: ${cpus}"; else warn "CPU cores visible: ${cpus}"; fi
fi

# secrets hygiene
if git -C "${REPO_DIR}" ls-files --error-unmatch -- '*.gguf' >/dev/null 2>&1; then
  fail "a .gguf file is tracked by git"
else
  pass "no tracked .gguf files"
fi

echo
if (( FAILURES > 0 )); then
  echo "PREFLIGHT: FAIL (${FAILURES} issue(s))"
  exit 1
fi
echo "PREFLIGHT: PASS"
