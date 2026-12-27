#!/usr/bin/env bash
set -euo pipefail

# Download Qwen3.5 4B GGUF (Q4_K_M) for MAYA LLM FACTORY (maya-general)
# Base model: https://huggingface.co/Qwen/Qwen3.5-4B (Apache-2.0)
# GGUF source: https://huggingface.co/unsloth/Qwen3.5-4B-GGUF (trusted community quantizer, Apache-2.0)
# Note: No official Qwen-org GGUF repo was found for Qwen3.5-4B at verification time.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

MODEL_REPO="unsloth/Qwen3.5-4B-GGUF"
MODEL_FILE="Qwen3.5-4B-Q4_K_M.gguf"
DOWNLOAD_URL="https://huggingface.co/${MODEL_REPO}/resolve/main/${MODEL_FILE}?download=true"
DEST_DIR="${ROOT_DIR}/models/general"
DEST_PATH="${DEST_DIR}/${MODEL_FILE}"
EXPECTED_SHA256="00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"
EXPECTED_SIZE="2740937888"
MAX_RETRIES="${MAX_RETRIES:-3}"

mkdir -p "${DEST_DIR}"

if [[ -f "${DEST_PATH}" ]]; then
  echo "[general] File already exists: ${DEST_PATH}"
  echo "[general] Verifying existing file checksum..."
  ACTUAL_SHA256="$(sha256sum "${DEST_PATH}" | awk '{print $1}')"
  ACTUAL_SIZE="$(stat -c%s "${DEST_PATH}")"
  if [[ "${ACTUAL_SHA256}" == "${EXPECTED_SHA256}" && "${ACTUAL_SIZE}" == "${EXPECTED_SIZE}" ]]; then
    echo "[general] OK: existing file is valid (sha256 matches). No download needed."
    exit 0
  else
    echo "[general] WARNING: existing file does not match expected checksum/size." >&2
    echo "[general]   expected sha256: ${EXPECTED_SHA256}" >&2
    echo "[general]   actual   sha256: ${ACTUAL_SHA256}" >&2
    echo "[general]   expected size:   ${EXPECTED_SIZE}" >&2
    echo "[general]   actual   size:   ${ACTUAL_SIZE}" >&2
    if [[ "${FORCE_REDOWNLOAD:-0}" != "1" ]]; then
      echo "[general] Refusing to overwrite. Set FORCE_REDOWNLOAD=1 to re-download." >&2
      exit 1
    fi
    echo "[general] FORCE_REDOWNLOAD=1 set; re-downloading."
    rm -f "${DEST_PATH}.partial"
  fi
fi

echo "[general] Downloading ${MODEL_FILE}"
echo "[general] From: ${DOWNLOAD_URL}"
echo "[general] To:   ${DEST_PATH}"

attempt=1
while [[ ${attempt} -le ${MAX_RETRIES} ]]; do
  echo "[general] Attempt ${attempt}/${MAX_RETRIES}..."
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
    echo "[general] ERROR: neither curl nor wget is available." >&2
    exit 2
  fi

  echo "[general] Download attempt ${attempt} failed." >&2
  attempt=$((attempt + 1))
  if [[ ${attempt} -le ${MAX_RETRIES} ]]; then
    echo "[general] Retrying in 5 seconds (resume supported)..."
    sleep 5
  fi
done

if [[ ! -f "${DEST_PATH}" ]]; then
  echo "[general] ERROR: download failed after ${MAX_RETRIES} attempts." >&2
  exit 1
fi

echo "[general] Verifying checksum..."
ACTUAL_SHA256="$(sha256sum "${DEST_PATH}" | awk '{print $1}')"
ACTUAL_SIZE="$(stat -c%s "${DEST_PATH}")"
echo "[general] size:   ${ACTUAL_SIZE} (expected ${EXPECTED_SIZE})"
echo "[general] sha256: ${ACTUAL_SHA256}"
if [[ "${ACTUAL_SIZE}" != "${EXPECTED_SIZE}" ]]; then
  echo "[general] ERROR: size mismatch." >&2
  exit 1
fi
if [[ "${ACTUAL_SHA256}" != "${EXPECTED_SHA256}" ]]; then
  echo "[general] ERROR: sha256 mismatch." >&2
  exit 1
fi

echo "[general] SUCCESS: model downloaded and verified."
