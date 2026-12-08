"""Shared eval metrics: pass@k, pass^k, and cost per passing trial.

Stdlib only, so it runs anywhere ``python3`` does. Used by ``evals/dev/`` today and by
``evals/runtime/`` when the project has a runtime agent. Prefer an OSS runner for running the
trials themselves (see evals/README.md); this module only reduces recorded results.

Definitions (n trials of one case, c of them passed, k <= n):

* ``pass@k``  = 1 - C(n-c, k) / C(n, k): probability at least one of k trials passes.
* ``pass^k``  = C(c, k) / C(n, k): probability all k trials pass (tau-bench's reliability
  metric). pass@k hides flakiness; pass^k exposes it.
* cost per passing trial = total spend over *all* trials / number of passing trials, so failed
  attempts are paid for, not hidden.
"""

from __future__ import annotations

import hashlib
import pathlib
from collections.abc import Mapping
from math import comb, isfinite
from typing import Any


def require_strict_int(value: Any, label: str = "value") -> int:
    """Return ``value`` when it is a true Python ``int`` (rejecting ``bool`` and ``float``)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer, got {value!r}")
    return value


def _check(n: int, c: int, k: int) -> None:
    require_strict_int(n, "n")
    require_strict_int(c, "c")
    require_strict_int(k, "k")
    if not 0 <= c <= n:
        raise ValueError(f"passes c={c} must be within 0..n={n}")
    if not 1 <= k <= n:
        raise ValueError(f"k={k} must be within 1..n={n}")


def pass_at_k(n: int, c: int, k: int) -> float:
    """Probability that at least one of k trials passes (unbiased estimator)."""
    _check(n, c, k)
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float:
    """Probability that all k trials pass (unbiased estimator); the consistency metric."""
    _check(n, c, k)
    return comb(c, k) / comb(n, k)


def per_passing(total: float, passes: int) -> float | None:
    """Total spend (tokens or dollars) over all trials divided by passing trials, or None."""
    require_strict_int(passes, "passes")
    if passes < 0:
        raise ValueError("passes must be non-negative")
    if (
        isinstance(total, bool)
        or not isinstance(total, int | float)
        or not isfinite(total)
        or total < 0
    ):
        raise ValueError("total must be a finite non-negative number")
    return None if passes == 0 else total / passes


def read_arm(
    arm: Mapping[str, Any], label: str, *, need_series: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Validate one arm of recorded trials and return it normalised.

    ``trials`` must be a non-empty list of real booleans (the JSON string "false" is rejected, not
    coerced to True). ``tokens`` / ``cost_usd`` are optional per-trial lists; when present, or when
    named in ``need_series``, they must be finite, non-negative and exactly one value per trial,
    so a short list cannot understate spend. A recorded 0.0 is a measurement, not a missing one.
    """
    trials = arm.get("trials")
    if not isinstance(trials, list) or not trials or not all(isinstance(t, bool) for t in trials):
        raise ValueError(f"{label}: 'trials' must be a non-empty list of booleans")
    out: dict[str, Any] = {"trials": trials, "tokens": None, "cost_usd": None}
    for key in ("tokens", "cost_usd"):
        series = arm.get(key)
        if series is None:
            if key in need_series:
                raise ValueError(f"{label}: '{key}' is required (a budget is declared)")
            continue
        ok = isinstance(series, list) and len(series) == len(trials)
        ok = ok and all(
            isinstance(v, int | float) and not isinstance(v, bool) and isfinite(v) and v >= 0
            for v in series
        )
        if not ok:
            raise ValueError(f"{label}: '{key}' needs one finite, non-negative number per trial")
        out[key] = series
    return out


def sha256_file(path: pathlib.Path) -> str:
    """Return hex SHA-256 digest for ``path``."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stale_hash_problems(
    provenance: Mapping[str, Any],
    expected_hashes: Mapping[str, str],
) -> list[str]:
    problems: list[str] = []
    for key, current in expected_hashes.items():
        recorded = provenance.get(key)
        if recorded is None:
            continue
        if not isinstance(recorded, str) or recorded != current:
            problems.append(f"stale {key}: recorded {str(recorded)[:12]} != current {current[:12]}")
    return problems


def check_provenance(
    provenance: Any,
    *,
    expected_hashes: Mapping[str, str] | None = None,
    allow_stale: bool = False,
    require_provenance: bool = False,
    required_hash_keys: tuple[str, ...] = (),
    label: str = "fixture",
) -> list[str]:
    """Validate optional ``provenance`` metadata on an eval fixture (Inspect AI rule + drift)."""
    if provenance is None:
        return ["missing provenance metadata"] if require_provenance else []
    if not isinstance(provenance, Mapping):
        raise ValueError(f"{label}: 'provenance' must be a mapping")
    dirty = provenance.get("vcs.dirty")
    if dirty is not None and not isinstance(dirty, bool):
        raise ValueError(f"{label}: 'provenance.vcs.dirty' must be a boolean")
    problems: list[str] = []
    if dirty is True:
        problems.append("provenance vcs.dirty is true (uncommitted tree cannot gate)")
    if require_provenance:
        for req_key in required_hash_keys:
            rec_val = provenance.get(req_key)
            if not isinstance(rec_val, str) or not rec_val.strip():
                problems.append(f"missing required provenance.{req_key}")
    if not allow_stale and expected_hashes:
        problems.extend(_stale_hash_problems(provenance, expected_hashes))
    return problems
