# MAYA LLM FACTORY — Phase 2 Runbook (Operator-Run)

This runbook is for the **operator** on the VPS.  
**Not executed by the agent.** Do not run commands that affect existing services without confirming the dedicated ports/resources from the VPS audit.

## Scope / Safety
- Use only `/home/rai/projects/Maya-Brain/maya-llm-factory` (this repo).
- Do **not** touch existing Maya App services, ports, configs, Docker, firewall, or Caddy.
- Do **not** expose model directories, secrets, or management endpoints publicly.
- Do **not** commit `.env`, API keys, tokens, or GGUF files.
- Use the **dedicated ports already identified in the VPS audit**. Before binding, verify they are still free.

## 1) Prerequisites (verify, do not blindly install)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
python3 --version
git status --short --branch
```

Required model files (already downloaded in Phase 1):
```bash
bash scripts/verify_models.sh
```

## 2) Prepare Python environment (isolated)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 3) Prepare llama.cpp (compatible build)
You need a `llama-server` build that supports **both** `granite` and `qwen35` GGUF architectures.

Recommended (operator decides path; do not replace system packages):
```bash
# Example only - adjust to your approved location
# git clone https://github.com/ggml-org/llama.cpp.git /opt/llama.cpp
# cmake -S /opt/llama.cpp -B /opt/llama.cpp/build -DLLAMA_BUILD_SERVER=ON
# cmake --build /opt/llama.cpp/build -j2 --target llama-server
```

Verify binary:
```bash
/opt/llama.cpp/build/bin/llama-server --version || true
/opt/llama.cpp/build/bin/llama-server --help | grep -i "host\|port\|model" | head
```

## 4) Configure environment (secrets outside git)
Create real env files in a secure location (or local ignored files). **Never commit them.**

```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
cp configs/env/coder.env.example configs/env/coder.env.local
cp configs/env/general.env.example configs/env/general.env.local
chmod 600 configs/env/coder.env.local configs/env/general.env.local
```

Edit the `.local` files:
- Set `MAYA_PORT` to the **reserved coder port** from VPS audit.
- Set `MAYA_PORT` (general) to the **reserved general port** from VPS audit.
- Set `MAYA_LLAMA_SERVER_BIN` to the verified llama-server binary.
- Set strong secrets in environment (or env file outside git):
  - `MAYA_CODER_API_KEY=...`
  - `MAYA_GENERAL_API_KEY=...`

## 5) Confirm ports are still available (before binding)
Use the reserved ports from the VPS audit:
```bash
bash scripts/deploy/check_ports.sh <CODER_PORT> <GENERAL_PORT>
```
If a port is in use, **STOP** and do not bind.

## 6) Manual smoke run (foreground, no systemd install)
### Coder API
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
set -a; source configs/env/coder.env.local; set +a
export MAYA_CODER_API_KEY='REPLACE_WITH_STRONG_SECRET'
python3 -m uvicorn api.coder.app:app --host "$MAYA_HOST" --port "$MAYA_PORT"
```

### General API (separate shell)
```bash
cd /home/rai/projects/Maya-Brain/maya-llm-factory
set -a; source configs/env/general.env.local; set +a
export MAYA_GENERAL_API_KEY='REPLACE_WITH_STRONG_SECRET'
python3 -m uvicorn api.general.app:app --host "$MAYA_HOST" --port "$MAYA_PORT"
```

## 7) Health checks
```bash
curl -s http://127.0.0.1:<CODER_PORT>/health
curl -s http://127.0.0.1:<GENERAL_PORT>/health
```

Authenticated status:
```bash
curl -s -H "Authorization: Bearer $MAYA_CODER_API_KEY" http://127.0.0.1:<CODER_PORT>/v1/status
curl -s -H "Authorization: Bearer $MAYA_GENERAL_API_KEY" http://127.0.0.1:<GENERAL_PORT>/v1/status
```

## 8) API tests (actual requests)
### Coder (maya-coder)
```bash
curl -s http://127.0.0.1:<CODER_PORT>/v1/models -H "Authorization: Bearer $MAYA_CODER_API_KEY"

curl -s http://127.0.0.1:<CODER_PORT>/v1/chat/completions \
  -H "Authorization: Bearer $MAYA_CODER_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"maya-coder","messages":[{"role":"user","content":"Write a Python function to reverse a string."}],"max_tokens":128,"stream":false}'
```

### General (maya-general)
```bash
curl -s http://127.0.0.1:<GENERAL_PORT>/v1/models -H "Authorization: Bearer $MAYA_GENERAL_API_KEY"

curl -s http://127.0.0.1:<GENERAL_PORT>/v1/chat/completions \
  -H "Authorization: Bearer $MAYA_GENERAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"maya-general","messages":[{"role":"user","content":"বাংলায় এক বাক্যে বলো তুমি কী করতে পারো।"}],"max_tokens":128,"stream":false}'
```

### Streaming test
```bash
curl -N http://127.0.0.1:<GENERAL_PORT>/v1/chat/completions \
  -H "Authorization: Bearer $MAYA_GENERAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"maya-general","messages":[{"role":"user","content":"Say hello in one short sentence."}],"stream":true,"max_tokens":64}'
```

### Automated test script
```bash
python3 tests/phase2/test_api.py --base-url http://127.0.0.1:<CODER_PORT> --api-key "$MAYA_CODER_API_KEY" --model maya-coder
python3 tests/phase2/test_api.py --base-url http://127.0.0.1:<GENERAL_PORT> --api-key "$MAYA_GENERAL_API_KEY" --model maya-general --include-multilingual
```

## 9) Memory-safety / lazy loading checks
- Both services use lazy loading by default (model loads on first request).
- `MAYA_EXCLUSIVE_MODEL_LOCK=true` prevents two models loading at once (shared lock file).
- If RAM is low, manager refuses to load and returns 503.
- To test safe switching: unload one model (stop its service or let idle timeout unload) before loading the other under pressure.

Monitor RAM:
```bash
free -h
cat /proc/meminfo | head -5
```

## 10) Benchmarking
```bash
python3 scripts/bench/benchmark_api.py --base-url http://127.0.0.1:<CODER_PORT> --api-key "$MAYA_CODER_API_KEY" --model maya-coder --prompt "Write a Python function to reverse a string."
python3 scripts/bench/benchmark_api.py --base-url http://127.0.0.1:<GENERAL_PORT> --api-key "$MAYA_GENERAL_API_KEY" --model maya-general --prompt "Explain recursion in simple English."

# Resource sampling (while service is loaded)
bash scripts/bench/benchmark_resources.sh <PID> 60 2
```

## 11) systemd templates (render only; do NOT auto-install)
Render unit files:
```bash
RUN_USER=rai \
PROJECT_ROOT=/home/rai/projects/Maya-Brain \
ENV_DIR=/home/rai/projects/Maya-Brain/maya-llm-factory/configs/env \
VENV_PYTHON=/home/rai/projects/Maya-Brain/maya-llm-factory/.venv/bin/python \
bash scripts/deploy/render_systemd_units.sh
```

Review rendered files in `systemd/rendered/`. Only an operator should manually copy/enable them after confirming no conflict with existing services:
```bash
# OPERATOR ONLY - review before use
# sudo cp systemd/rendered/maya-coder.service /etc/systemd/system/
# sudo cp systemd/rendered/maya-general.service /etc/systemd/system/
# sudo systemctl daemon-reload
# sudo systemctl enable --now maya-coder.service maya-general.service
```

## 12) Security checklist
- [ ] Services bind to `127.0.0.1` only (unless a reviewed reverse proxy is used)
- [ ] Separate API keys for coder/general
- [ ] No secrets in git (`git status`, `git grep` checks)
- [ ] No model dirs exposed publicly
- [ ] No management endpoints exposed publicly
- [ ] Existing Maya App and other services untouched
- [ ] Firewall/Caddy unchanged unless separately approved

## 13) Rollback
- Stop only Maya LLM Factory services (never unrelated services).
- Remove only rendered units you explicitly installed.
- Keep model files and repo intact.
- Do not auto-deploy weaker/replacement models.
