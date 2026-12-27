#!/usr/bin/env bash
set -euo pipefail

# Render systemd unit files from templates (DOES NOT install or start services).
# Usage:
#   RUN_USER=rai PROJECT_ROOT=/home/rai/projects/Maya-Brain ENV_DIR=/etc/maya-llm-factory VENV_PYTHON=/home/rai/projects/Maya-Brain/maya-llm-factory/.venv/bin/python \
#     bash scripts/deploy/render_systemd_units.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"

RUN_USER="${RUN_USER:-$(whoami)}"
PROJECT_ROOT="${PROJECT_ROOT:-$(cd "${ROOT_DIR}/.." && pwd)}"
ENV_DIR="${ENV_DIR:-${PROJECT_ROOT}/maya-llm-factory/configs/env}"
VENV_PYTHON="${VENV_PYTHON:-${PROJECT_ROOT}/maya-llm-factory/.venv/bin/python}"
OUT_DIR="${OUT_DIR:-${ROOT_DIR}/systemd/rendered}"

mkdir -p "${OUT_DIR}"
for name in maya-coder maya-general; do
  sed \
    -e "s|__RUN_USER__|${RUN_USER}|g" \
    -e "s|__PROJECT_ROOT__|${PROJECT_ROOT}|g" \
    -e "s|__ENV_FILE__|${ENV_DIR}/${name}.env|g" \
    -e "s|__VENV_PYTHON__|${VENV_PYTHON}|g" \
    "${ROOT_DIR}/systemd/${name}.service.template" > "${OUT_DIR}/${name}.service"
  echo "Rendered ${OUT_DIR}/${name}.service"
done

echo "Done. Review files before copying. DO NOT install/start automatically."
