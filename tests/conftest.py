"""Shared pytest fixtures, thread-budget defaults, cgroup worker sizing, and Hypothesis profiles.

Keep heavy temporary artifacts (media, archives, large fixtures) inside ``tmp_path``
and delete them explicitly during test/module teardown rather than waiting for
session exit, especially inside containerised ``tmpfs`` ``/tmp`` mounts.
"""

from __future__ import annotations

import importlib.util
import math
import os
import pathlib

_THREAD_CAP_ENV_VARS: tuple[str, ...] = (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)
for _var in _THREAD_CAP_ENV_VARS:
    os.environ.setdefault(_var, "1")

_XDIST_WORKER_ENV_VARS: tuple[str, ...] = (
    "PYTEST_XDIST_AUTO_NUM_WORKERS",
    "PYTEST_XDIST_WORKER_COUNT",
)


def _positive_int_env(names: tuple[str, ...]) -> int | None:
    """Return the first positive integer override found in ``names``."""
    for name in names:
        raw = os.environ.get(name, "").strip()
        if raw.isascii() and raw.isdigit() and int(raw) > 0:
            return int(raw)
    return None


def cgroup_cpu_count() -> int:
    """Return container-aware CPU count for test worker sizing."""
    override = _positive_int_env(_XDIST_WORKER_ENV_VARS)
    if override is not None:
        return override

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


if importlib.util.find_spec("hypothesis") is not None:
    from hypothesis import HealthCheck, settings

    settings.register_profile(
        "dev",
        max_examples=25,
        stateful_step_count=20,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    settings.register_profile(
        "ci",
        max_examples=200,
        stateful_step_count=50,
        deadline=None,
        derandomize=True,
        print_blob=True,
        suppress_health_check=[HealthCheck.too_slow],
    )
    settings.load_profile(
        os.environ.get("HYPOTHESIS_PROFILE", "ci" if os.environ.get("CI") else "dev")
    )
