#!/usr/bin/env python3
"""Ablation eval harness for .agents/skills/ (ADR-013, Bucket D).

Reads JSON fixtures in evals/golden/ and reports with-skill vs. baseline pass
rates so dormant or net-negative skills can be pruned with evidence.
"""

from __future__ import annotations

import json
import pathlib
import sys


def evaluate_fixture(path: pathlib.Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases", [])
    total = len(cases)
    baseline = sum(1 for c in cases if c.get("baseline_pass"))
    with_skill = sum(1 for c in cases if c.get("with_skill_pass"))
    return {
        "skill": data.get("skill", path.stem),
        "cases": total,
        "baseline_pass_rate": round(baseline / total, 3) if total else 0.0,
        "with_skill_pass_rate": round(with_skill / total, 3) if total else 0.0,
        "lift": round((with_skill - baseline) / total, 3) if total else 0.0,
    }


def main() -> int:
    golden = pathlib.Path("evals/golden")
    if not golden.is_dir():
        print("No evals/golden/ directory.")
        return 0
    fixtures = sorted(p for p in golden.glob("*.json") if not p.name.endswith(".example.json"))
    if not fixtures:
        print("No active ablation fixtures in evals/golden/ (only *.example.json).")
        return 0
    results = [evaluate_fixture(p) for p in fixtures]
    json.dump(results, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
