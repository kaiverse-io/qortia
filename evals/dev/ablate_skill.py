#!/usr/bin/env python3
"""Dev-agent skill ablation gate (ADR-013, bucket D).

Reads recorded trials from ``evals/dev/golden/*.json`` and compares each skill's with-skill arm
against its baseline arm. With ``--gate`` it exits 1 when lift is negative, any case regresses,
or the with-skill arm exceeds its declared budget. Fixtures named ``*.example.json`` are ignored.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import pathlib
import sys
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_VALID_BUDGET_KEYS = frozenset({"max_tokens_per_pass", "max_cost_usd_per_pass"})

_spec = importlib.util.spec_from_file_location(
    "evals_metrics", pathlib.Path(__file__).resolve().parents[1] / "metrics.py"
)
if _spec is None or _spec.loader is None:
    raise ImportError("cannot load evals/metrics.py")
metrics = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(metrics)


def _resolve_workspace_root(golden_dir: pathlib.Path) -> pathlib.Path:
    resolved = golden_dir.resolve()
    if len(resolved.parts) >= 3 and resolved.parts[-3:] == ("evals", "dev", "golden"):
        return resolved.parents[2]
    for cand in (resolved, *resolved.parents):
        if (cand / ".agents" / "skills").is_dir() or (cand / "evals" / "golden").is_dir():
            return cand
        if (cand / "pyproject.toml").is_file():
            return cand
    cwd = pathlib.Path.cwd().resolve()
    if (cwd / ".agents" / "skills").is_dir() or (cwd / "evals" / "golden").is_dir():
        return cwd
    return REPO_ROOT


def _validate_budget(raw_budget: Any, label: str) -> dict[str, float]:
    if raw_budget is None:
        return {}
    if not isinstance(raw_budget, dict):
        raise ValueError(f"{label}: 'budget' must be an object")
    unknown = sorted(set(raw_budget) - _VALID_BUDGET_KEYS)
    if unknown:
        raise ValueError(f"{label}: unknown budget key(s) {unknown}")
    cleaned: dict[str, float] = {}
    for key, val in raw_budget.items():
        if (
            isinstance(val, bool)
            or not isinstance(val, int | float)
            or not math.isfinite(val)
            or val < 0
        ):
            raise ValueError(f"{label}: budget.{key} must be a finite non-negative number")
        cleaned[key] = float(val)
    return cleaned


def _arm(case: dict[str, Any], name: str, legacy: str) -> dict[str, Any]:
    arm = case.get(name)
    if arm is None:
        if not isinstance(case.get(legacy), bool):
            raise ValueError(f"case {case.get('id')}: needs '{name}' or boolean '{legacy}'")
        return {"trials": [case[legacy]]}
    if not isinstance(arm, dict):
        raise ValueError(f"case {case.get('id')}: '{name}' must be an object")
    return arm


def _summarise(
    arms: list[dict[str, Any]], k: int, label: str, need: tuple[str, ...] = ()
) -> dict[str, Any]:
    rates, at_k, hat_k, passes, tokens, cost = [], [], [], 0, 0.0, 0.0
    have_tokens = have_cost = True
    for i, raw in enumerate(arms):
        arm = metrics.read_arm(raw, f"{label} case {i}", need_series=need)
        trials = arm["trials"]
        n, c = len(trials), sum(trials)
        if n < k:
            raise ValueError(f"{label} case {i} has {n} trials but k={k}")
        rates.append(c / n)
        at_k.append(metrics.pass_at_k(n, c, k))
        hat_k.append(metrics.pass_hat_k(n, c, k))
        passes += c
        have_tokens, have_cost = (
            have_tokens and arm["tokens"] is not None,
            have_cost and arm["cost_usd"] is not None,
        )
        tokens += sum(arm["tokens"] or [])
        cost += sum(arm["cost_usd"] or [])
    count = len(arms)
    return {
        "pass_rate": round(sum(rates) / count, 3),
        f"pass@{k}": round(sum(at_k) / count, 3),
        f"pass^{k}": round(sum(hat_k) / count, 3),
        "tokens_per_pass": metrics.per_passing(tokens, passes) if have_tokens else None,
        "cost_usd_per_pass": metrics.per_passing(cost, passes) if have_cost else None,
        "_rates": rates,
    }


def evaluate_fixture(
    path: pathlib.Path,
    *,
    allow_stale: bool = False,
    require_provenance: bool = False,
    workspace_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases", [])
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{path.name}: no cases")
    skill_name = str(data.get("skill", path.stem))
    k = metrics.require_strict_int(data.get("k", 1), f"{path.name}: 'k'")
    if k < 1:
        raise ValueError(f"{path.name}: 'k' must be >= 1")
    budget = _validate_budget(data.get("budget"), path.name)
    need = tuple(
        s
        for s, key in (("tokens", "max_tokens_per_pass"), ("cost_usd", "max_cost_usd_per_pass"))
        if key in budget
    )
    base = _summarise([_arm(c, "baseline", "baseline_pass") for c in cases], k, "baseline")
    skill = _summarise(
        [_arm(c, "with_skill", "with_skill_pass") for c in cases], k, "with_skill", need
    )
    base_rates, skill_rates = base.pop("_rates"), skill.pop("_rates")
    regressions = [
        str(case.get("id", str(i)))
        for i, case in enumerate(cases)
        if skill_rates[i] < base_rates[i]
    ]
    lift = round(skill["pass_rate"] - base["pass_rate"], 3)
    base_tok = base["tokens_per_pass"]
    skill_tok = skill["tokens_per_pass"]
    zero_lift_token_tax = (
        lift <= 0
        and isinstance(base_tok, int | float)
        and isinstance(skill_tok, int | float)
        and skill_tok > base_tok
    )
    problems: list[str] = []
    if lift < 0:
        problems.append(f"lift {lift} < 0")
    if regressions:
        problems.append(f"regressed cases: {', '.join(regressions)}")
    for key, got in (
        ("max_tokens_per_pass", skill["tokens_per_pass"]),
        ("max_cost_usd_per_pass", skill["cost_usd_per_pass"]),
    ):
        if key in budget and (got is None or got > budget[key]):
            problems.append(f"{key} {budget[key]} exceeded (got {got})")
    root = workspace_root or _resolve_workspace_root(path.parent)
    expected_hashes: dict[str, str] = {}
    skill_md = root / ".agents" / "skills" / skill_name / "SKILL.md"
    if skill_md.is_file():
        expected_hashes["skill_sha256"] = metrics.sha256_file(skill_md)
    problems.extend(
        metrics.check_provenance(
            data.get("provenance"),
            expected_hashes=expected_hashes,
            allow_stale=allow_stale,
            require_provenance=require_provenance,
            required_hash_keys=("skill_sha256",) if require_provenance else (),
            label=path.name,
        )
    )
    prov = data.get("provenance") or {}
    model = (
        (prov.get("gen_ai.request.model") or prov.get("model")) if isinstance(prov, dict) else None
    )
    return {
        "skill": skill_name,
        "cases": len(cases),
        "k": k,
        "model": model,
        "provenance": data.get("provenance"),
        "baseline": base,
        "with_skill": skill,
        "lift": lift,
        "zero_lift_token_tax": zero_lift_token_tax,
        "regressions": regressions,
        "prune_candidate": lift == 0,  # passes the gate but shows no evidence of value
        "problems": problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--gate", action="store_true", help="exit 1 on lift<0/regression/budget")
    parser.add_argument("--dir", default=REPO_ROOT / "evals" / "dev" / "golden", type=pathlib.Path)
    parser.add_argument(
        "--allow-stale", action="store_true", help="ignore drifted skill_sha256 in provenance"
    )
    parser.add_argument(
        "--require-provenance", action="store_true", help="fail when provenance block is absent"
    )
    args = parser.parse_args(argv)
    workspace_root = _resolve_workspace_root(args.dir)
    fixtures = (
        sorted(p for p in args.dir.glob("*.json") if not p.name.endswith(".example.json"))
        if args.dir.is_dir()
        else []
    )
    legacy = workspace_root / "evals" / "golden"
    stale = (
        sorted(p.name for p in legacy.glob("*.json") if not p.name.endswith(".example.json"))
        if legacy.is_dir() and args.dir.resolve() != legacy.resolve()
        else []
    )
    if stale:
        # Fixtures used to live here; ignoring them would turn the gate into a quiet no-op.
        print(
            f"::error::fixtures in evals/golden/ ({', '.join(stale)}) are no longer read: "
            "move them to evals/dev/golden/ (the gate would otherwise pass without them)",
            file=sys.stderr,
        )
        return 1
    if not fixtures:
        print(f"::notice::no active ablation fixtures in {args.dir} (only *.example.json): no-op")
        return 0
    results = [
        evaluate_fixture(
            p,
            allow_stale=args.allow_stale,
            require_provenance=args.require_provenance,
            workspace_root=workspace_root,
        )
        for p in fixtures
    ]
    json.dump(results, sys.stdout, indent=2)
    sys.stdout.write("\n")
    failed = [r for r in results if r["problems"]]
    for r in failed:
        print(f"::error::{r['skill']}: {'; '.join(r['problems'])}", file=sys.stderr)
    return 1 if (args.gate and failed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
