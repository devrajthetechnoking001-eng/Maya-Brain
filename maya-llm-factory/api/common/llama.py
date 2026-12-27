from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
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
        self._stdout_handle = None
        self.last_exit_code: Optional[int] = None
        self.last_error: Optional[str] = None

    @property
    def pid(self) -> Optional[int]:
        return self.process.pid if self.process else None

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def base_url(self) -> str:
        return f"http://{self.cfg.host}:{self.cfg.port}"

    def build_command(self) -> list[str]:
        # Only use flags verified against the actual llama-server binary (llama.cpp).
        # Verified supported: -m, --host, --port, -c/--ctx-size, -t/--threads,
        # -tb/--threads-batch, --parallel/-np, -ngl/--gpu-layers, --alias/-a,
        # -fa/--flash-attn [on|off|auto].
        cmd = [
            self.cfg.llama_server_bin,
            "-m",
            str(self.cfg.model_path),
            "--host",
            self.cfg.host,
            "--port",
            str(self.cfg.port),
            "-c",
            str(self.cfg.context_size),
            "-t",
            str(self.cfg.threads),
            "-tb",
            str(self.cfg.threads_batch),
            "--parallel",
            str(self.cfg.parallel),
            "-ngl",
            str(self.cfg.n_gpu_layers),
            "--alias",
            self.cfg.model_id,
        ]

        # flash-attn takes a value in this llama-server build (on|off|auto). Do not pass bare flag.
        if self.cfg.flash_attn:
            cmd.extend(["--flash-attn", "on"])

        # --mlock is not supported by the verified llama-server binary; do not pass it.
        if self.cfg.mlock:
            self.logger.warning(
                "mlock requested but --mlock is not supported by the verified llama-server binary; ignoring",
                extra={"model_id": self.cfg.model_id},
            )

        return cmd

    def _close_stdout_handle(self) -> None:
        if self._stdout_handle is None:
            return
        try:
            # Do not close if it's the same object as stderr or a system stream.
            if not self._stdout_handle.closed:
                self._stdout_handle.close()
        except Exception:
            pass
        finally:
            self._stdout_handle = None

    def start(self) -> None:
        if self.is_running():
            return
        if not self.cfg.model_path.exists():
            raise FileNotFoundError(f"Model file not found: {self.cfg.model_path}")

        cmd = self.build_command()
        self.logger.info("starting llama-server", extra={"model_id": self.cfg.model_id})
        self.cfg.log_file.parent.mkdir(parents=True, exist_ok=True)
        stdout = open(self.cfg.log_file, "a", encoding="utf-8")
        self._stdout_handle = stdout
        stderr = stdout
        try:
            # NOTE: This starts a local process when called by the operator-run service.
            # It is not executed during automated tests.
            self.process = subprocess.Popen(  # noqa: S603
                cmd,
                stdout=stdout,
                stderr=stderr,
                text=True,
            )
            self.started_at = time.time()
            self.last_exit_code = None
            self.last_error = None
            self._wait_for_health(self.cfg.startup_timeout_seconds)
        except Exception as e:
            self.last_error = str(e)
            proc = self.process
            # Ensure startup failure always terminates/cleans up child process.
            try:
                self._terminate_process(timeout_seconds=10, reason="startup-failure")
            except Exception as term_err:
                # Never discard a live child process reference.
                self.last_error = f"{e}; cleanup failed: {term_err}"
                raise term_err from e
            # Termination confirmed (or no process) - safe to clear.
            if proc is not None and proc.poll() is not None:
                self.last_exit_code = proc.returncode
            self.process = None
            self._close_stdout_handle()
            raise

    def _wait_for_health(self, timeout_seconds: int) -> None:
        deadline = time.time() + max(1, int(timeout_seconds))
        last_err = "not ready"
        while time.time() < deadline:
            if self.process and self.process.poll() is not None:
                self.last_exit_code = self.process.returncode
                raise RuntimeError(
                    f"llama-server exited early with code {self.process.returncode}: {last_err}"
                )
            ok, detail = self.health_check()
            if ok:
                self.logger.info("llama-server healthy", extra={"model_id": self.cfg.model_id})
                return
            last_err = detail
            time.sleep(1)
        # Timeout: terminate the child process to avoid orphan.
        self.last_error = f"health timeout: {last_err}"
        raise TimeoutError(
            f"llama-server did not become healthy within {timeout_seconds}s: {last_err}"
        )

    def _terminate_process(self, timeout_seconds: int = 20, reason: str = "stop") -> None:
        proc = self.process
        if not proc:
            return
        if proc.poll() is None:
            self.logger.info(f"stopping llama-server ({reason})", extra={"model_id": self.cfg.model_id})
            proc.terminate()
            try:
                proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                self.logger.warning("llama-server did not exit; killing", extra={"model_id": self.cfg.model_id})
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired as kill_timeout:
                    # Never discard a live process reference.
                    self.last_error = (
                        f"llama-server did not exit after kill ({reason}); pid={proc.pid}"
                    )
                    raise RuntimeError(self.last_error) from kill_timeout
        # Capture final exit code when available.
        if proc.poll() is not None:
            self.last_exit_code = proc.returncode

    def stop(self, timeout_seconds: int = 20) -> None:
        proc = self.process
        if not proc:
            self._close_stdout_handle()
            return
        self._terminate_process(timeout_seconds=timeout_seconds, reason="stop")
        # Only reached when process is confirmed exited.
        if proc.poll() is not None:
            self.last_exit_code = proc.returncode
        self.process = None
        self._close_stdout_handle()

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
        exit_code: Optional[int] = None

        if running:
            healthy, detail = self.health_check()
            # Detect unexpected exit between checks.
            if self.process and self.process.poll() is not None:
                running = False
                healthy = False
                exit_code = self.process.returncode
                self.last_exit_code = exit_code
                detail = f"exited unexpectedly ({exit_code})"
        elif self.process and self.process.poll() is not None:
            exit_code = self.process.returncode
            self.last_exit_code = exit_code
            detail = f"exited ({exit_code})"
        else:
            exit_code = self.last_exit_code
            if exit_code is not None:
                detail = f"exited ({exit_code})"
            elif self.last_error:
                detail = f"not running: {self.last_error}"

        return ProcessStatus(
            running=running,
            pid=self.pid,
            exit_code=exit_code,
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
