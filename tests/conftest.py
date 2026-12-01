"""Shared pytest fixtures and cgroup-aware worker sizing.

Keep heavy temporary artifacts (media, archives, large fixtures) inside ``tmp_path``
and delete them explicitly during test/module teardown rather than waiting for
session exit, especially inside containerised ``tmpfs`` ``/tmp`` mounts.
"""

from __future__ import annotations

import importlib.util
import math
import os
import pathlib


def cgroup_cpu_count() -> int:
    """Return container-aware CPU count for test worker sizing.

    Order of precedence:
    1. Explicit ``PYTEST_XDIST_WORKER_COUNT`` override (when positive integer).
    2. Linux cgroup v2 ``/sys/fs/cgroup/cpu.max`` quota/period ceiling.
    3. Process CPU affinity (``os.sched_getaffinity(0)``) or ``os.cpu_count()``.
    """
    override = os.environ.get("PYTEST_XDIST_WORKER_COUNT", "").strip()
    if override.isdigit() and int(override) > 0:
        return int(override)

    cpu_max = pathlib.Path("/sys/fs/cgroup/cpu.max")
    if cpu_max.is_file():
        parts = cpu_max.read_text(encoding="utf-8").strip().split()
        if len(parts) == 2 and parts[0] != "max":
            try:
                quota = int(parts[0])
                period = int(parts[1])
                if quota > 0 and period > 0:
                    return max(1, math.floor(quota / period))
            except ValueError:
                pass

    if hasattr(os, "sched_getaffinity"):
        try:
            return max(1, len(os.sched_getaffinity(0)))
        except OSError:
            pass
    return max(1, os.cpu_count() or 1)


if importlib.util.find_spec("xdist") is not None:

    def pytest_xdist_auto_num_workers(session: object) -> int:
        """Cap ``-n auto`` workers to container cgroup CPU limits."""
        del session
        return cgroup_cpu_count()
