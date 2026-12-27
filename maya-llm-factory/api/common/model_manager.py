from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Optional

from .config import ServiceConfig
from .llama import LlamaServerProcess
from .memory import has_enough_ram, process_rss_mb, read_meminfo


@dataclass
class ManagerState:
    model_id: str
    loaded: bool
    pid: Optional[int]
    last_used_ts: Optional[float]
    last_loaded_ts: Optional[float]
    load_count: int
    last_error: Optional[str]


class ModelManager:
    """Lazy-loading model manager with RAM guard and cross-service exclusive lock."""

    def __init__(self, cfg: ServiceConfig, logger: Any):
        self.cfg = cfg
        self.logger = logger
        self.server = LlamaServerProcess(cfg, logger)
        self._lock = threading.RLock()
        self._state = ManagerState(
            model_id=cfg.model_id,
            loaded=False,
            pid=None,
            last_used_ts=None,
            last_loaded_ts=None,
            load_count=0,
            last_error=None,
        )
        self._lock_fd: Optional[int] = None
        self._stop_event = threading.Event()
        self._idle_thread: Optional[threading.Thread] = None

    def start_idle_monitor(self) -> None:
        if self.cfg.unload_after_seconds <= 0:
            return
        if self._idle_thread and self._idle_thread.is_alive():
            return
        self._idle_thread = threading.Thread(target=self._idle_loop, daemon=True, name=f"idle-{self.cfg.model_id}")
        self._idle_thread.start()

    def stop_idle_monitor(self) -> None:
        self._stop_event.set()

    def _idle_loop(self) -> None:
        while not self._stop_event.wait(15):
            try:
                self._unload_if_idle()
            except Exception as e:
                self.logger.warning(f"idle unload check failed: {e}", extra={"model_id": self.cfg.model_id})

    def _unload_if_idle(self) -> None:
        with self._lock:
            if not self.server.is_running():
                return
            if self._state.last_used_ts is None:
                return
            idle = time.time() - self._state.last_used_ts
            if idle >= self.cfg.unload_after_seconds:
                self.logger.info("unloading idle model", extra={"model_id": self.cfg.model_id})
                self.unload(reason="idle-timeout")

    def _acquire_exclusive_lock(self) -> None:
        if not self.cfg.exclusive_model_lock:
            return
        self.cfg.lock_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.cfg.lock_file), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            import fcntl  # Linux

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            owner = self._read_lock_owner()
            raise RuntimeError(
                f"Another model is currently loaded (exclusive lock busy). {owner}. "
                "Unload the other model before loading this one."
            )
        except Exception:
            os.close(fd)
            raise
        self._lock_fd = fd
        self._write_lock_owner()

    def _release_exclusive_lock(self) -> None:
        if self._lock_fd is None:
            return
        try:
            import fcntl

            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(self._lock_fd)
            self._lock_fd = None
        try:
            if self.cfg.lock_file.exists():
                # Leave file in place; just clear owner.
                self.cfg.lock_file.write_text("", encoding="utf-8")
        except Exception:
            pass

    def _write_lock_owner(self) -> None:
        payload = {
            "model_id": self.cfg.model_id,
            "pid": os.getpid(),
            "service_name": self.cfg.service_name,
            "ts": time.time(),
        }
        try:
            self.cfg.lock_file.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass

    def _read_lock_owner(self) -> str:
        try:
            text = self.cfg.lock_file.read_text(encoding="utf-8").strip()
            if not text:
                return "lock owner unknown"
            return f"lock owner: {text}"
        except Exception:
            return "lock owner unknown"

    def ensure_loaded(self) -> None:
        with self._lock:
            if self.server.is_running():
                self._state.loaded = True
                self._state.pid = self.server.pid
                return
            self._load()

    def _load(self) -> None:
        ok, snap = has_enough_ram(self.cfg.min_free_ram_mb, 0)
        if not ok:
            msg = (
                f"Insufficient free RAM to load model. available={snap.available_mb}MB "
                f"required_min_free={self.cfg.min_free_ram_mb}MB"
            )
            self._state.last_error = msg
            raise RuntimeError(msg)

        # Acquire exclusive cross-service lock before starting process.
        self._acquire_exclusive_lock()
        try:
            # Re-check RAM after lock acquisition.
            ok, snap = has_enough_ram(self.cfg.min_free_ram_mb, 0)
            if not ok:
                raise RuntimeError(
                    f"Insufficient free RAM after lock acquisition. available={snap.available_mb}MB"
                )
            self.server.start()
            self._state.loaded = True
            self._state.pid = self.server.pid
            self._state.last_loaded_ts = time.time()
            self._state.last_used_ts = time.time()
            self._state.load_count += 1
            self._state.last_error = None
            self.logger.info(
                "model loaded",
                extra={"model_id": self.cfg.model_id},
            )
        except Exception as e:
            self._state.last_error = str(e)
            try:
                self.server.stop()
            finally:
                self._release_exclusive_lock()
            raise

    def unload(self, reason: str = "manual") -> None:
        with self._lock:
            self.logger.info(f"unloading model ({reason})", extra={"model_id": self.cfg.model_id})
            self.server.stop()
            self._state.loaded = False
            self._state.pid = None
            self._release_exclusive_lock()

    def touch(self) -> None:
        self._state.last_used_ts = time.time()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            proc = self.server.status()
            mem = read_meminfo()
            return {
                "model_id": self.cfg.model_id,
                "service_name": self.cfg.service_name,
                "loaded": proc.running,
                "healthy": proc.healthy,
                "pid": proc.pid,
                "exit_code": proc.exit_code,
                "detail": proc.detail,
                "model_path": str(self.cfg.model_path),
                "model_exists": self.cfg.model_path.exists(),
                "lazy_load": self.cfg.lazy_load,
                "exclusive_model_lock": self.cfg.exclusive_model_lock,
                "max_ram_budget_mb": self.cfg.max_ram_budget_mb,
                "min_free_ram_mb": self.cfg.min_free_ram_mb,
                "process_rss_mb": process_rss_mb(proc.pid) if proc.pid else 0,
                "memory": mem.to_dict(),
                "last_used_ts": self._state.last_used_ts,
                "last_loaded_ts": self._state.last_loaded_ts,
                "load_count": self._state.load_count,
                "last_error": self._state.last_error,
            }

    def ensure_ready_for_request(self) -> None:
        self.ensure_loaded()
        self.touch()
