#!/usr/bin/env python3
"""Stdlib-only Python CRAP score gate (CRAP = CC^2 * (1 - cov)^3 + CC)."""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys
from dataclasses import dataclass

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_dry import _iter_py_files

_BASELINE_FILE = ".crap-baseline.txt"
_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.comprehension,
)


@dataclass(frozen=True)
class FuncMetric:
    rel_path: str
    qualname: str
    lineno: int
    end_lineno: int
    complexity: int
    coverage: float | None
    crap: float | None


def cyclomatic_complexity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """Compute McCabe cyclomatic complexity for a Python function AST node."""
    cc = 1
    for sub in ast.walk(node):
        if isinstance(sub, _BRANCH_NODES):
            cc += 1
        elif isinstance(sub, ast.BoolOp):
            cc += max(0, len(sub.values) - 1)
        elif isinstance(sub, ast.Match):
            cc += len(sub.cases)
    return cc


def crap_score(complexity: int, coverage_ratio: float | None) -> float | None:
    """Savoia/Evans formula: CC^2 * (1 - cov)^3 + CC (cov in [0.0, 1.0])."""
    if coverage_ratio is None:
        return None
    cc = float(complexity)
    uncovered = max(0.0, min(1.0, 1.0 - float(coverage_ratio)))
    return round((cc * cc * uncovered * uncovered * uncovered) + cc, 4)


def _load_coverage_map(cov_path: pathlib.Path | None) -> dict[str, tuple[set[int], set[int]]]:
    if cov_path is None or not cov_path.is_file():
        return {}
    raw = json.loads(cov_path.read_text(encoding="utf-8"))
    files = raw.get("files", {}) if isinstance(raw, dict) else {}
    out: dict[str, tuple[set[int], set[int]]] = {}
    for key, info in files.items():
        if not isinstance(info, dict):
            continue
        executed = {int(n) for n in info.get("executed_lines", [])}
        missing = {int(n) for n in info.get("missing_lines", [])}
        norm = pathlib.PurePosixPath(str(key).replace("\\", "/")).as_posix().lstrip("./")
        out[norm] = (executed, missing)
    return out


def _func_coverage(
    rel: str, start: int, end: int, cov_map: dict[str, tuple[set[int], set[int]]]
) -> float | None:
    entry = cov_map.get(rel)
    if entry is None:
        for k, val in cov_map.items():
            if k.endswith("/" + rel) or rel.endswith("/" + k):
                entry = val
                break
    if entry is None:
        return None
    executed, missing = entry
    exec_in = sum(1 for ln in executed if start <= ln <= end)
    miss_in = sum(1 for ln in missing if start <= ln <= end)
    total = exec_in + miss_in
    if total == 0:
        return 1.0
    return exec_in / total


def _load_baseline(root: pathlib.Path) -> dict[tuple[str, str], float]:
    bf = root / _BASELINE_FILE
    if not bf.is_file():
        return {}
    out: dict[tuple[str, str], float] = {}
    for line in bf.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) == 3:
            out[(parts[0], parts[1])] = float(parts[2])
    return out


def analyze(
    root: pathlib.Path,
    targets: list[str],
    *,
    cov_path: pathlib.Path | None,
    max_crap: float,
    require_coverage: bool,
) -> tuple[list[FuncMetric], list[str]]:
    cov_map = _load_coverage_map(cov_path)
    errors: list[str] = []
    if require_coverage and not cov_map:
        return [], [f"::error::coverage report missing or empty ({cov_path})"]
    baseline = _load_baseline(root)
    metrics: list[FuncMetric] = []
    for fpath in _iter_py_files(root, targets):
        rel = fpath.relative_to(root).as_posix()
        try:
            tree = ast.parse(fpath.read_text(encoding="utf-8", errors="replace"), filename=rel)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            end_ln = node.end_lineno or node.lineno
            cc = cyclomatic_complexity(node)
            cov = _func_coverage(rel, node.lineno, end_ln, cov_map)
            score = crap_score(cc, cov)
            metrics.append(FuncMetric(rel, node.name, node.lineno, end_ln, cc, cov, score))
            ceiling = baseline.get((rel, node.name), max_crap)
            if score is not None and score >= ceiling:
                cov_pct = 0.0 if cov is None else cov * 100.0
                errors.append(
                    f"::error file={rel},line={node.lineno}::CRAP {score:.2f} >= {ceiling:.1f} "
                    f"for `{node.name}` (CC={cc}, cov={cov_pct:.0f}%)"
                )
    return metrics, errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    ap.add_argument("--coverage", type=pathlib.Path, default=pathlib.Path("coverage.json"))
    ap.add_argument("--max-crap", type=float, default=10.0)
    ap.add_argument("--require-coverage", action="store_true")
    ap.add_argument("targets", nargs="*", default=["src"])
    args = ap.parse_args(argv)
    root = args.root.resolve()
    cov_path = args.coverage if args.coverage.is_absolute() else (root / args.coverage)
    metrics, errors = analyze(
        root,
        list(args.targets),
        cov_path=cov_path,
        max_crap=args.max_crap,
        require_coverage=args.require_coverage,
    )
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"CRAP gate passed: {len(metrics)} function(s) under {args.max_crap:.1f}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
