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
    try:
        return int(val)
    except (TypeError, ValueError) as e:
        raise ValueError(f"Environment variable {name} must be an integer: {val!r}") from e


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

    # network (localhost-only for this deployment)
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
    if yaml is None:
        raise RuntimeError(
            "PyYAML is required for production configuration parsing. Install PyYAML (see requirements.txt)."
        )
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Config file must contain a YAML mapping/object: {path}")
    return data


def _get(d: Dict[str, Any], path: str, default: Any = None) -> Any:
    cur: Any = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _default_min_free_ram_mb(model_id: str, raw: Dict[str, Any]) -> int:
    # YAML override if present.
    yaml_val = _get(raw, "memory.min_free_ram_mb")
    if yaml_val is not None:
        return int(yaml_val)
    # Role/model defaults for this deployment.
    if model_id == "maya-coder":
        return 1536
    if model_id == "maya-general":
        return 2048
    return 1536


def _canonical_lock_file(root: Path) -> Path:
    # Both APIs must use the same exclusive lock file.
    return (root / "logs/state/model.lock").resolve()


def load_service_config(config_path: str | Path, root_dir: str | Path | None = None) -> ServiceConfig:
    config_path = Path(config_path).resolve()
    root = Path(root_dir).resolve() if root_dir else config_path.parents[1]
    raw = load_yaml(config_path)

    model_id = str(_env("MAYA_MODEL_ID", _get(raw, "model_id")) or "")
    service_name = str(_env("MAYA_SERVICE_NAME", f"{model_id}-api") or f"{model_id}-api")
    role = str(_env("MAYA_ROLE", _get(raw, "role", "llm")) or "llm")
    model_path = Path(_env("MAYA_MODEL_PATH", str(root / _get(raw, "model.local_path", "")))).resolve()

    api_key_env = str(_env("MAYA_API_KEY_ENV", f"{model_id.upper().replace('-', '_')}_API_KEY") or "MAYA_API_KEY")
    api_key = _env(api_key_env)

    port_default = int(_get(raw, "runtime.port", 8001))
    host_default = str(_get(raw, "runtime.host", "127.0.0.1"))

    min_free_default = _default_min_free_ram_mb(model_id, raw)
    lock_default = _canonical_lock_file(root)

    cfg = ServiceConfig(
        service_name=service_name,
        model_id=model_id,
        role=role,
        root_dir=root,
        model_path=model_path,
        llama_server_bin=str(_env("MAYA_LLAMA_SERVER_BIN", _get(raw, "runtime.server_binary", "llama-server"))),
        log_file=Path(_env("MAYA_LOG_FILE", str(root / _get(raw, "logging.file", f"logs/{model_id}.log")))).resolve(),
        state_dir=Path(_env("MAYA_STATE_DIR", str(root / "logs/state"))).resolve(),
        host=str(_env("MAYA_HOST", host_default)),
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
        min_free_ram_mb=_env_int("MAYA_MIN_FREE_RAM_MB", min_free_default),
        exclusive_model_lock=_env_bool("MAYA_EXCLUSIVE_MODEL_LOCK", True),
        lock_file=Path(_env("MAYA_LOCK_FILE", str(lock_default))).resolve(),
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
    if cfg.host not in {"127.0.0.1", "localhost"}:
        errors.append("host must be 127.0.0.1 or localhost for this deployment")
    if cfg.port < 1 or cfg.port > 65535:
        errors.append("port must be 1-65535")
    if cfg.context_size < 256:
        errors.append("context_size must be >= 256")
    if cfg.context_size > 262144:
        errors.append("context_size is unreasonably large (>262144)")
    if cfg.threads < 1:
        errors.append("threads must be >= 1")
    if cfg.threads_batch < 1:
        errors.append("threads_batch must be >= 1")
    if cfg.parallel < 1:
        errors.append("parallel must be >= 1")
    if cfg.n_gpu_layers < 0:
        errors.append("n_gpu_layers must be >= 0")
    if cfg.max_ram_budget_mb < 256:
        errors.append("max_ram_budget_mb must be >= 256")
    if cfg.min_free_ram_mb < 128:
        errors.append("min_free_ram_mb must be >= 128")
    if cfg.request_timeout_seconds < 1:
        errors.append("request_timeout_seconds must be >= 1")
    if cfg.startup_timeout_seconds < 1:
        errors.append("startup_timeout_seconds must be >= 1")
    if cfg.unload_after_seconds < 0:
        errors.append("unload_after_seconds must be >= 0")
    if not cfg.llama_server_bin or not str(cfg.llama_server_bin).strip():
        errors.append("llama_server_bin is required")
    # --mlock is not supported by the verified llama-server binary in this deployment.
    if cfg.mlock:
        errors.append("mlock=true is not supported by the verified llama-server binary; set mlock to false")

    # Enforce the same exclusive lock file for both APIs.
    canonical = _canonical_lock_file(cfg.root_dir)
    if not cfg.exclusive_model_lock:
        errors.append("exclusive_model_lock must be true for this deployment")
    if not cfg.lock_file:
        errors.append("lock_file is required")
    elif cfg.lock_file.resolve() != canonical:
        errors.append(
            f"lock_file must be the shared canonical lock for exclusive switching: {canonical}"
        )

    # Require API keys before production service startup.
    if not cfg.api_key or not cfg.api_key.strip():
        errors.append(f"API key is required before service startup ({cfg.api_key_env} is missing/empty)")

    # Model-specific RAM defaults/guardrails.
    if cfg.model_id == "maya-coder" and cfg.min_free_ram_mb < 1536:
        errors.append("maya-coder min_free_ram_mb must be >= 1536")
    if cfg.model_id == "maya-general" and cfg.min_free_ram_mb < 2048:
        errors.append("maya-general min_free_ram_mb must be >= 2048")

    return errors


def validate_config_safe(cfg: ServiceConfig) -> list[str]:
    """Validation that does not require secrets (for static checks)."""
    errors = validate_config(cfg)
    # remove the API key required error only
    keep: list[str] = []
    for e in errors:
        if e.startswith("API key is required before service startup"):
            continue
        keep.append(e)
    return keep
