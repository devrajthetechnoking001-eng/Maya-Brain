# llama.cpp Integration (Phase 1 preparation only)

Phase 1 does **not** install or run llama.cpp. This document describes the planned integration for Phase 2+.

## Why llama.cpp
- Lightweight CPU inference for GGUF models.
- Supports OpenAI-compatible `llama-server`.
- Works well for quantized Q4_K_M models on CPU-only VPS (2 OCPU / 12GB RAM).

## Planned runtime
- Engine: `llama-server` (llama.cpp)
- One process per model (separate ports, separate configs, separate logs)
- Bind to `127.0.0.1` only; public access via existing reverse proxy/tunnel (only if already configured and safe)

## Planned commands (examples, DO NOT run in Phase 1)

### Coding brain (maya-coder)
```bash
/home/rai/projects/llama.cpp/build/bin/llama-server \
  -m models/coder/granite-4.2-3b-Q4_K_M.gguf \
  --host 127.0.0.1 --port 9001 \
  -c 8192 -t 2 --parallel 1 \
  --alias maya-coder \
  --log-file logs/coder.log
```

### General brain (maya-general)
```bash
/home/rai/projects/llama.cpp/build/bin/llama-server \
  -m models/general/Qwen3.5-4B-Q4_K_M.gguf \
  --host 127.0.0.1 --port 9002 \
  -c 8192 -t 2 --parallel 1 \
  --alias maya-general \
  --log-file logs/general.log
```

## Safe model switching (RAM pressure)
- Do **not** load both models simultaneously when RAM is tight.
- Use lazy loading: start/load a model only on request.
- Before loading the other model, stop/unload the current one and confirm RAM headroom.
- Keep a health check that reports `loaded`/`unloaded` and memory usage.

## API shape (Phase 2 target)
- OpenAI-compatible endpoints via `llama-server`: `/v1/chat/completions`, `/v1/models`, `/health`
- Separate model IDs: `maya-coder`, `maya-general`
- Separate API keys / scoped access per service (secrets stored outside git)
- Streaming enabled (`stream: true`)

## Security notes
- Never expose model directories, secrets, or management endpoints publicly.
- Bind services to localhost; expose only through authenticated reverse proxy.
- Keep API keys in environment/secret files excluded by `.gitignore`.
