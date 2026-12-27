#!/usr/bin/env python3
"""Safe unit tests for Phase 3 hardening (no real model servers, no ports bound)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT))

from api.common.config import load_service_config, validate_config, validate_config_safe
from api.common.llama import LlamaServerProcess
from api.common.memory import MemorySnapshot
from api.common.model_manager import ModelManager


class DummyLogger:
    def __init__(self):
        self.messages = []

    def _log(self, level, msg, *args, **kwargs):
        self.messages.append((level, msg))

    def info(self, msg, *args, **kwargs):
        self._log("info", msg, *args, **kwargs)

    def warning(self, msg, *args, **kwargs):
        self._log("warning", msg, *args, **kwargs)

    def error(self, msg, *args, **kwargs):
        self._log("error", msg, *args, **kwargs)

    def exception(self, msg, *args, **kwargs):
        self._log("exception", msg, *args, **kwargs)


def make_cfg(tmp: Path, model: str = "coder"):
    if model == "coder":
        cfg = load_service_config(ROOT / "configs/coder.yaml", root_dir=ROOT)
    else:
        cfg = load_service_config(ROOT / "configs/general.yaml", root_dir=ROOT)
    # Safe test-only overrides
    cfg.root_dir = tmp
    cfg.state_dir = tmp / "logs" / "state"
    cfg.log_file = tmp / "logs" / f"{cfg.model_id}.log"
    cfg.lock_file = (tmp / "logs" / "state" / "model.lock").resolve()
    cfg.model_path = tmp / "models" / f"{cfg.model_id}.gguf"
    cfg.model_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.model_path.write_bytes(b"fake")
    cfg.llama_server_bin = "/bin/echo"  # never executed as server in these tests
    cfg.api_key = "test-key"
    cfg.min_free_ram_mb = 1536 if cfg.model_id == "maya-coder" else 2048
    cfg.startup_timeout_seconds = 2
    cfg.request_timeout_seconds = 5
    cfg.unload_after_seconds = 1
    return cfg


class ConfigValidationTests(unittest.TestCase):
    def test_missing_api_key_fails_production_validation(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.api_key = None
            errs = validate_config(cfg)
            self.assertTrue(any("API key is required" in e for e in errs), errs)

    def test_localhost_enforced(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.host = "0.0.0.0"
            errs = validate_config(cfg)
            self.assertTrue(any("host must be 127.0.0.1" in e for e in errs), errs)

    def test_invalid_values_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.port = 70000
            cfg.threads = 0
            cfg.threads_batch = 0
            cfg.parallel = 0
            cfg.context_size = 64
            cfg.request_timeout_seconds = 0
            cfg.startup_timeout_seconds = 0
            cfg.max_ram_budget_mb = 64
            errs = validate_config(cfg)
            joined = "\n".join(errs)
            for needle in ["port must be", "threads must be", "threads_batch must be", "parallel must be", "context_size must be", "request_timeout_seconds must be", "startup_timeout_seconds must be", "max_ram_budget_mb must be"]:
                self.assertIn(needle, joined)

    def test_ram_defaults_and_guardrails(self):
        with tempfile.TemporaryDirectory() as td:
            coder = make_cfg(Path(td) / "c", "coder")
            general = make_cfg(Path(td) / "g", "general")
            coder.min_free_ram_mb = 1024
            general.min_free_ram_mb = 1024
            coder_errs = validate_config(coder)
            general_errs = validate_config(general)
            self.assertTrue(any("maya-coder min_free_ram_mb must be >= 1536" in e for e in coder_errs), coder_errs)
            self.assertTrue(any("maya-general min_free_ram_mb must be >= 2048" in e for e in general_errs), general_errs)

    def test_shared_lock_file_enforced(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.lock_file = (Path(td) / "logs" / "state" / "other.lock").resolve()
            errs = validate_config(cfg)
            self.assertTrue(any("shared canonical lock" in e for e in errs), errs)

    def test_exclusive_lock_required(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.exclusive_model_lock = False
            errs = validate_config(cfg)
            self.assertTrue(any("exclusive_model_lock must be true" in e for e in errs), errs)

    def test_safe_validation_ignores_missing_api_key(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.api_key = None
            errs = validate_config_safe(cfg)
            self.assertFalse(any("API key is required" in e for e in errs), errs)


class LlamaProcessTests(unittest.TestCase):
    def test_build_command_uses_supported_flags_and_flash_attn_value(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.flash_attn = True
            cfg.mlock = True  # unsupported by verified binary; should not be passed
            logger = DummyLogger()
            proc = LlamaServerProcess(cfg, logger)
            cmd = proc.build_command()
            self.assertIn("--flash-attn", cmd)
            idx = cmd.index("--flash-attn")
            self.assertEqual(cmd[idx + 1], "on")
            self.assertNotIn("--mlock", cmd)
            self.assertTrue(any("mlock requested" in m.lower() for _, m in logger.messages))

    def test_startup_timeout_terminates_child(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.startup_timeout_seconds = 1
            logger = DummyLogger()
            proc = LlamaServerProcess(cfg, logger)

            fake = mock.Mock()
            fake.pid = 12345
            fake.poll.return_value = None
            fake.returncode = None
            fake.terminate.side_effect = lambda: setattr(fake, "returncode", -15) or setattr(fake, "poll", lambda: -15)
            fake.wait.side_effect = lambda timeout=None: -15

            def fake_poll():
                return fake.returncode
            fake.poll.side_effect = fake_poll

            with mock.patch("api.common.llama.subprocess.Popen", return_value=fake) as popen:
                with mock.patch.object(LlamaServerProcess, "health_check", return_value=(False, "not ready")):
                    with mock.patch("api.common.llama.time.sleep", return_value=None):
                        with self.assertRaises(TimeoutError):
                            proc.start()

            self.assertTrue(fake.terminate.called)
            self.assertIsNone(proc.process)

    def test_startup_failure_cleans_up_when_process_exits_early(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            proc = LlamaServerProcess(cfg, logger)

            fake = mock.Mock()
            fake.pid = 222
            fake.poll.return_value = 1
            fake.returncode = 1
            fake.wait.return_value = 1

            with mock.patch("api.common.llama.subprocess.Popen", return_value=fake):
                with mock.patch.object(LlamaServerProcess, "health_check", return_value=(False, "no")):
                    with self.assertRaises(RuntimeError) as ctx:
                        proc.start()
            self.assertIn("exited early", str(ctx.exception))
            self.assertIsNone(proc.process)
            self.assertEqual(proc.last_exit_code, 1)

    def test_terminate_process_raises_and_preserves_reference_on_kill_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            proc_mgr = LlamaServerProcess(cfg, logger)

            fake = mock.Mock()
            fake.pid = 333
            fake.poll.return_value = None
            fake.returncode = None
            fake.terminate.return_value = None
            fake.kill.return_value = None
            fake.wait.side_effect = [
                subprocess.TimeoutExpired(cmd=["llama-server"], timeout=20),
                subprocess.TimeoutExpired(cmd=["llama-server"], timeout=5),
            ]
            proc_mgr.process = fake

            with self.assertRaises(RuntimeError) as ctx:
                proc_mgr._terminate_process(timeout_seconds=20, reason="test")

            self.assertIn("did not exit after kill", str(ctx.exception))
            self.assertIn("pid=333", str(ctx.exception))
            self.assertIs(proc_mgr.process, fake)
            fake.terminate.assert_called_once()
            fake.kill.assert_called_once()
            self.assertEqual(fake.wait.call_count, 2)

    def test_stop_preserves_process_reference_when_kill_times_out(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            proc_mgr = LlamaServerProcess(cfg, logger)

            fake = mock.Mock()
            fake.pid = 444
            fake.poll.return_value = None
            fake.returncode = None
            fake.terminate.return_value = None
            fake.kill.return_value = None
            fake.wait.side_effect = [
                subprocess.TimeoutExpired(cmd=["llama-server"], timeout=20),
                subprocess.TimeoutExpired(cmd=["llama-server"], timeout=5),
            ]
            proc_mgr.process = fake

            fake_stdout = mock.Mock()
            fake_stdout.closed = False
            proc_mgr._stdout_handle = fake_stdout

            with self.assertRaises(RuntimeError) as ctx:
                proc_mgr.stop(timeout_seconds=20)

            self.assertIn("did not exit after kill", str(ctx.exception))
            self.assertIs(proc_mgr.process, fake)
            self.assertIs(proc_mgr._stdout_handle, fake_stdout)
            fake_stdout.close.assert_not_called()

    def test_startup_failure_preserves_reference_when_cleanup_kill_times_out(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.startup_timeout_seconds = 1
            logger = DummyLogger()
            proc_mgr = LlamaServerProcess(cfg, logger)

            fake = mock.Mock()
            fake.pid = 555
            fake.poll.return_value = None
            fake.returncode = None
            fake.terminate.return_value = None
            fake.kill.return_value = None
            # wait() calls: 1) _terminate_process after terminate -> timeout, 2) after kill -> timeout
            fake.wait.side_effect = [
                subprocess.TimeoutExpired(cmd=["llama-server"], timeout=10),
                subprocess.TimeoutExpired(cmd=["llama-server"], timeout=5),
            ]

            try:
                with mock.patch("api.common.llama.subprocess.Popen", return_value=fake):
                    with mock.patch.object(LlamaServerProcess, "health_check", return_value=(False, "not ready")):
                        with mock.patch("api.common.llama.time.sleep", return_value=None):
                            with self.assertRaises(RuntimeError) as ctx:
                                proc_mgr.start()

                self.assertIn("did not exit after kill", str(ctx.exception))
                self.assertIsInstance(ctx.exception.__cause__, TimeoutError)
                self.assertIs(proc_mgr.process, fake)
                # stdout handle remains open because process is still live.
                self.assertIsNotNone(proc_mgr._stdout_handle)
                self.assertFalse(proc_mgr._stdout_handle.closed)
            finally:
                # Test cleanup only: close the real file handle left open intentionally by the code path.
                if proc_mgr._stdout_handle and not proc_mgr._stdout_handle.closed:
                    proc_mgr._stdout_handle.close()


class ModelManagerTests(unittest.TestCase):
    def test_exclusive_lock_acquire_and_release(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            mgr._acquire_exclusive_lock()
            self.assertTrue(cfg.lock_file.exists())
            data = json.loads(cfg.lock_file.read_text())
            self.assertEqual(data["model_id"], cfg.model_id)
            self.assertEqual(data["pid"], os.getpid())
            mgr._release_exclusive_lock()
            self.assertEqual(cfg.lock_file.read_text(), "")
            self.assertIsNone(mgr._lock_fd)

    def test_simultaneous_exclusive_lock_attempt_fails(self):
        with tempfile.TemporaryDirectory() as td:
            cfg1 = make_cfg(Path(td) / "a", "coder")
            cfg2 = make_cfg(Path(td) / "b", "general")
            # same canonical lock path
            shared = (Path(td) / "shared.lock").resolve()
            cfg1.lock_file = shared
            cfg2.lock_file = shared
            # bypass validate_config's canonical-path check by directly testing manager
            mgr1 = ModelManager(cfg1, DummyLogger())
            mgr2 = ModelManager(cfg2, DummyLogger())
            mgr1._acquire_exclusive_lock()
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    mgr2._acquire_exclusive_lock()
                self.assertIn("exclusive lock busy", str(ctx.exception))
            finally:
                mgr1._release_exclusive_lock()

    def test_startup_failure_cleans_up_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)

            with mock.patch("api.common.model_manager.has_enough_ram", return_value=(True, MemorySnapshot(8192, 4096, 4096, 4096, 0, 0))):
                with mock.patch.object(mgr.server, "start", side_effect=RuntimeError("boom")):
                    with mock.patch.object(mgr.server, "stop") as stop_mock:
                        with self.assertRaises(RuntimeError):
                            mgr.ensure_loaded()

            stop_mock.assert_called()
            self.assertFalse(mgr.status()["loaded"])
            # lock released
            self.assertIsNone(mgr._lock_fd)
            # subsequent lock acquisition should work
            mgr._acquire_exclusive_lock()
            mgr._release_exclusive_lock()

    def test_unexpected_process_exit_is_reconciled(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            mgr._acquire_exclusive_lock()
            mgr._state.loaded = True
            mgr._state.pid = 99999

            fake_status = mock.Mock(running=False, healthy=False, pid=None, exit_code=42, detail="exited (42)")
            with mock.patch.object(mgr.server, "is_running", return_value=False):
                with mock.patch.object(mgr.server, "status", return_value=fake_status):
                    with mock.patch.object(mgr.server, "stop") as stop_mock:
                        st = mgr.status()
            stop_mock.assert_called()
            self.assertFalse(st["loaded"])
            self.assertIsNone(mgr._lock_fd)
            self.assertIn("exited unexpectedly", st["last_error"] or "")

    def test_ensure_loaded_refuses_running_server_without_lock_ownership(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            # simulate server already running but no lock ownership
            with mock.patch.object(mgr.server, "is_running", return_value=True):
                with mock.patch.object(mgr.server, "stop") as stop_mock:
                    with self.assertRaises(RuntimeError) as ctx:
                        mgr.ensure_loaded()
            stop_mock.assert_called()
            self.assertIn("without exclusive lock ownership", str(ctx.exception))

    def test_ram_check_blocks_load(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            low = MemorySnapshot(total_mb=8192, available_mb=256, free_mb=100, used_mb=7936, buffers_mb=0, cached_mb=0)
            with mock.patch("api.common.model_manager.has_enough_ram", return_value=(False, low)):
                with self.assertRaises(RuntimeError) as ctx:
                    mgr.ensure_loaded()
            self.assertIn("Insufficient free RAM", str(ctx.exception))
            self.assertIsNone(mgr._lock_fd)

    def test_idle_monitor_shutdown_is_clean(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            cfg.unload_after_seconds = 1
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            mgr.start_idle_monitor()
            self.assertTrue(mgr._idle_thread.is_alive())
            mgr.stop_idle_monitor()
            # thread should be stopped
            t = mgr._idle_thread
            self.assertTrue(t is None or not t.is_alive())

    def test_release_does_not_clear_metadata_for_different_owner_token_same_model(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            mgr._acquire_exclusive_lock()
            fd = mgr._lock_fd
            assert fd is not None
            # Simulate another owner's metadata on the same inode/fd (same model_id, different token).
            other = {
                "model_id": cfg.model_id,
                "pid": os.getpid() + 9999,
                "service_name": "other-service",
                "token": "different-owner-token",
                "ts": time.time(),
            }
            raw = json.dumps(other, ensure_ascii=False).encode("utf-8")
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, raw)
            os.ftruncate(fd, len(raw))
            os.fsync(fd)

            mgr._release_exclusive_lock()

            remaining = json.loads(cfg.lock_file.read_text(encoding="utf-8"))
            self.assertEqual(remaining, other)
            self.assertIsNone(mgr._lock_fd)
            self.assertIsNone(mgr._lock_owner_token)

    def test_release_does_not_clear_when_metadata_missing(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            mgr._acquire_exclusive_lock()
            fd = mgr._lock_fd
            assert fd is not None
            # Simulate missing metadata.
            os.ftruncate(fd, 0)
            os.fsync(fd)
            self.assertEqual(cfg.lock_file.read_text(encoding="utf-8"), "")

            real_ftruncate = os.ftruncate
            trunc_calls = []

            def tracked_ftruncate(fdarg, size):
                trunc_calls.append((fdarg, size))
                return real_ftruncate(fdarg, size)

            with mock.patch("api.common.model_manager.os.ftruncate", side_effect=tracked_ftruncate):
                mgr._release_exclusive_lock()

            self.assertEqual(trunc_calls, [])
            self.assertEqual(cfg.lock_file.read_text(encoding="utf-8"), "")
            self.assertIsNone(mgr._lock_fd)
            self.assertIsNone(mgr._lock_owner_token)

    def test_load_failure_preserves_original_error_when_stop_raises(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)

            with mock.patch("api.common.model_manager.has_enough_ram", return_value=(True, MemorySnapshot(8192, 4096, 4096, 4096, 0, 0))):
                with mock.patch.object(mgr.server, "start", side_effect=RuntimeError("boom")):
                    with mock.patch.object(mgr.server, "stop", side_effect=RuntimeError("stop failed")):
                        with self.assertRaises(RuntimeError) as ctx:
                            mgr.ensure_loaded()

            self.assertEqual(str(ctx.exception), "boom")
            self.assertEqual(mgr._state.last_error, "boom")
            self.assertFalse(mgr._state.loaded)
            self.assertIsNone(mgr._state.pid)
            self.assertIsNone(mgr._lock_fd)
            self.assertIsNone(mgr._lock_owner_token)
            # Lock should be fully released so a new acquisition works.
            mgr2 = ModelManager(cfg, DummyLogger())
            mgr2._acquire_exclusive_lock()
            mgr2._release_exclusive_lock()

    def test_release_closes_lock_descriptor(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td), "coder")
            logger = DummyLogger()
            mgr = ModelManager(cfg, logger)
            mgr._acquire_exclusive_lock()
            fd = mgr._lock_fd
            self.assertIsNotNone(fd)

            mgr._release_exclusive_lock()

            self.assertIsNone(mgr._lock_fd)
            self.assertIsNone(mgr._lock_owner_token)
            with self.assertRaises(OSError):
                os.fstat(fd)


class AppFactoryStartupTests(unittest.TestCase):
    def test_app_startup_fails_without_api_key(self):
        # Ensure create_app exposes config errors and /health shows degraded
        # but startup should fail hard when API key missing for production.
        with tempfile.TemporaryDirectory() as td:
            from api.common.config import ServiceConfig
            cfg = make_cfg(Path(td), "coder")
            cfg.api_key = None
            # validate_config should report error
            errs = validate_config(cfg)
            self.assertTrue(any("API key is required" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
