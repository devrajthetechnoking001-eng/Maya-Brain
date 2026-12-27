#!/usr/bin/env bash
set -euo pipefail

# Verify MAYA LLM FACTORY model files against expected size + SHA256.
# Reads expected values from the download scripts' constants by default.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

pass=0
fail=0

check_model() {
  local label="$1"
  local path="$2"
  local expected_sha256="$3"
  local expected_size="$4"

  echo "== ${label} =="
  echo "path: ${path}"

  if [[ ! -f "${path}" ]]; then
    echo "STATUS: MISSING"
    fail=$((fail + 1))
    echo
    return
  fi

  local actual_size actual_sha256
  actual_size="$(stat -c%s "${path}")"
  actual_sha256="$(sha256sum "${path}" | awk '{print $1}')"

  echo "size:   ${actual_size} (expected ${expected_size})"
  echo "sha256: ${actual_sha256}"
  echo "expect: ${expected_sha256}"

  if [[ "${actual_size}" == "${expected_size}" && "${actual_sha256}" == "${expected_sha256}" ]]; then
    echo "STATUS: OK"
    pass=$((pass + 1))
  else
    echo "STATUS: MISMATCH"
    fail=$((fail + 1))
  fi
  echo
}

check_model \
  "maya-coder (IBM Granite 4.2 3B Q4_K_M)" \
  "${ROOT_DIR}/models/coder/granite-4.2-3b-Q4_K_M.gguf" \
  "e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5" \
  "2244011552"

check_model \
  "maya-general (Qwen3.5 4B Q4_K_M)" \
  "${ROOT_DIR}/models/general/Qwen3.5-4B-Q4_K_M.gguf" \
  "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4" \
  "2740937888"

echo "Summary: ${pass} passed, ${fail} failed"
if [[ ${fail} -ne 0 ]]; then
  exit 1
fi
