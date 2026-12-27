# MAYA LLM FACTORY (Phase 1)

Phase 1 prepares the **model + configuration + verification** foundation for two specialist local LLMs.  
This phase does **not** deploy to VPS, does **not** start servers, and does **not** expose ports.

## Repository / safety scope
- Target repo (verified): `https://github.com/devrajthetechnoking001-eng/Maya-Brain.git`
- Work is isolated to this repository/folder.
- No existing Maya App/frontend/backend repositories are modified.
- No VPS services/ports/Docker/firewall/Caddy are modified by Phase 1.
- No model binaries or secrets are committed (`.gitignore` enforces this).

## Project architecture (Phase 1)
```
maya-llm-factory/
├── models/                 # downloaded GGUFs live here (gitignored)
│   ├── coder/
│   └── general/
├── configs/                # separate model/runtime configs
│   ├── coder.yaml
│   └── general.yaml
├── scripts/                # download + checksum verification
│   ├── download_coder.sh
│   ├── download_general.sh
│   ├── verify_models.sh
│   └── calculate_checksums.sh
├── api/                    # Phase 2 API service code (placeholders)
│   ├── coder/
│   └── general/
├── tests/                  # validation tests
├── logs/                   # runtime logs (gitignored)
├── training/               # future LoRA/QLoRA pipelines (separate per model)
│   ├── coder/
│   └── general/
├── docs/
│   └── LLAMA_CPP_INTEGRATION.md
├── .gitignore
├── requirements.txt
└── README.md
```

## Specialist models

### 1) Coding Brain — `maya-coder`
- Model: **IBM Granite 4.2 3B**
- Base model (official): https://huggingface.co/ibm-granite/granite-4.2-3b
- GGUF source (official IBM): https://huggingface.co/ibm-granite/granite-4.2-3b-GGUF
- License: Apache-2.0
- Selected quantization: **Q4_K_M** (good quality/size balance for 12GB RAM CPU VPS)
- File: `granite-4.2-3b-Q4_K_M.gguf`
- Expected size: `2244011552` bytes (~2.09 GiB)
- Expected SHA256 (Hugging Face LFS oid): `e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5`
- Architecture: `granite` (llama.cpp-compatible GGUF)
- Context length (model metadata): 131072 (Phase 2 default will be conservative, e.g. 8192)

### 2) General Brain — `maya-general`
- Model: **Qwen3.5 4B**
- Base model (official Qwen): https://huggingface.co/Qwen/Qwen3.5-4B
- GGUF source (trusted community quantizer): https://huggingface.co/unsloth/Qwen3.5-4B-GGUF
  - Note: no official Qwen-org GGUF repository was found for Qwen3.5-4B at verification time. Unsloth repo declares Apache-2.0 and points to the official Qwen base model.
- License: Apache-2.0
- Selected quantization: **Q4_K_M**
- File: `Qwen3.5-4B-Q4_K_M.gguf`
- Expected size: `2740937888` bytes (~2.55 GiB)
- Expected SHA256 (Hugging Face LFS oid): `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4`
- Architecture: `qwen35` (GGUF; verify runtime support in Phase 2 before serving)
- Context length (model metadata): 262144 (Phase 2 default will be conservative, e.g. 8192)

## Download instructions
From `maya-llm-factory/`:

```bash
# Download coding model (Granite 4.2 3B Q4_K_M)
bash scripts/download_coder.sh

# Download general model (Qwen3.5 4B Q4_K_M)
bash scripts/download_general.sh
```

Script behavior:
- Resumable downloads (`curl -C -` / `wget -c`)
- Skips re-download if a valid file already exists (checksum+size match)
- Refuses to overwrite an invalid existing file unless `FORCE_REDOWNLOAD=1`
- Retry mechanism (`MAX_RETRIES`, default 3)
- Verifies SHA256 and file size after download

## Model verification
```bash
# Verify both models against expected SHA256 + size
bash scripts/verify_models.sh

# Print checksums/sizes for any model files present
bash scripts/calculate_checksums.sh
```

Manual verification:
```bash
sha256sum models/coder/granite-4.2-3b-Q4_K_M.gguf
sha256sum models/general/Qwen3.5-4B-Q4_K_M.gguf
```

## Configuration
- `configs/coder.yaml` — maya-coder (Granite) settings
- `configs/general.yaml` — maya-general (Qwen3.5) settings

Each config contains model ID, filename/path, quantization, context length, runtime settings (llama.cpp), CPU/memory defaults, download source, license, and expected checksum. No secrets.

## Runtime requirements (Phase 2, not executed now)
- `llama.cpp` (`llama-server`) compatible with Granite GGUF and Qwen3.5 GGUF
- CPU-only operation supported (2 OCPU target)
- Recommended: lazy loading / safe model switching (do not keep both models loaded under RAM pressure)
- See `docs/LLAMA_CPP_INTEGRATION.md`

## Security
- `*.gguf`, `.env`, secrets, logs, and temp files are gitignored.
- No API keys/tokens are stored in the repo.
- Model directories and management endpoints must never be exposed publicly.
- Phase 1 does not start servers or open ports.

## Tests (Phase 1)
Run from `maya-llm-factory/`:
```bash
python3 tests/validate_phase1.py
bash -n scripts/download_coder.sh scripts/download_general.sh scripts/verify_models.sh scripts/calculate_checksums.sh
```

Phase 1 tests cover config/script/static checks. Actual model inference tests require model files + a runtime and are Phase 2.

## Confirmed reserved ports (VPS audit approved)
- `maya-coder` (`maya-coder` API): `127.0.0.1:9001`
- `maya-general` (`maya-general` API): `127.0.0.1:9002`

Old placeholders `8001/8002` are not used.

## Phase 2 scaffolding (prepared, NOT executed)
Phase 2 code/docs/templates are prepared in this repo. **No models were run, no servers started, no ports bound, no system packages installed, no VPS services changed.**

Included:
- Two independent OpenAI-compatible FastAPI services: `api/coder/app.py` (`maya-coder`) and `api/general/app.py` (`maya-general`)
- Shared runtime core: config loading, bearer auth, structured JSON logging, RAM monitor, llama.cpp process manager, lazy loading + exclusive model lock (safe switching)
- Endpoints: `/health`, `/health/model`, `/v1/models`, `/v1/chat/completions` (streaming + non-streaming), `/v1/status`
- Env examples: `configs/env/coder.env.example`, `configs/env/general.env.example` (no secrets)
- systemd templates (render only): `systemd/*.service.template`, `scripts/deploy/render_systemd_units.sh`
- Deployment helpers: `scripts/run_coder.sh`, `scripts/run_general.sh`, `scripts/deploy/check_ports.sh`
- Bench/tests: `scripts/bench/benchmark_api.py`, `scripts/bench/benchmark_resources.sh`, `tests/phase2/test_api.py`, `tests/phase2/test_phase2_static.py`
- Runbook: `docs/PHASE2_RUNBOOK.md`

## Future deployment phases (planned)
- **Phase 2 (operator-run)**: install/validate compatible llama.cpp build, run local inference tests per model, benchmark CPU/RAM/latency, start APIs on audited reserved ports.
- **Phase 3**: harden deployment (reverse proxy/auth/rate limits/log rotation) using existing infrastructure only.
- **Phase 4**: supervised services, auto-restart, monitoring (operator-approved install).
- **Phase 5**: independent LoRA/QLoRA training pipelines (data collection, eval, checkpoint/resume, rollback; never auto-deploy weaker model).

## Status note
Model binaries are intentionally not committed. Download status must be confirmed by running `scripts/verify_models.sh` after downloads complete.
