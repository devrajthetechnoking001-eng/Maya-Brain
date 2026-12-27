#!/usr/bin/env bash
set -euo pipefail

# Download IBM Granite 4.2 3B GGUF (Q4_K_M) for MAYA LLM FACTORY (maya-coder)
# Source: https://huggingface.co/ibm-granite/granite-4.2-3b-GGUF (Apache-2.0)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

MODEL_REPO="ibm-granite/granite-4.2-3b-GGUF"
MODEL_FILE="granite-4.2-3b-Q4_K_M.gguf"
DOWNLOAD_URL="https://huggingface.co/${MODEL_REPO}/resolve/main/${MODEL_FILE}?download=true"
DEST_DIR="${ROOT_DIR}/models/coder"
DEST_PATH="${DEST_DIR}/${MODEL_FILE}"
EXPECTED_SHA256="e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5"
EXPECTED_SIZE="2244011552"
MAX_RETRIES="${MAX_RETRIES:-3}"

mkdir -p "${DEST_DIR}"

if [[ -f "${DEST_PATH}" ]]; then
  echo "[coder] File already exists: ${DEST_PATH}"
  echo "[coder] Verifying existing file checksum..."
  ACTUAL_SHA256="$(sha256sum "${DEST_PATH}" | awk '{print $1}')"
  ACTUAL_SIZE="$(stat -c%s "${DEST_PATH}")"
  if [[ "${ACTUAL_SHA256}" == "${EXPECTED_SHA256}" && "${ACTUAL_SIZE}" == "${EXPECTED_SIZE}" ]]; then
    echo "[coder] OK: existing file is valid (sha256 matches). No download needed."
    exit 0
  else
    echo "[coder] WARNING: existing file does not match expected checksum/size." >&2
    echo "[coder]   expected sha256: ${EXPECTED_SHA256}" >&2
    echo "[coder]   actual   sha256: ${ACTUAL_SHA256}" >&2
    echo "[coder]   expected size:   ${EXPECTED_SIZE}" >&2
    echo "[coder]   actual   size:   ${ACTUAL_SIZE}" >&2
    if [[ "${FORCE_REDOWNLOAD:-0}" != "1" ]]; then
      echo "[coder] Refusing to overwrite. Set FORCE_REDOWNLOAD=1 to re-download." >&2
      exit 1
    fi
    echo "[coder] FORCE_REDOWNLOAD=1 set; re-downloading."
    rm -f "${DEST_PATH}.partial"
  fi
fi

echo "[coder] Downloading ${MODEL_FILE}"
echo "[coder] From: ${DOWNLOAD_URL}"
echo "[coder] To:   ${DEST_PATH}"

attempt=1
while [[ ${attempt} -le ${MAX_RETRIES} ]]; do
  echo "[coder] Attempt ${attempt}/${MAX_RETRIES}..."
  if command -v curl >/dev/null 2>&1; then
    # -L follow redirects, -C - resume, --fail fail on HTTP errors
    if curl -L --fail --retry 2 --retry-delay 3 -C - \
      -o "${DEST_PATH}.partial" "${DOWNLOAD_URL}"; then
      mv "${DEST_PATH}.partial" "${DEST_PATH}"
      break
    fi
  elif command -v wget >/dev/null 2>&1; then
    if wget -c -O "${DEST_PATH}.partial" "${DOWNLOAD_URL}"; then
      mv "${DEST_PATH}.partial" "${DEST_PATH}"
      break
    fi
  else
    echo "[coder] ERROR: neither curl nor wget is available." >&2
    exit 2
  fi

  echo "[coder] Download attempt ${attempt} failed." >&2
  attempt=$((attempt + 1))
  if [[ ${attempt} -le ${MAX_RETRIES} ]]; then
    echo "[coder] Retrying in 5 seconds (resume supported)..."
    sleep 5
  fi
done

if [[ ! -f "${DEST_PATH}" ]]; then
  echo "[coder] ERROR: download failed after ${MAX_RETRIES} attempts." >&2
  exit 1
fi

echo "[coder] Verifying checksum..."
ACTUAL_SHA256="$(sha256sum "${DEST_PATH}" | awk '{print $1}')"
ACTUAL_SIZE="$(stat -c%s "${DEST_PATH}")"
echo "[coder] size:   ${ACTUAL_SIZE} (expected ${EXPECTED_SIZE})"
echo "[coder] sha256: ${ACTUAL_SHA256}"
if [[ "${ACTUAL_SIZE}" != "${EXPECTED_SIZE}" ]]; then
  echo "[coder] ERROR: size mismatch." >&2
  exit 1
fi
if [[ "${ACTUAL_SHA256}" != "${EXPECTED_SHA256}" ]]; then
  echo "[coder] ERROR: sha256 mismatch." >&2
  exit 1
fi

echo "[coder] SUCCESS: model downloaded and verified."
