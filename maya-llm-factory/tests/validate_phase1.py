#!/usr/bin/env python3
"""Phase 1 static validation for MAYA LLM FACTORY.

Checks repository structure, config fields, scripts, and .gitignore rules.
Does NOT run models or start servers.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent

REQUIRED_DIRS = [
    "models/coder",
    "models/general",
    "configs",
    "scripts",
    "api/coder",
    "api/general",
    "tests",
    "logs",
    "training/coder",
    "training/general",
    "docs",
]

REQUIRED_FILES = [
    ".gitignore",
    "requirements.txt",
    "README.md",
    "configs/coder.yaml",
    "configs/general.yaml",
    "scripts/download_coder.sh",
    "scripts/download_general.sh",
    "scripts/verify_models.sh",
    "scripts/calculate_checksums.sh",
    "docs/LLAMA_CPP_INTEGRATION.md",
]

CODER_REQUIRED = {
    "model_id": "maya-coder",
    "filename": "granite-4.2-3b-Q4_K_M.gguf",
    "quantization": "Q4_K_M",
    "sha256": "e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5",
    "download_url": "https://huggingface.co/ibm-granite/granite-4.2-3b-GGUF/resolve/main/granite-4.2-3b-Q4_K_M.gguf",
    "license": "Apache-2.0",
}

GENERAL_REQUIRED = {
    "model_id": "maya-general",
    "filename": "Qwen3.5-4B-Q4_K_M.gguf",
    "quantization": "Q4_K_M",
    "sha256": "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
    "download_url": "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf",
    "license": "Apache-2.0",
}


def ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def bad(msg: str) -> None:
    print(f"[FAIL] {msg}")


def warn(msg: str) -> None:
    print(f"[WARN] {msg}")


def check_dirs() -> int:
    failures = 0
    for d in REQUIRED_DIRS:
        p = ROOT / d
        if p.is_dir():
            ok(f"dir exists: {d}")
        else:
            bad(f"missing dir: {d}")
            failures += 1
    return failures


def check_files() -> int:
    failures = 0
    for f in REQUIRED_FILES:
        p = ROOT / f
        if p.is_file():
            ok(f"file exists: {f}")
        else:
            bad(f"missing file: {f}")
            failures += 1
    return failures


def check_executable_scripts() -> int:
    failures = 0
    for f in ["scripts/download_coder.sh", "scripts/download_general.sh", "scripts/verify_models.sh", "scripts/calculate_checksums.sh"]:
        p = ROOT / f
        if not p.exists():
            bad(f"script missing: {f}")
            failures += 1
            continue
        mode = p.stat().st_mode
        if mode & stat.S_IXUSR:
            ok(f"script executable: {f}")
        else:
            bad(f"script not executable: {f}")
            failures += 1
    return failures


def check_config_contains(path: str, expected: dict[str, str]) -> int:
    failures = 0
    text = (ROOT / path).read_text()
    for k, v in expected.items():
        if v in text:
            ok(f"{path} contains {k}={v}")
        else:
            bad(f"{path} missing {k}={v}")
            failures += 1
    # basic separation/safety checks
    for forbidden in ["ghp_", "BEGIN PRIVATE KEY", "HF_TOKEN="]:
        if forbidden in text:
            bad(f"{path} contains forbidden secret-like string: {forbidden}")
            failures += 1
    return failures


def check_gitignore() -> int:
    failures = 0
    text = (ROOT / ".gitignore").read_text()
    for pat in ["*.gguf", ".env", "logs/", "*.log"]:
        if pat in text:
            ok(f".gitignore contains {pat}")
        else:
            bad(f".gitignore missing {pat}")
            failures += 1
    return failures


def check_no_tracked_models() -> int:
    # Ensure no gguf is tracked/staged in git index (if git repo exists)
    try:
        r = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", "*.gguf"],
            cwd=REPO,
            capture_output=True,
            text=True,
        )
        # exit 0 means a matched tracked file exists
        if r.returncode == 0 and r.stdout.strip():
            bad("A .gguf file appears tracked by git")
            print(r.stdout)
            return 1
        ok("no tracked *.gguf files detected")
        return 0
    except Exception as e:
        warn(f"could not check git tracked gguf files: {e}")
        return 0


def check_shell_syntax() -> int:
    failures = 0
    scripts = [
        "scripts/download_coder.sh",
        "scripts/download_general.sh",
        "scripts/verify_models.sh",
        "scripts/calculate_checksums.sh",
    ]
    for s in scripts:
        r = subprocess.run(["bash", "-n", str(ROOT / s)], capture_output=True, text=True)
        if r.returncode == 0:
            ok(f"bash -n OK: {s}")
        else:
            bad(f"bash -n FAILED: {s}")
            if r.stderr.strip():
                print(r.stderr.strip())
            failures += 1
    return failures


def check_model_files_present() -> None:
    # Informational only (downloads may be in progress)
    for label, rel in [
        ("coder", "models/coder/granite-4.2-3b-Q4_K_M.gguf"),
        ("general", "models/general/Qwen3.5-4B-Q4_K_M.gguf"),
    ]:
        p = ROOT / rel
        if p.exists():
            size = p.stat().st_size
            warn(f"model file present ({label}): {rel} ({size} bytes) - verify with scripts/verify_models.sh")
        else:
            warn(f"model file not present yet ({label}): {rel} (download may be pending)")


def main() -> int:
    print(f"ROOT={ROOT}")
    failures = 0
    failures += check_dirs()
    failures += check_files()
    failures += check_executable_scripts()
    failures += check_config_contains("configs/coder.yaml", CODER_REQUIRED)
    failures += check_config_contains("configs/general.yaml", GENERAL_REQUIRED)
    failures += check_gitignore()
    failures += check_no_tracked_models()
    failures += check_shell_syntax()
    check_model_files_present()
    print()
    if failures:
        print(f"RESULT: FAIL ({failures} checks failed)")
        return 1
    print("RESULT: PASS (Phase 1 static checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
