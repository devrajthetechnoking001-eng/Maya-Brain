#!/usr/bin/env python3
"""Phase 2 static validation (no servers, no model loading, no port binding)."""
from __future__ import annotations

import compileall
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT.parent

REQUIRED = [
    "api/common/config.py",
    "api/common/auth.py",
    "api/common/logging_utils.py",
    "api/common/memory.py",
    "api/common/llama.py",
    "api/common/model_manager.py",
    "api/common/app_factory.py",
    "api/coder/app.py",
    "api/general/app.py",
    "configs/env/coder.env.example",
    "configs/env/general.env.example",
    "systemd/maya-coder.service.template",
    "systemd/maya-general.service.template",
    "scripts/deploy/render_systemd_units.sh",
    "scripts/deploy/check_ports.sh",
    "scripts/run_coder.sh",
    "scripts/run_general.sh",
    "scripts/bench/benchmark_api.py",
    "scripts/bench/benchmark_resources.sh",
    "tests/phase2/test_api.py",
    "docs/PHASE2_RUNBOOK.md",
]

FORBIDDEN_PATTERNS = [
    "ghp_",
    "BEGIN PRIVATE KEY",
    "MAYA_CODER_API_KEY=",
    "MAYA_GENERAL_API_KEY=",
]


def ok(msg):
    print(f"[PASS] {msg}")


def bad(msg):
    print(f"[FAIL] {msg}")


def main() -> int:
    failures = 0

    for rel in REQUIRED:
        p = ROOT / rel
        if p.exists():
            ok(f"exists: {rel}")
        else:
            bad(f"missing: {rel}")
            failures += 1

    # compile python files
    py_files = [
        "api/common/config.py",
        "api/common/auth.py",
        "api/common/logging_utils.py",
        "api/common/memory.py",
        "api/common/llama.py",
        "api/common/model_manager.py",
        "api/common/app_factory.py",
        "api/coder/app.py",
        "api/general/app.py",
        "tests/phase2/test_api.py",
        "tests/phase2/test_hardening.py",
        "scripts/bench/benchmark_api.py",
        "tests/phase2/test_phase2_static.py",
    ]
    for rel in py_files:
        p = ROOT / rel
        r = subprocess.run([sys.executable, "-m", "py_compile", str(p)], capture_output=True, text=True)
        if r.returncode == 0:
            ok(f"py_compile: {rel}")
        else:
            bad(f"py_compile: {rel}")
            print(r.stderr.strip())
            failures += 1

    # bash syntax
    sh_files = [
        "scripts/deploy/render_systemd_units.sh",
        "scripts/deploy/check_ports.sh",
        "scripts/run_coder.sh",
        "scripts/run_general.sh",
        "scripts/bench/benchmark_resources.sh",
    ]
    for rel in sh_files:
        p = ROOT / rel
        r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
        if r.returncode == 0:
            ok(f"bash -n: {rel}")
        else:
            bad(f"bash -n: {rel}")
            print(r.stderr.strip())
            failures += 1

    # config loading (PyYAML required for production parsing)
    sys.path.insert(0, str(ROOT))
    try:
        from api.common.config import load_service_config, validate_config_safe
        coder = load_service_config(ROOT / "configs/coder.yaml", root_dir=ROOT)
        general = load_service_config(ROOT / "configs/general.yaml", root_dir=ROOT)
        for name, cfg in [("coder", coder), ("general", general)]:
            errs = validate_config_safe(cfg)
            if errs:
                bad(f"config validation {name}: {errs}")
                failures += 1
            else:
                ok(f"config validation: {name}")
        if coder.model_id == "maya-coder":
            ok("coder model_id is maya-coder")
        else:
            bad(f"coder model_id unexpected: {coder.model_id}")
            failures += 1
        if general.model_id == "maya-general":
            ok("general model_id is maya-general")
        else:
            bad(f"general model_id unexpected: {general.model_id}")
            failures += 1
        if coder.port != general.port:
            ok(f"ports are separate ({coder.port} vs {general.port})")
        else:
            bad("coder/general ports are the same")
            failures += 1
        if coder.api_key_env != general.api_key_env:
            ok(f"separate api key env vars ({coder.api_key_env} vs {general.api_key_env})")
        else:
            bad("api key env vars are not separate")
            failures += 1
    except Exception as e:
        bad(f"config import/load failed: {e}")
        failures += 1

    # secret scan (simple)
    scan_paths = list((ROOT / "api").rglob("*.py")) + list((ROOT / "configs").rglob("*")) + list((ROOT / "systemd").rglob("*")) + list((ROOT / "scripts").rglob("*")) + list((ROOT / "docs").rglob("*.md"))
    for p in scan_paths:
        if not p.is_file():
            continue
        try:
            text = p.read_text(errors="ignore")
        except Exception:
            continue
        for pat in FORBIDDEN_PATTERNS:
            # Allow env var name in code/docs but not actual assigned secrets.
            if pat in ("MAYA_CODER_API_KEY=", "MAYA_GENERAL_API_KEY="):
                # flag only if it looks like a real value assignment (not empty/example)
                for line in text.splitlines():
                    if line.strip().startswith(pat) and line.strip() != pat and "change-me" not in line.lower() and "example" not in line.lower():
                        bad(f"possible secret assignment in {p.relative_to(ROOT)}: {pat}")
                        failures += 1
                continue
            if pat in text:
                bad(f"forbidden pattern '{pat}' in {p.relative_to(ROOT)}")
                failures += 1
    ok("secret scan completed")

    # env examples contain placeholders only
    for rel in ["configs/env/coder.env.example", "configs/env/general.env.example"]:
        text = (ROOT / rel).read_text()
        if "change-me" in text.lower() or "# MAYA_" in text:
            ok(f"env example looks like placeholder-only: {rel}")
        else:
            bad(f"env example missing placeholder markers: {rel}")
            failures += 1

    print()
    if failures:
        print(f"RESULT: FAIL ({failures} failures)")
        return 1
    print("RESULT: PASS (Phase 2 static checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
