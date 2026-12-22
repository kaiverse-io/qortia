#!/usr/bin/env python3
"""Fixture-backed skill & AGENTS.md ablation runner (ETH Zurich arXiv:2602.11988v3).

Reads recorded JSON fixtures (stdlib only):
    {
      "subject": "my-skill",
      "cases": [
        {
          "id": "c1",
          "baseline": {"trials": [true, false], "tokens": [1200, 1400], "rework_turns": [1, 2]},
          "treatment": {"trials": [true, true], "tokens": [1100, 1300], "rework_turns": [0, 1]}
        }
      ]
    }

Verdicts:
  - KEEP: lift > 0 (or equal lift with strictly lower tokens_per_pass) and zero regressed cases.
  - PRUNE_CANDIDATE: zero lift without token savings (costs context without proven value).
  - REGRESS: negative lift or any case whose treatment pass rate drops below baseline.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any


def _summarize_arm(arm: dict[str, Any], label: str) -> tuple[float, float, float | None, int]:
    trials = arm.get("trials")
    if not isinstance(trials, list) or not trials or not all(isinstance(t, bool) for t in trials):
        raise ValueError(f"{label}: 'trials' must be a non-empty list of booleans")
    tokens = arm.get("tokens")
    if not isinstance(tokens, list) or len(tokens) != len(trials):
        raise ValueError(f"{label}: 'tokens' must match length of 'trials'")
    if not all(isinstance(t, int | float) and not isinstance(t, bool) and t >= 0 for t in tokens):
        raise ValueError(f"{label}: 'tokens' must contain non-negative numbers")
    rework = arm.get("rework_turns")
    avg_rework: float | None = None
    if rework is not None:
        if not isinstance(rework, list) or len(rework) != len(trials):
            raise ValueError(f"{label}: 'rework_turns' must match length of 'trials'")
        avg_rework = sum(float(r) for r in rework) / len(rework)
    passes = sum(1 for t in trials if t)
    pass_rate = passes / len(trials)
    total_tokens = sum(float(t) for t in tokens)
    return pass_rate, total_tokens, avg_rework, passes


def evaluate_fixture(path: pathlib.Path) -> dict[str, Any]:
    """Compute pass-rate lift, tokens_per_pass delta, rework delta, and KEEP/PRUNE/REGRESS."""
    data = json.loads(path.read_text(encoding="utf-8"))
    subject = str(data.get("subject") or path.stem)
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{path.name}: 'cases' must be a non-empty list")

    b_rates: list[float] = []
    t_rates: list[float] = []
    b_tokens = t_tokens = 0.0
    b_passes = t_passes = 0
    rework_deltas: list[float] = []
    regressed_cases: list[str] = []

    for case in cases:
        cid = str(case.get("id") or "unknown")
        b_rate, b_tok, b_rw, b_p = _summarize_arm(case["baseline"], f"{cid}.baseline")
        t_rate, t_tok, t_rw, t_p = _summarize_arm(case["treatment"], f"{cid}.treatment")
        b_rates.append(b_rate)
        t_rates.append(t_rate)
        b_tokens += b_tok
        t_tokens += t_tok
        b_passes += b_p
        t_passes += t_p
        if t_rate < b_rate:
            regressed_cases.append(cid)
        if b_rw is not None and t_rw is not None:
            rework_deltas.append(t_rw - b_rw)

    b_mean = sum(b_rates) / len(b_rates)
    t_mean = sum(t_rates) / len(t_rates)
    lift = round(t_mean - b_mean, 4)
    b_tpp = round(b_tokens / b_passes, 2) if b_passes else None
    t_tpp = round(t_tokens / t_passes, 2) if t_passes else None
    tok_delta_pct = (
        round(((t_tpp - b_tpp) / b_tpp) * 100.0, 2)
        if b_tpp is not None and t_tpp is not None and b_tpp > 0
        else None
    )
    rw_delta = round(sum(rework_deltas) / len(rework_deltas), 3) if rework_deltas else None

    if regressed_cases or lift < 0:
        verdict = "REGRESS"
    elif lift > 0 or (tok_delta_pct is not None and tok_delta_pct < 0):
        verdict = "KEEP"
    else:
        verdict = "PRUNE_CANDIDATE"

    return {
        "file": path.name,
        "subject": subject,
        "cases": len(cases),
        "baseline_pass_rate": round(b_mean, 4),
        "treatment_pass_rate": round(t_mean, 4),
        "lift": lift,
        "baseline_tokens_per_pass": b_tpp,
        "treatment_tokens_per_pass": t_tpp,
        "token_delta_pct": tok_delta_pct,
        "rework_turn_delta": rw_delta,
        "regressed_cases": regressed_cases,
        "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fixtures", nargs="+", type=pathlib.Path)
    ap.add_argument("--gate", action="store_true", help="exit 1 on any REGRESS verdict")
    ap.add_argument(
        "--strict-keep",
        action="store_true",
        help="exit 1 on REGRESS or PRUNE_CANDIDATE verdicts",
    )
    args = ap.parse_args(argv)
    results = [evaluate_fixture(p) for p in args.fixtures]
    json.dump(results, sys.stdout, indent=2)
    sys.stdout.write("\n")
    if args.strict_keep and any(r["verdict"] != "KEEP" for r in results):
        return 1
    if args.gate and any(r["verdict"] == "REGRESS" for r in results):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
