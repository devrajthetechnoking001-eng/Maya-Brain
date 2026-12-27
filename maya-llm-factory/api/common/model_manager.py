from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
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
        self._lock_owner_token: Optional[str] = None
        self._stop_event = threading.Event()
        self._idle_thread: Optional[threading.Thread] = None

    def start_idle_monitor(self) -> None:
        if self.cfg.unload_after_seconds <= 0:
            return
        if self._idle_thread and self._idle_thread.is_alive():
            return
        self._stop_event.clear()
        self._idle_thread = threading.Thread(
            target=self._idle_loop,
            daemon=True,
            name=f"idle-{self.cfg.model_id}",
        )
        self._idle_thread.start()

    def stop_idle_monitor(self) -> None:
        self._stop_event.set()
        t = self._idle_thread
        if t and t.is_alive():
            t.join(timeout=5)
        if t and not t.is_alive():
            self._idle_thread = None

    def _idle_loop(self) -> None:
        while not self._stop_event.wait(15):
            try:
                self._unload_if_idle()
            except Exception as e:
                self.logger.warning(f"idle unload check failed: {e}", extra={"model_id": self.cfg.model_id})

    def _unload_if_idle(self) -> None:
        with self._lock:
            self._reconcile_process_state_locked()
            if not self.server.is_running():
                return
            if self._state.last_used_ts is None:
                return
            idle = time.time() - self._state.last_used_ts
            if idle >= self.cfg.unload_after_seconds:
                self.logger.info("unloading idle model", extra={"model_id": self.cfg.model_id})
                self.unload(reason="idle-timeout")

    def _make_owner_token(self) -> str:
        return f"{self.cfg.service_name}:{self.cfg.model_id}:{os.getpid()}:{time.time_ns()}"

    def _lock_metadata(self) -> Dict[str, Any]:
        return {
            "model_id": self.cfg.model_id,
            "pid": os.getpid(),
            "service_name": self.cfg.service_name,
            "token": self._lock_owner_token,
            "ts": time.time(),
        }

    def _write_lock_owner(self) -> None:
        if self._lock_fd is None:
            return
        payload = json.dumps(self._lock_metadata(), ensure_ascii=False).encode("utf-8")
        # Write to the SAME inode we hold the flock on (do not replace the file).
        os.ftruncate(self._lock_fd, 0)
        os.lseek(self._lock_fd, 0, os.SEEK_SET)
        os.write(self._lock_fd, payload)
        os.fsync(self._lock_fd)
        try:
            os.chmod(self.cfg.lock_file, 0o600)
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

    def _read_lock_owner_data(self) -> Optional[Dict[str, Any]]:
        try:
            text = self.cfg.lock_file.read_text(encoding="utf-8").strip()
            if not text:
                return None
            data = json.loads(text)
            if isinstance(data, dict):
                return data
            return None
        except Exception:
            return None

    def _acquire_exclusive_lock(self) -> None:
        if not self.cfg.exclusive_model_lock:
            return
        self.cfg.lock_file.parent.mkdir(parents=True, exist_ok=True)
        # Create/open lock file with restrictive permissions.
        fd = os.open(str(self.cfg.lock_file), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                os.fchmod(fd, 0o600)
            except Exception:
                pass
            import fcntl  # Linux

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            owner = self._read_lock_owner()
            os.close(fd)
            raise RuntimeError(
                f"Another model is currently loaded (exclusive lock busy). {owner}. "
                "Unload the other model before loading this one."
            )
        except Exception:
            os.close(fd)
            raise

        self._lock_fd = fd
        self._lock_owner_token = self._make_owner_token()
        try:
            self._write_lock_owner()
        except Exception:
            # If we cannot record ownership metadata, do not proceed with ambiguous ownership.
            try:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
            self._lock_fd = None
            self._lock_owner_token = None
            raise

    def _read_lock_owner_data_from_fd(self, fd: int) -> Optional[Dict[str, Any]]:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 65536)
            if not raw:
                return None
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict):
                return data
            return None
        except Exception:
            return None

    def _drop_exclusive_lock_fd(self) -> None:
        """Unlock/close our local fd without touching lock metadata."""
        if self._lock_fd is None:
            return
        fd = self._lock_fd
        try:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            os.close(fd)
        except Exception:
            pass
        self._lock_fd = None
        self._lock_owner_token = None

    def _release_exclusive_lock(self) -> None:
        if self._lock_fd is None:
            return
        fd = self._lock_fd
        owner_token = self._lock_owner_token
        try:
            # Clear metadata only when the stored owner token exactly matches our non-null token.
            # Never clear metadata when missing or owned by another process.
            if owner_token is not None:
                try:
                    data = self._read_lock_owner_data_from_fd(fd)
                    stored_token = data.get("token") if isinstance(data, dict) else None
                    if isinstance(stored_token, str) and stored_token == owner_token:
                        os.ftruncate(fd, 0)
                        os.lseek(fd, 0, os.SEEK_SET)
                        os.fsync(fd)
                        try:
                            os.fchmod(fd, 0o600)
                        except Exception:
                            pass
                except Exception:
                    # Do not overwrite/clear metadata on ambiguous ownership or read errors.
                    pass
            try:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:
                pass
        finally:
            try:
                os.close(fd)
            except Exception:
                pass
            self._lock_fd = None
            self._lock_owner_token = None

    def _owns_exclusive_lock(self) -> bool:
        if not self.cfg.exclusive_model_lock:
            return True
        if self._lock_fd is None or self._lock_owner_token is None:
            return False
        data = self._read_lock_owner_data_from_fd(self._lock_fd)
        if not isinstance(data, dict):
            # We hold the fd and know our token, but metadata is missing/unreadable.
            # Treat as owned for OS-lock lifecycle so we can clean up our own fd.
            # _release_exclusive_lock() will NOT clear missing metadata.
            return True
        stored_token = data.get("token")
        if isinstance(stored_token, str) and stored_token:
            return stored_token == self._lock_owner_token
        # Legacy metadata without token: only accept if it clearly matches this process/model.
        return data.get("pid") == os.getpid() and data.get("model_id") == self.cfg.model_id

    def _reconcile_process_state_locked(self) -> None:
        """Handle unexpected server exits safely."""
        if self._state.loaded and not self.server.is_running():
            exit_code = None
            try:
                st = self.server.status()
                exit_code = st.exit_code
            except Exception:
                pass
            self.logger.warning(
                f"llama-server process is not running (unexpected exit); reconciling state (exit_code={exit_code})",
                extra={"model_id": self.cfg.model_id},
            )
            # Ensure child resources are cleaned up.
            try:
                self.server.stop()
            except Exception:
                pass
            self._state.loaded = False
            self._state.pid = None
            self._state.last_error = self._state.last_error or f"llama-server exited unexpectedly (exit_code={exit_code})"
            # Release lock only if we own it. Never clear another process's lock metadata.
            if self._owns_exclusive_lock():
                self._release_exclusive_lock()
            elif self._lock_fd is not None:
                # Held fd but metadata ownership is ambiguous/foreign; drop local fd without touching metadata.
                self._drop_exclusive_lock_fd()

    def ensure_loaded(self) -> None:
        with self._lock:
            self._reconcile_process_state_locked()
            if self.server.is_running():
                # Ownership check when server is already running.
                if self.cfg.exclusive_model_lock and not self._owns_exclusive_lock():
                    # A running server without owned lock is unsafe; stop it.
                    self.logger.error(
                        "model server is running but exclusive lock ownership is not held; stopping server",
                        extra={"model_id": self.cfg.model_id},
                    )
                    try:
                        self.server.stop()
                    finally:
                        self._state.loaded = False
                        self._state.pid = None
                        if self._lock_fd is not None:
                            # Drop local fd only; never clear another owner's metadata.
                            self._drop_exclusive_lock_fd()
                    raise RuntimeError("Refusing to use a running model without exclusive lock ownership")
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
                    f"Insufficient free RAM after lock acquisition. available={snap.available_mb}MB "
                    f"required_min_free={self.cfg.min_free_ram_mb}MB"
                )

            # Defense in depth: ensure no stale local process.
            if self.server.is_running():
                raise RuntimeError("Refusing to start a second llama-server process for this service")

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
                try:
                    self.server.stop()
                except Exception as stop_err:
                    self.logger.error(
                        f"failed to stop server during load cleanup: {stop_err}",
                        extra={"model_id": self.cfg.model_id},
                    )
            finally:
                self._state.loaded = False
                self._state.pid = None
                try:
                    self._release_exclusive_lock()
                except Exception as lock_err:
                    self.logger.error(
                        f"failed to release exclusive lock during load cleanup: {lock_err}",
                        extra={"model_id": self.cfg.model_id},
                    )
            raise

    def unload(self, reason: str = "manual") -> None:
        with self._lock:
            self.logger.info(f"unloading model ({reason})", extra={"model_id": self.cfg.model_id})
            try:
                self.server.stop()
            finally:
                self._state.loaded = False
                self._state.pid = None
                self._release_exclusive_lock()

    def touch(self) -> None:
        with self._lock:
            self._state.last_used_ts = time.time()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            self._reconcile_process_state_locked()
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
                "lock_file": str(self.cfg.lock_file),
                "lock_owned": self._owns_exclusive_lock(),
            }

    def ensure_ready_for_request(self) -> None:
        self.ensure_loaded()
        self.touch()
