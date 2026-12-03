"""Bound plain-wall workers by the CPU and memory available to this process."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from splatpipe.errors import ExpectedFailure

_MIB = 1024**2
_CGROUP = Path("/sys/fs/cgroup")


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _cgroup_dirs() -> tuple[Path, ...]:
    """The current unified cgroup and its ancestors. Limits are inherited."""
    for row in _read(Path("/proc/self/cgroup")).splitlines():
        if row.startswith("0::"):
            path = _CGROUP / row.removeprefix("0::").lstrip("/")
            return (path, *(parent for parent in path.parents if parent.is_relative_to(_CGROUP)))
    return (_CGROUP,)


def usable_cpus() -> int:
    cpu_count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    limits = [cpu_count or 1]
    for directory in _cgroup_dirs():
        quota = _read(directory / "cpu.max").split()
        if len(quota) == 2 and quota[0].isdigit() and int(quota[1]) > 0:
            limits.append(max(1, int(quota[0]) // int(quota[1])))
    return min(limits)


def available_memory_mib() -> int | None:
    limits = []
    for line in _read(Path("/proc/meminfo")).splitlines():
        if line.startswith("MemAvailable:"):
            limits.append(int(line.split()[1]) * 1024)
            break
    for directory in _cgroup_dirs():
        cap = _read(directory / "memory.max")
        used = _read(directory / "memory.current")
        if cap.isdigit() and used.isdigit():
            limits.append(max(0, int(cap) - int(used)))
    if not limits:
        # Darwin has no /proc and does not expose physical pages via sysconf.
        try:
            limits.append(int(subprocess.check_output(["sysctl", "-n", "hw.memsize"],
                                                       stderr=subprocess.DEVNULL, timeout=1)))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return min(limits) // _MIB


def worker_count(cpus: int, memory_mib: int | None, maximum: int,
                 worker_mib: int, reserve_mib: int) -> int:
    if memory_mib is None:
        return 1
    capacity = (memory_mib - reserve_mib) // worker_mib
    if capacity < 1:
        raise ExpectedFailure(f"The plain-wall method needs {reserve_mib + worker_mib} MiB of "
                              f"available memory for one worker. It found {memory_mib} MiB.")
    return min(cpus, maximum, capacity)
