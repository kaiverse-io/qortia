#!/usr/bin/env python3
"""Zero-dependency diff-scoped AST mutation gate to expose coverage-theatre tests."""

from __future__ import annotations

import argparse
import ast
import copy
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_CMP_SWAPS: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}
_BOOL_SWAPS: dict[type[ast.boolop], type[ast.boolop]] = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}


@dataclass(frozen=True)
class Mutant:
    rel_path: str
    lineno: int
    description: str
    mutated_source: str


def _resolve_bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"required executable not found on PATH: {name}")
    return path


def _load_min_score(root: Path) -> float:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return 0.75
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    pkg = str(data.get("project", {}).get("name", "")).strip().replace("-", "_")
    cfg = data.get("tool", {}).get(pkg, {}).get("anti_slop", {}) if pkg else {}
    return float(cfg.get("min_diff_mutation_score", 0.75))


def changed_lines_by_file(root: Path, base_ref: str) -> dict[str, set[int]]:
    git_exe = _resolve_bin("git")
    res = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [git_exe, "-C", str(root), "diff", "-U0", base_ref, "--", "src"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return {}
    changed: dict[str, set[int]] = {}
    current: str | None = None
    for line in res.stdout.splitlines():
        if line.startswith("+++ b/"):
            rel = line[6:].strip()
            current = rel if rel.endswith(".py") else None
        elif current and (m := _HUNK_RE.match(line)):
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count > 0:
                changed.setdefault(current, set()).update(range(start, start + count))
    return changed


def generate_mutants(rel_path: str, source: str, lines: set[int], *, cap: int) -> list[Mutant]:
    tree = ast.parse(source, filename=rel_path)
    nodes = list(ast.walk(tree))
    mutants: list[Mutant] = []
    for idx, node in enumerate(nodes):
        lineno = getattr(node, "lineno", -1)
        if lineno not in lines:
            continue
        variant = _mutate_at_index(tree, idx)
        if variant is None:
            continue
        desc, new_tree = variant
        ast.fix_missing_locations(new_tree)
        mutants.append(
            Mutant(
                rel_path=rel_path,
                lineno=lineno,
                description=desc,
                mutated_source=ast.unparse(new_tree) + "\n",
            )
        )
        if len(mutants) >= cap:
            break
    return mutants


def _mutate_at_index(tree: ast.Module, target_idx: int) -> tuple[str, ast.Module] | None:
    cloned = copy.deepcopy(tree)
    target = list(ast.walk(cloned))[target_idx]
    if isinstance(target, ast.Compare) and len(target.ops) == 1:
        op_cls = type(target.ops[0])
        if op_cls in _CMP_SWAPS:
            new_cls = _CMP_SWAPS[op_cls]
            target.ops[0] = new_cls()
            return f"{op_cls.__name__} -> {new_cls.__name__}", cloned
    if isinstance(target, ast.BoolOp):
        b_cls = type(target.op)
        if b_cls in _BOOL_SWAPS:
            nb_cls = _BOOL_SWAPS[b_cls]
            target.op = nb_cls()
            return f"{b_cls.__name__} -> {nb_cls.__name__}", cloned
    if isinstance(target, ast.Constant) and isinstance(target.value, bool):
        old = target.value
        target.value = not old
        return f"{old} -> {not old}", cloned
    if (
        isinstance(target, ast.Return)
        and target.value is not None
        and not (isinstance(target.value, ast.Constant) and target.value.value is None)
    ):
        target.value = ast.Constant(value=None)
        return "return value -> return None", cloned
    return None


def _run_mutant(root: Path, mutant: Mutant, *, timeout_s: float) -> bool:
    with tempfile.TemporaryDirectory(prefix="mutate_diff_") as td:
        shadow_src = Path(td) / "src"
        shutil.copytree(root / "src", shadow_src)
        rel_under_src = Path(mutant.rel_path).relative_to("src")
        (shadow_src / rel_under_src).write_text(mutant.mutated_source, encoding="utf-8")

        env = os.environ.copy()
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{shadow_src}{os.pathsep}{existing_pp}" if existing_pp else str(shadow_src)
        )
        stem = Path(mutant.rel_path).stem
        direct_test = root / "tests" / f"test_{stem}.py"
        pytest_cmd = [sys.executable, "-m", "pytest", "-x", "-q", "--no-cov"]
        if direct_test.is_file():
            try:
                fast = subprocess.run(  # noqa: S603 -- argv list, shell=False
                    [*pytest_cmd, str(direct_test)],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    timeout=timeout_s,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return True
            if fast.returncode != 0:
                return True

        try:
            full = subprocess.run(  # noqa: S603 -- argv list, shell=False
                [*pytest_cmd, str(root / "tests")],
                cwd=root,
                env=env,
                capture_output=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return True
        return full.returncode != 0


def evaluate_diff(
    root: Path,
    *,
    base_ref: str,
    max_mutants: int = 30,
    min_score: float | None = None,
    timeout_s: float = 10.0,
) -> tuple[int, dict[str, object]]:
    threshold = _load_min_score(root) if min_score is None else min_score
    changed = changed_lines_by_file(root, base_ref)
    mutants: list[Mutant] = []
    for rel, lines in sorted(changed.items()):
        target = root / rel
        if not target.is_file():
            continue
        rem = max_mutants - len(mutants)
        if rem <= 0:
            break
        src = target.read_text(encoding="utf-8", errors="replace")
        mutants.extend(generate_mutants(rel, src, lines, cap=rem))

    if not mutants:
        return 0, {"total": 0, "killed": 0, "survived": [], "score": 1.0, "threshold": threshold}

    killed = 0
    survived: list[str] = []
    for mut in mutants:
        if _run_mutant(root, mut, timeout_s=timeout_s):
            killed += 1
        else:
            survived.append(f"{mut.rel_path}:{mut.lineno} ({mut.description})")
    score = killed / len(mutants)
    rc = 0 if score >= threshold else 1
    return rc, {
        "total": len(mutants),
        "killed": killed,
        "survived": survived,
        "score": round(score, 4),
        "threshold": threshold,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--base", default="origin/main", help="Git diff base ref")
    ap.add_argument("--max-mutants", type=int, default=30)
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--timeout", type=float, default=10.0)
    args = ap.parse_args(argv)

    rc, report = evaluate_diff(
        args.root.resolve(),
        base_ref=args.base,
        max_mutants=args.max_mutants,
        min_score=args.min_score,
        timeout_s=args.timeout,
    )
    print(
        f"Diff mutation check: killed {report['killed']}/{report['total']} "
        f"(score={report['score']:.1%}, floor={float(report['threshold']):.0%})"
    )
    for item in report["survived"]:  # type: ignore[union-attr] -- list[str] constructed above
        print(f"  survived: {item}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
