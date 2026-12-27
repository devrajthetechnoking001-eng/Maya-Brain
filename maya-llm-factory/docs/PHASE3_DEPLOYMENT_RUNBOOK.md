# MAYA LLM FACTORY — Phase 3 Deployment Runbook (Operator-Run)

**Status:** Preparation only. This document does not authorize or perform VPS deployment.  
**Operator only:** Execute on the target VPS after explicit approval.

## 0) Hard rules
- Do **not** touch the existing Maya App or any unrelated VPS service.
- Do **not** modify firewall, Caddy, Docker, databases, system configs, or unrelated ports.
- Do **not** install/start services automatically from this repo.
- Do **not** commit secrets or GGUF files.
- Use **only** the dedicated ports confirmed in the previous VPS audit.
- **Ports 8001/8002 in repo configs are placeholders.** Exact reserved ports are **NOT documented** in this repository. STOP and obtain the audit-confirmed ports before any bind/start.

## 1) Preflight (no changes)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
# Required: pass audit-confirmed reserved ports explicitly
CODER_PORT=<AUDIT_RESERVED_CODER_PORT> \
GENERAL_PORT=<AUDIT_RESERVED_GENERAL_PORT> \
LLAMA_SERVER_BIN=/opt/llama.cpp/build/bin/llama-server \
bash scripts/deploy/preflight.sh
```
Preflight must pass before continuing. If ports are missing/unknown/in use, STOP.

## 2) Prepare compatible llama.cpp runtime (operator decision)
Do not replace existing system packages. Use an isolated build/location.
```bash
# Example only - operator chooses approved path
git clone https://github.com/ggml-org/llama.cpp.git /opt/llama.cpp
cmake -S /opt/llama.cpp -B /opt/llama.cpp/build -DLLAMA_BUILD_SERVER=ON -DLLAMA_CURL=OFF
cmake --build /opt/llama.cpp/build -j2 --target llama-server
/opt/llama.cpp/build/bin/llama-server --version
```
Compatibility requirement: build must support GGUF architectures **`granite`** and **`qwen35`**.

## 3) Python env (isolated)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 4) Safe env configuration (outside git)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
cp configs/env/coder.env.example configs/env/coder.env.local
cp configs/env/general.env.example configs/env/general.env.local
chmod 600 configs/env/coder.env.local configs/env/general.env.local
```
Edit both files:
- Set `MAYA_PORT` to the **audit-reserved** port for that service (not 8001/8002 unless audit explicitly reserved them).
- Set `MAYA_LLAMA_SERVER_BIN` to verified binary.
- Set `MAYA_HOST=127.0.0.1`.
- Keep `MAYA_EXCLUSIVE_MODEL_LOCK=true`.
- Keep conservative RAM settings (`MAYA_MIN_FREE_RAM_MB`, `MAYA_MAX_RAM_BUDGET_MB`).

Set secrets in shell/env manager (never commit):
```bash
export MAYA_CODER_API_KEY='<STRONG_RANDOM_SECRET>'
export MAYA_GENERAL_API_KEY='<STRONG_RANDOM_SECRET_DIFFERENT>'
```

## 5) Deployment order (sequential, one model at a time)

### 5.1 Test Granite 4.2 3B independently (no API service)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
/opt/llama.cpp/build/bin/llama-server \
  -m models/coder/granite-4.2-3b-Q4_K_M.gguf \
  --host 127.0.0.1 --port <AUDIT_RESERVED_CODER_PORT> \
  -c 4096 -t 2 -ngl 0 --alias maya-coder
```
In another shell, verify:
```bash
curl -s http://127.0.0.1:<AUDIT_RESERVED_CODER_PORT>/health
curl -s http://127.0.0.1:<AUDIT_RESERVED_CODER_PORT>/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"maya-coder","messages":[{"role":"user","content":"Write a Python function that reverses a string."}],"max_tokens":128}'
```
Stop the test server (Ctrl+C) and confirm port is free before next step.

### 5.2 Test Granite API (maya-coder)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
set -a; source configs/env/coder.env.local; set +a
export MAYA_CODER_API_KEY='<STRONG_RANDOM_SECRET>'
.venv/bin/python -m uvicorn api.coder.app:app --host "$MAYA_HOST" --port "$MAYA_PORT"
```
Verify (separate shell):
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
BASE_URL=http://127.0.0.1:<AUDIT_RESERVED_CODER_PORT> API_KEY="$MAYA_CODER_API_KEY" MODEL_ID=maya-coder \
  bash scripts/deploy/verify_api.sh
```
Stop coder API after verification (Ctrl+C). Confirm unloaded.

### 5.3 Unload Granite / confirm RAM recovered
```bash
curl -s http://127.0.0.1:<AUDIT_RESERVED_CODER_PORT>/health || true
ss -ltnpH "sport = :<AUDIT_RESERVED_CODER_PORT>" || true
free -h
```

### 5.4 Test Qwen3.5 4B independently (no API service)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
/opt/llama.cpp/build/bin/llama-server \
  -m models/general/Qwen3.5-4B-Q4_K_M.gguf \
  --host 127.0.0.1 --port <AUDIT_RESERVED_GENERAL_PORT> \
  -c 4096 -t 2 -ngl 0 --alias maya-general
```
Verify:
```bash
curl -s http://127.0.0.1:<AUDIT_RESERVED_GENERAL_PORT>/health
curl -s http://127.0.0.1:<AUDIT_RESERVED_GENERAL_PORT>/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"maya-general","messages":[{"role":"user","content":"বাংলায় এক বাক্যে বলো তুমি কী করতে পারো।"}],"max_tokens":128}'
```
Stop test server (Ctrl+C).

### 5.5 Test Qwen API (maya-general)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
set -a; source configs/env/general.env.local; set +a
export MAYA_GENERAL_API_KEY='<STRONG_RANDOM_SECRET_DIFFERENT>'
.venv/bin/python -m uvicorn api.general.app:app --host "$MAYA_HOST" --port "$MAYA_PORT"
```
Verify:
```bash
BASE_URL=http://127.0.0.1:<AUDIT_RESERVED_GENERAL_PORT> API_KEY="$MAYA_GENERAL_API_KEY" MODEL_ID=maya-general INCLUDE_MULTILINGUAL=1 \
  bash scripts/deploy/verify_api.sh
```

### 5.6 Verify exclusive model switching
- With exclusive lock enabled (`MAYA_EXCLUSIVE_MODEL_LOCK=true`), only one model may be loaded at a time.
- Start coder API, make a request (loads model), then attempt to load general via its API: general should return 503 "Another model is currently loaded..." while coder holds lock.
- Unload coder (stop process / idle timeout), confirm RAM recovered, then load general.
- Never run both under RAM pressure on 2 OCPU / 12GB VPS.

### 5.7 Restart/recovery (operator-managed)
- If using systemd templates, render only and review before manual install:
```bash
RUN_USER=rai PROJECT_ROOT=/home/rai/projects/Maya-Brain \
ENV_DIR=/home/rai/projects/Maya-Brain/maya-llm-factory/configs/env \
VENV_PYTHON=/home/rai/projects/Maya-Brain/maya-llm-factory/.venv/bin/python \
bash scripts/deploy/render_systemd_units.sh
```
- Manual install is operator-only and must not affect existing services.
- Recovery: stop Maya service, confirm port free, check logs under `maya-llm-factory/logs/`, restart only Maya service.

### 5.8 Auth/network security checks
- Confirm both APIs reject missing/wrong API key (401).
- Confirm services bind to `127.0.0.1` only.
- Confirm no public exposure of model dirs/management endpoints.
- HTTPS: only via existing approved reverse proxy/tunnel; do not create new public exposure. Verify TLS cert and auth at proxy if used.

## 6) CPU/RAM safety (12GB RAM / 2 OCPU)
- Run one model at a time.
- Start with `-c 4096`, `-t 2`, `--parallel 1`.
- Keep `MAYA_MIN_FREE_RAM_MB` >= 1536 (coder) / 2048 (general).
- Monitor: `free -h`, `top`, `ps -o pid,%cpu,%mem,rss,command -p <PID>`.
- If free RAM drops low or swap grows, stop the model service immediately.

## 7) Rollback
See `docs/PHASE3_ROLLBACK_PLAN.md`.
