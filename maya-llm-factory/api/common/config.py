from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import yaml  # type: ignore
except Exception:  # pragma: no cover
    yaml = None


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    val = os.getenv(name)
    if val is None or val == "":
        return default
    return val


def _env_int(name: str, default: int) -> int:
    val = _env(name)
    if val is None:
        return default
    return int(val)


def _env_bool(name: str, default: bool) -> bool:
    val = _env(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class ServiceConfig:
    # identity
    service_name: str
    model_id: str
    role: str

    # paths
    root_dir: Path
    model_path: Path
    llama_server_bin: str
    log_file: Path
    state_dir: Path

    # network (DO NOT bind in scaffolding; used only when operator runs service)
    host: str
    port: int

    # auth
    api_key_env: str
    api_key: Optional[str]

    # runtime
    context_size: int
    threads: int
    threads_batch: int
    parallel: int
    n_gpu_layers: int
    mlock: bool
    flash_attn: bool

    # memory / switching
    max_ram_budget_mb: int
    min_free_ram_mb: int
    exclusive_model_lock: bool
    lock_file: Path
    lazy_load: bool
    unload_after_seconds: int
    request_timeout_seconds: int
    startup_timeout_seconds: int

    # metadata
    model_name: str
    quantization: str
    license: str
    source_url: str

    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def bind_address(self) -> str:
        return f"{self.host}:{self.port}"


def load_yaml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    text = path.read_text()
    if yaml is None:
        # Minimal fallback parser for simple key: value YAML used by our configs.
        # This is not a full YAML parser; production deployment should install PyYAML.
        data: Dict[str, Any] = {}
        stack: list[tuple[int, Dict[str, Any]]] = [(0, data)]
        for raw_line in text.splitlines():
            line = raw_line.rstrip()
            if not line or line.lstrip().startswith('#'):
                continue
            indent = len(line) - len(line.lstrip(' '))
            key, _, value = line.lstrip().partition(':')
            if not _:
                continue
            key = key.strip()
            value = value.strip()
            while stack and indent < stack[-1][0]:
                stack.pop()
            parent = stack[-1][1]
            if value == '':
                child: Dict[str, Any] = {}
                parent[key] = child
                stack.append((indent + 2, child))
            else:
                if value.startswith('"') and value.endswith('"'):
                    value = value[1:-1]
                elif value.startswith("'") and value.endswith("'"):
                    value = value[1:-1]
                elif value.lower() in {'true', 'false'}:
                    parent[key] = value.lower() == 'true'
                    continue
                else:
                    try:
                        if '.' in value:
                            parent[key] = float(value)
                            continue
                        parent[key] = int(value)
                        continue
                    except ValueError:
                        pass
                parent[key] = value
        return data
    return yaml.safe_load(text) or {}


def _get(d: Dict[str, Any], path: str, default: Any = None) -> Any:
    cur: Any = d
    for part in path.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def load_service_config(config_path: str | Path, root_dir: str | Path | None = None) -> ServiceConfig:
    config_path = Path(config_path).resolve()
    root = Path(root_dir).resolve() if root_dir else config_path.parents[1]
    raw = load_yaml(config_path)

    model_id = _env("MAYA_MODEL_ID", _get(raw, "model_id"))
    service_name = _env("MAYA_SERVICE_NAME", f"{model_id}-api")
    role = _env("MAYA_ROLE", _get(raw, "role", "llm"))
    model_path = Path(_env("MAYA_MODEL_PATH", str(root / _get(raw, "model.local_path", "")))).resolve()

    api_key_env = _env("MAYA_API_KEY_ENV", f"{model_id.upper().replace('-', '_')}_API_KEY")
    api_key = _env(api_key_env)

    port_default = int(_get(raw, "runtime.port", 8001))
    host_default = str(_get(raw, "runtime.host", "127.0.0.1"))

    cfg = ServiceConfig(
        service_name=service_name,
        model_id=model_id,
        role=role,
        root_dir=root,
        model_path=model_path,
        llama_server_bin=_env("MAYA_LLAMA_SERVER_BIN", _get(raw, "runtime.server_binary", "llama-server")),
        log_file=Path(_env("MAYA_LOG_FILE", str(root / _get(raw, "logging.file", f"logs/{model_id}.log")))).resolve(),
        state_dir=Path(_env("MAYA_STATE_DIR", str(root / "logs/state"))).resolve(),
        host=_env("MAYA_HOST", host_default),
        port=_env_int("MAYA_PORT", port_default),
        api_key_env=api_key_env,
        api_key=api_key,
        context_size=_env_int("MAYA_CTX_SIZE", int(_get(raw, "runtime.ctx_size", 8192))),
        threads=_env_int("MAYA_THREADS", int(_get(raw, "runtime.threads", 2))),
        threads_batch=_env_int("MAYA_THREADS_BATCH", int(_get(raw, "runtime.threads_batch", 2))),
        parallel=_env_int("MAYA_PARALLEL", int(_get(raw, "runtime.parallel", 1))),
        n_gpu_layers=_env_int("MAYA_N_GPU_LAYERS", int(_get(raw, "runtime.n_gpu_layers", 0))),
        mlock=_env_bool("MAYA_MLOCK", bool(_get(raw, "runtime.mlock", False))),
        flash_attn=_env_bool("MAYA_FLASH_ATTN", bool(_get(raw, "runtime.flash_attn", False))),
        max_ram_budget_mb=_env_int("MAYA_MAX_RAM_BUDGET_MB", int(_get(raw, "memory.max_ram_budget_mb", 4096))),
        min_free_ram_mb=_env_int("MAYA_MIN_FREE_RAM_MB", 1024),
        exclusive_model_lock=_env_bool("MAYA_EXCLUSIVE_MODEL_LOCK", True),
        lock_file=Path(_env("MAYA_LOCK_FILE", str(root / "logs/state/model.lock"))).resolve(),
        lazy_load=_env_bool("MAYA_LAZY_LOAD", bool(_get(raw, "memory.preload", False)) is False),
        unload_after_seconds=_env_int("MAYA_UNLOAD_AFTER_SECONDS", 300),
        request_timeout_seconds=_env_int("MAYA_REQUEST_TIMEOUT_SECONDS", 300),
        startup_timeout_seconds=_env_int("MAYA_STARTUP_TIMEOUT_SECONDS", 180),
        model_name=str(_get(raw, "model.name", model_id)),
        quantization=str(_get(raw, "model.quantization", "unknown")),
        license=str(_get(raw, "model.license", "unknown")),
        source_url=str(_get(raw, "model.gguf_repo_url", _get(raw, "model.download_url", ""))),
        raw=raw,
    )
    return cfg


def validate_config(cfg: ServiceConfig) -> list[str]:
    errors: list[str] = []
    if not cfg.model_id:
        errors.append("model_id is required")
    if not cfg.model_path.name:
        errors.append("model_path is required")
    if cfg.port < 1 or cfg.port > 65535:
        errors.append("port must be 1-65535")
    if cfg.context_size < 256:
        errors.append("context_size must be >= 256")
    if cfg.threads < 1:
        errors.append("threads must be >= 1")
    if cfg.parallel < 1:
        errors.append("parallel must be >= 1")
    if cfg.max_ram_budget_mb < 256:
        errors.append("max_ram_budget_mb must be >= 256")
    if cfg.min_free_ram_mb < 128:
        errors.append("min_free_ram_mb must be >= 128")
    # security checks
    if cfg.host not in {"127.0.0.1", "localhost"}:
        # not an error, but flagged by caller as warning; keep strict default
        pass
    return errors
