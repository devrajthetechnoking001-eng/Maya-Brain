#!/usr/bin/env bash
set -euo pipefail

# Calculate SHA256 and size for model files present in models/.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

found=0
while IFS= read -r -d '' f; do
  found=1
  echo "file: $(realpath --relative-to="${ROOT_DIR}" "$f")"
  echo "size_bytes: $(stat -c%s "$f")"
  echo "sha256: $(sha256sum "$f" | awk '{print $1}')"
  echo
done < <(find "${ROOT_DIR}/models" -type f \( -name '*.gguf' -o -name '*.bin' -o -name '*.safetensors' \) -print0 | sort -z)

if [[ ${found} -eq 0 ]]; then
  echo "No model files found under models/."
  echo "Expected:"
  echo "  models/coder/granite-4.2-3b-Q4_K_M.gguf"
  echo "  models/general/Qwen3.5-4B-Q4_K_M.gguf"
  exit 1
fi
