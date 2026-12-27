from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict


@dataclass
class MemorySnapshot:
    total_mb: int
    available_mb: int
    free_mb: int
    used_mb: int
    buffers_mb: int
    cached_mb: int

    @property
    def available_gb(self) -> float:
        return round(self.available_mb / 1024, 2)

    def to_dict(self) -> Dict[str, int | float]:
        return {
            "total_mb": self.total_mb,
            "available_mb": self.available_mb,
            "free_mb": self.free_mb,
            "used_mb": self.used_mb,
            "buffers_mb": self.buffers_mb,
            "cached_mb": self.cached_mb,
            "available_gb": self.available_gb,
        }


def read_meminfo() -> MemorySnapshot:
    """Read /proc/meminfo (Linux). Falls back safely if unavailable."""
    data: Dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if ":" not in line:
                    continue
                key, rest = line.split(":", 1)
                parts = rest.strip().split()
                if not parts:
                    continue
                # values are kB
                data[key] = int(parts[0])
    except Exception:
        # Non-Linux fallback: unknown
        return MemorySnapshot(0, 0, 0, 0, 0, 0)

    total = data.get("MemTotal", 0) // 1024
    free = data.get("MemFree", 0) // 1024
    available = data.get("MemAvailable", free) // 1024
    buffers = data.get("Buffers", 0) // 1024
    cached = data.get("Cached", 0) // 1024
    used = max(total - available, 0)
    return MemorySnapshot(
        total_mb=total,
        available_mb=available,
        free_mb=free,
        used_mb=used,
        buffers_mb=buffers,
        cached_mb=cached,
    )


def has_enough_ram(min_free_ram_mb: int, required_budget_mb: int = 0) -> tuple[bool, MemorySnapshot]:
    snap = read_meminfo()
    # If meminfo unavailable, do not block (but report unknown).
    if snap.total_mb == 0:
        return True, snap
    needed = min_free_ram_mb + required_budget_mb
    return snap.available_mb >= needed, snap


def process_rss_mb(pid: int | None = None) -> int:
    pid = pid or os.getpid()
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) // 1024  # kB -> MB
    except Exception:
        return 0
    return 0
