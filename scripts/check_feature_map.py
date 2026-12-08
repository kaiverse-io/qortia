#!/usr/bin/env python3
"""Verify docs/feature-map.md exists, cited paths/test-nodes resolve, and CLI leaves are mapped."""

from __future__ import annotations

import argparse
import ast
import importlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path

_P1 = ("src/", "tests/", "scripts/", ".agents/", "infra/", ".github/")
PATH_PREFIXES = (*_P1, ".opengrep/", "schemas/", "docs/", "prompts/", "evals/")
ROOT_FILENAMES = frozenset(
    {"AGENTS.md", "OUTCOMES.md", "CONSTITUTION.md", "ARCHITECTURE.md", "justfile", "pyproject.toml"}
)
_CHASSIS_SUBPKGS = frozenset(
    {"__init__.py", "__pycache__", "py.typed", "agent_cli", "agent_contract"}
)
_SEPARATOR_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")


def _is_separator(line: str) -> bool:
    if not _SEPARATOR_RE.match(line):
        return False
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return bool(cells) and all("-" in c and set(c) <= set("-:") for c in cells)


def _parse_table_rows(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    in_fence = in_table = False
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        s = line.strip()
        if s.startswith("```"):
            in_fence, in_table = not in_fence, False
            continue
        if in_fence or not s.startswith("|"):
            in_table = False
            continue
        if in_table:
            if not _is_separator(s):
                rows.append([c.strip() for c in s.removeprefix("|").removesuffix("|").split("|")])
            continue
        if idx + 1 < len(lines) and _is_separator(lines[idx + 1]):
            in_table = True
    return rows


def _is_placeholder_row(cells: list[str]) -> bool:
    first = cells[0].lower() if cells else ""
    return (
        first.startswith("_example") or "example — replace" in first or "example - replace" in first
    )


def _is_repo_path(token: str) -> bool:
    base = token.split("::", 1)[0]
    if any(ch in base for ch in "*?<>") or "..." in base:
        return False
    return base.startswith(PATH_PREFIXES) or base in ROOT_FILENAMES


def _verify_pytest_node(file_path: Path, qualparts: list[str]) -> bool:
    try:
        scope: ast.AST = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return False
    for part in qualparts:
        clean = part.split("[", 1)[0]
        nxt = next(
            (
                n
                for n in getattr(scope, "body", [])
                if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and n.name == clean
            ),
            None,
        )
        if nxt is None:
            return False
        scope = nxt
    return True


def _extract_tokens_and_proofs(rows: list[list[str]]) -> tuple[list[str], list[str], list[str]]:
    paths: list[str] = []
    proof_targets: list[str] = []
    errors: list[str] = []
    for cells in rows:
        if _is_placeholder_row(cells):
            continue
        if len(cells) < 4:
            errors.append(f"feature row {cells[0]!r} must have 4 columns")
            continue
        for cell in cells:
            for m in _CODE_SPAN_RE.finditer(cell):
                paths.extend(p for p in m.group(1).strip().split() if _is_repo_path(p))
        spans = [m.group(1).strip() for m in _CODE_SPAN_RE.finditer(cells[3])]
        if not any(
            s.startswith(("tests/", "evals/", "just ", "pytest ")) or "::" in s for s in spans
        ):
            errors.append(
                f"feature {cells[0]!r} Tests column must cite an executable test/eval/command"
            )
        for s in spans:
            tok = s.removeprefix("pytest ").strip()
            if tok.startswith("tests/") and not any(ch in tok for ch in "*?<>"):
                proof_targets.append(tok)
    return sorted(set(paths)), sorted(set(proof_targets)), errors


def _infer_package(root: Path, explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return ""
    proj = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
    return str(proj.get("name") or "").strip().replace("-", "_") if isinstance(proj, dict) else ""


def _resolve_cli_factory(root: Path, cli_module: str, package: str, require_cli: bool) -> str:
    if cli_module.strip():
        raw = cli_module.strip()
        return raw if ":" in raw else f"{raw}:build_parser"
    if not require_cli or not (pkg := _infer_package(root, package)):
        return ""
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        cfg = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("tool", {}).get(pkg, {})
        if factory := str(cfg.get("agent_cli", {}).get("parser_factory") or "").strip():
            return factory if ":" in factory else f"{factory}:build_parser"
    return f"{pkg}.cli:build_parser" if (root / "src" / pkg / "cli.py").is_file() else ""


def _walk_leaves(
    parser: argparse.ArgumentParser, prefix: tuple[str, ...] = ()
) -> list[tuple[str, ...]]:
    subs: dict[str, argparse.ArgumentParser] = {}
    seen: set[int] = set()
    for act in parser._actions:
        if isinstance(act, argparse._SubParsersAction):
            for k, v in act.choices.items():
                if isinstance(v, argparse.ArgumentParser) and id(v) not in seen:
                    seen.add(id(v))
                    subs[str(k)] = v
    if not subs:
        return [prefix] if prefix else []
    return [lf for k in sorted(subs) for lf in _walk_leaves(subs[k], (*prefix, k))]


def _check_cli_commands(root: Path, factory: str, real_rows: list[list[str]]) -> list[str]:
    mod_name, attr_name = factory.split(":", 1)
    if (src_dir := str((root / "src").resolve())) not in sys.path:
        sys.path.insert(0, src_dir)
    try:
        parser = getattr(importlib.import_module(mod_name), attr_name)()
    except (ImportError, AttributeError, TypeError, ValueError, SystemExit) as exc:
        return [f"failed to load CLI parser {factory!r}: {exc}"]
    if not isinstance(parser, argparse.ArgumentParser):
        return [f"{factory} did not return an argparse.ArgumentParser"]
    row_text = "\n".join(" | ".join(r) for r in real_rows)
    return [
        f"CLI leaf command {p[-1]!r} ({' '.join(p)}) missing from docs/feature-map.md"
        for p in _walk_leaves(parser)
        if not re.search(rf"(?<![A-Za-z0-9_-]){re.escape(' '.join(p))}(?![A-Za-z0-9_-])", row_text)
    ]


def _verify_cited_paths(root: Path, cited: list[str]) -> list[str]:
    errors: list[str] = []
    for tok in cited:
        rel, *node_parts = tok.split("::")
        fpath = root / rel
        if not fpath.exists():
            errors.append(f"referenced path does not exist: {tok}")
        elif node_parts and fpath.is_file() and not _verify_pytest_node(fpath, node_parts):
            errors.append(f"referenced pytest node does not exist: {tok}")
    return errors


def check(
    root: Path,
    *,
    feature_map: Path,
    cli_module: str = "",
    package: str = "",
    require_cli: bool = False,
    run_proofs: bool = False,
) -> int:
    target = feature_map if feature_map.is_absolute() else (root / feature_map)
    if not target.is_file():
        print("::error file=docs/feature-map.md::docs/feature-map.md is missing", file=sys.stderr)
        return 1
    rows = _parse_table_rows(target.read_text(encoding="utf-8", errors="replace"))
    if not rows:
        print("::error file=docs/feature-map.md::>=1 table data row required", file=sys.stderr)
        return 1
    real_rows = [r for r in rows if not _is_placeholder_row(r)]
    pkg = _infer_package(root, package)
    pkg_dir = root / "src" / pkg if pkg else Path()
    has_code = pkg_dir.is_dir() and any(
        p.name not in _CHASSIS_SUBPKGS and not p.name.startswith(".") for p in pkg_dir.iterdir()
    )
    cited, proofs, errors = _extract_tokens_and_proofs(rows)
    if has_code and not real_rows:
        errors.append(f"src/{pkg}/ has modules while docs/feature-map.md has only placeholders")
    errors.extend(_verify_cited_paths(root, cited))
    if factory := _resolve_cli_factory(root, cli_module, package, require_cli):
        errors.extend(_check_cli_commands(root, factory, real_rows))
    if errors:
        for err in errors:
            print(f"::error file=docs/feature-map.md::{err}", file=sys.stderr)
        return 1
    if run_proofs and proofs:
        cmd = [sys.executable, "-m", "pytest", "-q", "--no-cov", *proofs]
        if (rc := subprocess.run(cmd, cwd=root, check=False).returncode) != 0:  # noqa: S603 -- argv list, shell=False
            return rc
    print(f"docs/feature-map.md: verified {len(rows)} row(s), {len(cited)} referenced path(s).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--feature-map", type=Path, default=Path("docs/feature-map.md"))
    ap.add_argument("--cli-module", default="")
    ap.add_argument("--package", default="")
    ap.add_argument("--require-cli", action="store_true")
    ap.add_argument("--run-proofs", action="store_true")
    a = ap.parse_args(argv)
    return check(
        a.root.resolve(),
        feature_map=a.feature_map,
        cli_module=a.cli_module,
        package=a.package,
        require_cli=a.require_cli,
        run_proofs=a.run_proofs,
    )


if __name__ == "__main__":
    sys.exit(main())
