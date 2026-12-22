#!/usr/bin/env python3
"""Stdlib-only Python structural AST duplication gate (Jaccard similarity < 0.8)."""

from __future__ import annotations

import argparse
import ast
import math
import pathlib
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

_BASELINE_FILE = ".dry-baseline.txt"


@dataclass(frozen=True)
class _FuncShape:
    rel_path: str
    name: str
    lineno: int
    end_lineno: int
    node_count: int
    fingerprints: frozenset[str]


def _norm_token(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return "NAME"
    if isinstance(node, ast.Constant):
        return f"CONST:{type(node.value).__name__}"
    if isinstance(node, ast.arg):
        return "ARG"
    return type(node).__name__


def _subtree_fingerprints(node: ast.AST, *, max_depth: int = 3) -> frozenset[str]:
    out: set[str] = set()

    def _sig(cur: ast.AST, depth: int) -> str:
        label = _norm_token(cur)
        if depth <= 0:
            return label
        kids = [_sig(ch, depth - 1) for ch in ast.iter_child_nodes(cur)]
        return f"{label}({','.join(kids)})" if kids else label

    for sub in ast.walk(node):
        if isinstance(sub, ast.stmt | ast.expr):
            out.add(_sig(sub, max_depth))
    return frozenset(out)


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _iter_py_files(root: pathlib.Path, targets: Iterable[str]) -> list[pathlib.Path]:
    found: list[pathlib.Path] = []
    for raw in targets:
        tp = (root / raw).resolve()
        if tp.is_file() and tp.suffix == ".py":
            found.append(tp)
        elif tp.is_dir():
            found.extend(
                sorted(p for p in tp.rglob("*.py") if "__pycache__" not in p.parts and p.is_file())
            )
    return sorted(dict.fromkeys(found))


def _load_baseline(root: pathlib.Path) -> set[tuple[str, str]]:
    bf = root / _BASELINE_FILE
    if not bf.is_file():
        return set()
    allowed: set[tuple[str, str]] = set()
    for line in bf.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            allowed.add((parts[0], parts[1]))
    return allowed


def _collect_shapes(
    root: pathlib.Path, targets: list[str], *, min_lines: int, min_nodes: int
) -> list[_FuncShape]:
    shapes: list[_FuncShape] = []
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
            if (end_ln - node.lineno + 1) < min_lines:
                continue
            count = sum(1 for _ in ast.walk(node))
            if count < min_nodes:
                continue
            shapes.append(
                _FuncShape(
                    rel_path=rel,
                    name=node.name,
                    lineno=node.lineno,
                    end_lineno=end_ln,
                    node_count=count,
                    fingerprints=_subtree_fingerprints(node),
                )
            )
    return shapes


def _match_candidates(
    shape: _FuncShape,
    shapes: list[_FuncShape],
    candidates: set[int],
    baseline: set[tuple[str, str]],
    threshold: float,
) -> list[str]:
    size_l = len(shape.fingerprints)
    hits: list[str] = []
    for cand_idx in sorted(candidates):
        other = shapes[cand_idx]
        if len(other.fingerprints) / size_l < threshold:
            continue
        if other.rel_path == shape.rel_path and other.lineno == shape.lineno:
            continue
        score = _jaccard(other.fingerprints, shape.fingerprints)
        if score < threshold:
            continue
        pair = tuple(sorted((f"{other.rel_path}:{other.name}", f"{shape.rel_path}:{shape.name}")))
        if pair not in baseline:
            hits.append(
                f"::error file={other.rel_path},line={other.lineno}::DRY similarity {score:.2f} >= "
                f"{threshold:.2f} between {other.name} and {shape.rel_path}:{shape.name}"
            )
    return hits


def find_duplicates(
    root: pathlib.Path,
    targets: list[str],
    *,
    threshold: float = 0.8,
    min_lines: int = 8,
    min_nodes: int = 40,
) -> list[str]:
    shapes = sorted(
        _collect_shapes(root, targets, min_lines=min_lines, min_nodes=min_nodes),
        key=lambda s: (len(s.fingerprints), s.rel_path, s.lineno),
    )
    doc_freq: Counter[str] = Counter()
    for shape in shapes:
        doc_freq.update(shape.fingerprints)
    baseline = _load_baseline(root)
    index: dict[str, list[int]] = defaultdict(list)
    errors: list[str] = []
    for idx, shape in enumerate(shapes):
        size_l = len(shape.fingerprints)
        if not size_l:
            continue
        ordered = sorted(shape.fingerprints, key=lambda fp: (doc_freq[fp], fp))
        prefix = ordered[: max(1, size_l - math.ceil(threshold * size_l) + 1)]
        candidates: set[int] = set()
        for fp in prefix:
            candidates.update(index[fp])
        errors.extend(_match_candidates(shape, shapes, candidates, baseline, threshold))
        for fp in prefix:
            index[fp].append(idx)
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    ap.add_argument("--threshold", type=float, default=0.8)
    ap.add_argument("--min-lines", type=int, default=8)
    ap.add_argument("--min-nodes", type=int, default=40)
    ap.add_argument("targets", nargs="*", default=["src"])
    args = ap.parse_args(argv)
    errors = find_duplicates(
        args.root.resolve(),
        list(args.targets),
        threshold=args.threshold,
        min_lines=args.min_lines,
        min_nodes=args.min_nodes,
    )
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"DRY gate passed: zero structural duplicates >= {args.threshold:.2f}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
