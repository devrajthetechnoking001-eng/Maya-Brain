from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from .config import ServiceConfig


@dataclass
class ProcessStatus:
    running: bool
    pid: Optional[int]
    exit_code: Optional[int]
    healthy: bool
    detail: str = ""


class LlamaServerProcess:
    def __init__(self, cfg: ServiceConfig, logger: Any):
        self.cfg = cfg
        self.logger = logger
        self.process: Optional[subprocess.Popen[str]] = None
        self.started_at: Optional[float] = None

    @property
    def pid(self) -> Optional[int]:
        return self.process.pid if self.process else None

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def base_url(self) -> str:
        return f"http://{self.cfg.host}:{self.cfg.port}"

    def build_command(self) -> list[str]:
        cmd = [
            self.cfg.llama_server_bin,
            "-m", str(self.cfg.model_path),
            "--host", self.cfg.host,
            "--port", str(self.cfg.port),
            "-c", str(self.cfg.context_size),
            "-t", str(self.cfg.threads),
            "-tb", str(self.cfg.threads_batch),
            "--parallel", str(self.cfg.parallel),
            "-ngl", str(self.cfg.n_gpu_layers),
            "--alias", self.cfg.model_id,
        ]
        if self.cfg.mlock:
            cmd.append("--mlock")
        if self.cfg.flash_attn:
            cmd.append("--flash-attn")
        # Logging to file is handled by our service; llama-server also logs to stdout.
        return cmd

    def start(self) -> None:
        if self.is_running():
            return
        if not self.cfg.model_path.exists():
            raise FileNotFoundError(f"Model file not found: {self.cfg.model_path}")

        cmd = self.build_command()
        self.logger.info("starting llama-server", extra={"model_id": self.cfg.model_id})
        self.cfg.log_file.parent.mkdir(parents=True, exist_ok=True)
        stdout = open(self.cfg.log_file, "a", encoding="utf-8")
        stderr = stdout
        # NOTE: This starts a local process when called by the operator-run service.
        # It is not executed during scaffolding.
        self.process = subprocess.Popen(  # noqa: S603
            cmd,
            stdout=stdout,
            stderr=stderr,
            text=True,
        )
        self.started_at = time.time()
        self._wait_for_health(self.cfg.startup_timeout_seconds)

    def _wait_for_health(self, timeout_seconds: int) -> None:
        deadline = time.time() + timeout_seconds
        last_err = "not ready"
        while time.time() < deadline:
            if self.process and self.process.poll() is not None:
                raise RuntimeError(f"llama-server exited early with code {self.process.returncode}")
            ok, detail = self.health_check()
            if ok:
                self.logger.info("llama-server healthy", extra={"model_id": self.cfg.model_id})
                return
            last_err = detail
            time.sleep(1)
        raise TimeoutError(f"llama-server did not become healthy within {timeout_seconds}s: {last_err}")

    def stop(self, timeout_seconds: int = 20) -> None:
        if not self.process:
            return
        if self.process.poll() is None:
            self.logger.info("stopping llama-server", extra={"model_id": self.cfg.model_id})
            self.process.terminate()
            try:
                self.process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                self.logger.warning("llama-server did not exit; killing", extra={"model_id": self.cfg.model_id})
                self.process.kill()
                self.process.wait(timeout=5)
        self.process = None

    def health_check(self) -> tuple[bool, str]:
        url = f"{self.base_url()}/health"
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:  # noqa: S310
                body = resp.read().decode("utf-8", errors="replace")
                if 200 <= resp.status < 300:
                    return True, body[:200]
                return False, f"status={resp.status} body={body[:200]}"
        except Exception as e:
            return False, str(e)

    def status(self) -> ProcessStatus:
        running = self.is_running()
        healthy = False
        detail = "not running"
        if running:
            healthy, detail = self.health_check()
        elif self.process and self.process.poll() is not None:
            detail = f"exited ({self.process.returncode})"
        return ProcessStatus(
            running=running,
            pid=self.pid,
            exit_code=self.process.returncode if self.process else None,
            healthy=healthy,
            detail=detail,
        )

    def proxy_json(self, path: str, payload: Dict[str, Any], timeout: int) -> Dict[str, Any]:
        url = f"{self.base_url()}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))

    def open_stream(self, path: str, payload: Dict[str, Any], timeout: int):
        url = f"{self.base_url()}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/event-stream")
        return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310
