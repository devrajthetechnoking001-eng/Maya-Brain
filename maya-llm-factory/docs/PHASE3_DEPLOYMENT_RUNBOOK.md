# MAYA LLM FACTORY — Phase 3 Deployment Runbook (Operator-Run)

**Status:** Preparation only. This document does not authorize or perform VPS deployment.  
**Operator only:** Execute on the target VPS after explicit approval.

## Hard rules
- Do **not** touch the existing Maya App or any unrelated VPS service.
- Do **not** modify firewall, Caddy, Docker, databases, system configs, or unrelated ports.
- Do **not** install/start services automatically from this repo.
- Do **not** commit secrets or GGUF files.
- Use **only** the dedicated ports confirmed in the previous VPS audit.
- Both model APIs must bind to `127.0.0.1` only.
- API keys must be set before production service startup.

## Confirmed reserved ports (VPS audit approved)
- `maya-coder` API: **`9001`** (host `127.0.0.1`)
- `maya-general` API: **`9002`** (host `127.0.0.1`)
- Ports `8001/8002` are old placeholders and must **not** be used.

## Verified runtime (this environment)
- llama.cpp binary: `/home/rai/projects/llama.cpp/build/bin/llama-server`
- Verified version: `1.2.0-dev`
- Supported flags confirmed for this binary include: `-m`, `--host`, `--port`, `-c/--ctx-size`, `-t/--threads`, `-tb/--threads-batch`, `--parallel`, `-ngl/--n-gpu-layers`, `--alias`, `-fa/--flash-attn [on|off|auto]`.
- **Do not assume unsupported flags work.** `--mlock` is not passed by the manager (unsupported by the verified binary).

## Source verification vs. actual model inference verification
**Source verification (safe, no model load):** Python compile checks, unit tests, static checks, config validation, and git diff/secret scans. These confirm code correctness only.

**Actual model inference verification (operator-run, controlled):** Starting `llama-server` and/or the APIs, loading GGUF models, binding ports 9001/9002, and sending real inference requests. These must only be run manually by the operator on the approved VPS after source verification passes.

## 1) Source verification (safe, no servers/models/ports)
Run from repo root:
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
python3 -m unittest discover -s tests/phase2 -p 'test_*.py' -v
python3 tests/phase2/test_phase2_static.py
python3 -m py_compile \
  api/common/config.py api/common/auth.py api/common/logging_utils.py \
  api/common/memory.py api/common/llama.py api/common/model_manager.py \
  api/common/app_factory.py api/coder/app.py api/general/app.py
git diff --check
git status --short --branch
```
Expected: all tests pass, static checks pass, no unintended tracked files.

## 2) Preflight (read-only checks)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
CODER_PORT=9001 \
GENERAL_PORT=9002 \
LLAMA_SERVER_BIN=/home/rai/projects/llama.cpp/build/bin/llama-server \
bash scripts/deploy/preflight.sh
```
Preflight must pass before continuing. If ports are missing/unknown/in use, STOP.

## 3) Python env (isolated, operator)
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
- `MAYA_PORT=9001` (coder) / `MAYA_PORT=9002` (general) only.
- `MAYA_LLAMA_SERVER_BIN=/home/rai/projects/llama.cpp/build/bin/llama-server`
- `MAYA_HOST=127.0.0.1`
- `MAYA_EXCLUSIVE_MODEL_LOCK=true`
- `MAYA_MIN_FREE_RAM_MB=1536` (coder) / `2048` (general)
- Keep `MAYA_MAX_RAM_BUDGET_MB` conservative (`4096` coder, `5120` general)

Set secrets in shell/env manager (never commit):
```bash
export MAYA_CODER_API_KEY='<STRONG_RANDOM_SECRET>'
export MAYA_GENERAL_API_KEY='<STRONG_RANDOM_SECRET_DIFFERENT>'
```

## 5) Exact safe runtime test sequence (operator-only, controlled)
This is **actual model inference verification**. Run only after source verification passes.
Run one model at a time. Never run both models under RAM pressure.

### 5.1 Confirm baseline
```bash
free -h
ss -ltnpH 'sport = :9001' || true
ss -ltnpH 'sport = :9002' || true
```
Expected: ports free, enough available RAM.

### 5.2 Coder model standalone smoke test (llama-server only)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
/home/rai/projects/llama.cpp/build/bin/llama-server \
  -m models/coder/granite-4.2-3b-Q4_K_M.gguf \
  --host 127.0.0.1 --port 9001 \
  -c 4096 -t 2 -tb 2 --parallel 1 -ngl 0 --alias maya-coder
```
In another shell:
```bash
curl -sS http://127.0.0.1:9001/health
curl -sS http://127.0.0.1:9001/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"maya-coder","messages":[{"role":"user","content":"Write a Python function that reverses a string."}],"max_tokens":128}'
```
Stop the test server (Ctrl+C). Confirm port 9001 is free and RAM recovers.

### 5.3 Coder API test (manager + API)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
set -a; source configs/env/coder.env.local; set +a
export MAYA_CODER_API_KEY='<STRONG_RANDOM_SECRET>'
.venv/bin/python -m uvicorn api.coder.app:app --host "$MAYA_HOST" --port "$MAYA_PORT"
```
Verify in another shell:
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
BASE_URL=http://127.0.0.1:9001 API_KEY="$MAYA_CODER_API_KEY" MODEL_ID=maya-coder \
  bash scripts/deploy/verify_api.sh
```
Stop coder API (Ctrl+C). Confirm port 9001 is free.

### 5.4 Confirm coder fully unloaded
```bash
ss -ltnpH 'sport = :9001' || true
curl -sS http://127.0.0.1:9001/health || true
free -h
```

### 5.5 General model standalone smoke test (llama-server only)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
/home/rai/projects/llama.cpp/build/bin/llama-server \
  -m models/general/Qwen3.5-4B-Q4_K_M.gguf \
  --host 127.0.0.1 --port 9002 \
  -c 4096 -t 2 -tb 2 --parallel 1 -ngl 0 --alias maya-general
```
Verify in another shell:
```bash
curl -sS http://127.0.0.1:9002/health
curl -sS http://127.0.0.1:9002/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"maya-general","messages":[{"role":"user","content":"বাংলায় এক বাক্যে বলো তুমি কী করতে পারো।"}],"max_tokens":128}'
```
Stop the test server (Ctrl+C). Confirm port 9002 is free.

### 5.6 General API test (manager + API)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
set -a; source configs/env/general.env.local; set +a
export MAYA_GENERAL_API_KEY='<STRONG_RANDOM_SECRET_DIFFERENT>'
.venv/bin/python -m uvicorn api.general.app:app --host "$MAYA_HOST" --port "$MAYA_PORT"
```
Verify:
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
BASE_URL=http://127.0.0.1:9002 API_KEY="$MAYA_GENERAL_API_KEY" MODEL_ID=maya-general INCLUDE_MULTILINGUAL=1 \
  bash scripts/deploy/verify_api.sh
```
Stop general API (Ctrl+C).

### 5.7 Exclusive switching verification (controlled)
- With exclusive lock enabled (`MAYA_EXCLUSIVE_MODEL_LOCK=true`), only one model may be loaded at a time.
- Start coder API, make a request (loads model), then attempt to load general via its API: general must return 503 "Another model is currently loaded..." while coder holds the lock.
- Stop/unload coder, confirm port 9001 free and RAM recovered, then load general.
- Never run both under RAM pressure on 2 OCPU / 12GB VPS.

### 5.8 Security checks
- Confirm both APIs reject missing/wrong API key (401/503 as designed).
- Confirm services bind to `127.0.0.1` only.
- Confirm no public exposure of model dirs/management endpoints.
- Keep HTTPS termination at existing approved reverse proxy/tunnel only (operator-managed, not in this repo).

## 6) CPU/RAM safety (12GB RAM / 2 OCPU)
- Run one model at a time.
- Start with `-c 4096 -t 2 -tb 2 --parallel 1 -ngl 0`.
- Keep `MAYA_MIN_FREE_RAM_MB` >= 1536 (coder) / 2048 (general).
- Monitor: `free -h`, `top`, `ps -o pid,%cpu,%mem,rss,command -p <PID>`.
- If free RAM drops low or swap grows, stop the model service immediately.

## 7) Rollback
See `docs/PHASE3_ROLLBACK_PLAN.md`.

Quick rollback (Maya components only):
```bash
# stop only Maya processes you started (Ctrl+C in foreground)
ss -ltnpH 'sport = :9001' || true
ss -ltnpH 'sport = :9002' || true
pgrep -af "llama-server|uvicorn api.coder.app|uvicorn api.general.app" || true
```
If systemd units were manually installed for Maya only:
```bash
sudo systemctl stop maya-coder.service || true
sudo systemctl stop maya-general.service || true
sudo systemctl disable maya-coder.service || true
sudo systemctl disable maya-general.service || true
sudo rm -f /etc/systemd/system/maya-coder.service /etc/systemd/system/maya-general.service
sudo systemctl daemon-reload
```
Never stop/restart/modify unrelated VPS services.
