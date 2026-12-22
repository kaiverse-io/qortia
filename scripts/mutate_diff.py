#!/usr/bin/env python3
"""Zero-dependency diff-scoped AST mutation gate to expose coverage-theatre tests."""

from __future__ import annotations

import argparse
import ast
import copy
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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


class PytestExecutionError(RuntimeError):
    """Raised when pytest fails to collect/execute rather than failing an assertion."""


def _resolve_bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"required executable not found on PATH: {name}")
    return path


def _select_python(root: Path) -> str:
    if importlib.util.find_spec("pytest") is not None:
        return sys.executable
    vpy = root / ".venv" / "bin" / "python"
    if vpy.is_file():
        return str(vpy)
    return sys.executable


def _load_min_score(root: Path) -> float:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return 0.75
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    pkg = str(data.get("project", {}).get("name", "")).strip().replace("-", "_")
    cfg = data.get("tool", {}).get(pkg, {}).get("anti_slop", {}) if pkg else {}
    return float(cfg.get("min_diff_mutation_score", 0.75))


def _add_untracked_src_lines(root: Path, git_exe: str, changed: dict[str, set[int]]) -> None:
    untracked = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [git_exe, "-C", str(root), "ls-files", "--others", "--exclude-standard", "-z", "--", "src"],
        capture_output=True,
        check=False,
    )
    if untracked.returncode != 0:
        return
    for raw in untracked.stdout.split(b"\x00"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="replace")
        fpath = root / rel
        if rel.endswith(".py") and fpath.is_file():
            nlines = len(fpath.read_text(encoding="utf-8", errors="replace").splitlines())
            if nlines > 0:
                changed.setdefault(rel, set()).update(range(1, nlines + 1))


def changed_lines_by_file(root: Path, base_ref: str) -> dict[str, set[int]]:
    git_exe = _resolve_bin("git")
    res = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [
            git_exe,
            "-C",
            str(root),
            "diff",
            "-U0",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            base_ref,
            "--",
            "src",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        detail = res.stderr.strip() or f"git diff exit code {res.returncode}"
        raise RuntimeError(f"failed to diff src/ against {base_ref!r}: {detail}")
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
    _add_untracked_src_lines(root, git_exe, changed)
    return changed


def _annotation_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        anns: list[ast.AST] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            anns.append(node.returns)
        elif isinstance(node, (ast.arg, ast.AnnAssign)) and node.annotation is not None:
            anns.append(node.annotation)
        for ann in anns:
            ids.update(id(sub) for sub in ast.walk(ann))
    return ids


def generate_mutants(rel_path: str, source: str, lines: set[int], *, cap: int) -> list[Mutant]:
    tree = ast.parse(source, filename=rel_path)
    ann_ids = _annotation_node_ids(tree)
    nodes = list(ast.walk(tree))
    mutants: list[Mutant] = []
    for idx, node in enumerate(nodes):
        if id(node) in ann_ids:
            continue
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


def _run_baseline_pytest(root: Path, py_exe: str, *, timeout_s: float) -> tuple[str | None, float]:
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return "tests/ directory is missing", 0.0
    t0 = time.monotonic()
    try:
        res = subprocess.run(  # noqa: S603 -- argv list, shell=False
            [py_exe, "-m", "pytest", "-x", "-q", "--no-cov", str(tests_dir)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"baseline pytest timed out after {timeout_s:.1f}s", time.monotonic() - t0
    elapsed = time.monotonic() - t0
    if res.returncode == 0:
        return None, elapsed
    detail = (res.stderr.strip() or res.stdout.strip()).splitlines()
    tail = detail[-1] if detail else f"exit code {res.returncode}"
    return f"baseline pytest failed with exit code {res.returncode}: {tail}", elapsed


def _check_pytest_rc(rc: int, stderr: str) -> bool:
    if rc == 0:
        return False
    if rc == 1 and "No module named pytest" not in stderr:
        return True
    raise PytestExecutionError(
        f"pytest aborted with exit code {rc}" + (f": {stderr.strip()}" if stderr.strip() else "")
    )


def _run_mutant(root: Path, mutant: Mutant, *, py_exe: str, timeout_s: float) -> bool:
    with tempfile.TemporaryDirectory(prefix="mutate_diff_") as td:
        shadow_src = Path(td) / "src"
        shutil.copytree(
            root / "src",
            shadow_src,
            ignore=shutil.ignore_patterns("__pycache__", "*.py[cod]"),
        )
        rel_under_src = Path(mutant.rel_path).relative_to("src")
        (shadow_src / rel_under_src).write_text(mutant.mutated_source, encoding="utf-8")

        env = os.environ.copy()
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{shadow_src}{os.pathsep}{existing_pp}" if existing_pp else str(shadow_src)
        )
        stem = Path(mutant.rel_path).stem
        direct_test = root / "tests" / f"test_{stem}.py"
        pytest_cmd = [py_exe, "-m", "pytest", "-x", "-q", "--no-cov"]
        if direct_test.is_file():
            try:
                fast = subprocess.run(  # noqa: S603 -- argv list, shell=False
                    [*pytest_cmd, str(direct_test)],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return False
            if _check_pytest_rc(fast.returncode, fast.stderr):
                return True

        try:
            full = subprocess.run(  # noqa: S603 -- argv list, shell=False
                [*pytest_cmd, str(root / "tests")],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False
        return _check_pytest_rc(full.returncode, full.stderr)


def _select_mutants(root: Path, changed: dict[str, set[int]], max_mutants: int) -> list[Mutant]:
    per_file: list[list[Mutant]] = []
    for rel, lines in sorted(changed.items()):
        target = root / rel
        if not target.is_file():
            continue
        src = target.read_text(encoding="utf-8", errors="replace")
        if file_muts := generate_mutants(rel, src, lines, cap=max_mutants):
            per_file.append(file_muts)
    mutants: list[Mutant] = []
    idx = 0
    while len(mutants) < max_mutants:
        added = False
        for bucket in per_file:
            if idx < len(bucket) and len(mutants) < max_mutants:
                mutants.append(bucket[idx])
                added = True
        if not added:
            break
        idx += 1
    return mutants


def evaluate_diff(
    root: Path,
    *,
    base_ref: str,
    max_mutants: int = 30,
    min_score: float | None = None,
    timeout_s: float = 10.0,
) -> tuple[int, dict[str, object]]:
    threshold = _load_min_score(root) if min_score is None else min_score
    try:
        changed = changed_lines_by_file(root, base_ref)
    except RuntimeError as exc:
        print(f"::error::mutate_diff failed closed — {exc}", file=sys.stderr)
        return 2, {
            "total": 0,
            "killed": 0,
            "survived": [],
            "score": 0.0,
            "threshold": threshold,
            "error": str(exc),
        }
    mutants = _select_mutants(root, changed, max_mutants)

    if not mutants:
        return 0, {"total": 0, "killed": 0, "survived": [], "score": 1.0, "threshold": threshold}

    py_exe = _select_python(root)
    base_err, baseline_s = _run_baseline_pytest(root, py_exe, timeout_s=timeout_s)
    if base_err:
        print(f"::error::mutate_diff cannot score mutants — {base_err}", file=sys.stderr)
        return 2, {
            "total": len(mutants),
            "killed": 0,
            "survived": [],
            "score": 0.0,
            "threshold": threshold,
            "error": base_err,
        }

    eff_timeout = max(timeout_s, baseline_s * 2.5 + 1.0)
    killed = 0
    survived: list[str] = []
    try:
        for mut in mutants:
            if _run_mutant(root, mut, py_exe=py_exe, timeout_s=eff_timeout):
                killed += 1
            else:
                survived.append(f"{mut.rel_path}:{mut.lineno} ({mut.description})")
    except PytestExecutionError as exc:
        print(f"::error::mutate_diff aborted — {exc}", file=sys.stderr)
        return 2, {
            "total": len(mutants),
            "killed": 0,
            "survived": [],
            "score": 0.0,
            "threshold": threshold,
            "error": str(exc),
        }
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
