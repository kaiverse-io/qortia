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
    f = cells[0].lower() if cells else ""
    return f.startswith("_example") or "example — replace" in f or "example - replace" in f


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
    node_types = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for part in qualparts:
        clean = part.split("[", 1)[0]
        body = getattr(scope, "body", [])
        nxt = next((n for n in body if isinstance(n, node_types) and n.name == clean), None)
        if nxt is None:
            return False
        scope = nxt
    return True


def _just_recipes(root: Path) -> set[str]:
    jf = root / "justfile"
    if not jf.is_file():
        return set()
    rx = r"^([A-Za-z_][A-Za-z0-9_-]*)(?:\s[^:]*)?:(?!=)"
    lines = jf.read_text(encoding="utf-8", errors="replace").splitlines()
    return {
        m.group(1)
        for ln in lines
        if not ln.startswith((" ", "\t", "#", "[")) and ":=" not in ln and (m := re.match(rx, ln))
    }


def _extract_tokens_and_proofs(rows: list[list[str]], recipes: set[str]):
    paths, proofs, errors, pfx = [], [], [], ("tests/", "evals/")
    for cells in rows:
        if _is_placeholder_row(cells):
            continue
        if len(cells) < 4:
            errors.append(f"feature row {cells[0]!r} must have 4 columns")
            continue
        toks = (p for c in cells for m in _CODE_SPAN_RE.finditer(c) for p in m.group(1).split())
        paths.extend(p for p in toks if _is_repo_path(p))
        spans = [m.group(1).strip() for m in _CODE_SPAN_RE.finditer(cells[3])]
        if not any(_valid_test_span(s, pfx, recipes) for s in spans):
            errors.append(f"feature {cells[0]!r} Tests must cite tests/, evals/, pytest, or just")
        for s in spans:
            sp = s.split()
            if s.startswith("just ") and len(sp) >= 2 and recipes and sp[1] not in recipes:
                errors.append(f"feature {cells[0]!r} cites unknown just recipe {sp[1]!r}")
            tok = s.removeprefix("pytest ").strip()
            if tok.startswith("tests/") and not any(ch in tok for ch in "*?<>"):
                proofs.append(tok)
    return sorted(set(paths)), sorted(set(proofs)), errors


def _valid_test_span(s: str, pfx: tuple[str, ...], recipes: set[str]) -> bool:
    sp = s.split()
    return (
        s.startswith(pfx)
        or (s.startswith("pytest ") and any(t.startswith(pfx) for t in sp[1:]))
        or (s.startswith("just ") and len(sp) >= 2 and (not recipes or sp[1] in recipes))
    )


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
    ep = (m.group(1) for r in real_rows if len(r) > 1 for m in _CODE_SPAN_RE.finditer(r[1]))
    entry_text = "\n".join(ep)
    return [
        f"CLI leaf command {p[-1]!r} ({' '.join(p)}) missing from Entry point column"
        for p in _walk_leaves(parser)
        if not re.search(rf"(?<![\w-]){re.escape(' '.join(p))}(?![\w-])", entry_text)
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


def check(root: Path, **kw: object) -> int:
    fm = Path(str(kw.get("feature_map") or "docs/feature-map.md"))
    target = fm if fm.is_absolute() else (root / fm)
    if not target.is_file():
        print("::error file=docs/feature-map.md::docs/feature-map.md is missing", file=sys.stderr)
        return 1
    rows = _parse_table_rows(target.read_text(encoding="utf-8", errors="replace"))
    if not rows:
        print("::error file=docs/feature-map.md::>=1 table data row required", file=sys.stderr)
        return 1
    real_rows = [r for r in rows if not _is_placeholder_row(r)]
    pkg = _infer_package(root, str(kw.get("package") or ""))
    pkg_dir = root / "src" / pkg if pkg else Path()
    has_code = pkg_dir.is_dir() and any(
        p.name not in _CHASSIS_SUBPKGS and not p.name.startswith(".") for p in pkg_dir.iterdir()
    )
    cited, proofs, errors = _extract_tokens_and_proofs(rows, _just_recipes(root))
    if has_code and not real_rows:
        errors.append(f"src/{pkg}/ has modules while docs/feature-map.md has only placeholders")
    errors.extend(_verify_cited_paths(root, cited))
    cli_mod, req_cli = str(kw.get("cli_module") or ""), bool(kw.get("require_cli"))
    if factory := _resolve_cli_factory(root, cli_mod, str(kw.get("package") or ""), req_cli):
        errors.extend(_check_cli_commands(root, factory, real_rows))
    if errors:
        for err in errors:
            print(f"::error file=docs/feature-map.md::{err}", file=sys.stderr)
        return 1
    if bool(kw.get("run_proofs")) and proofs:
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
    kw = {k: getattr(a, k) for k in ("feature_map", "cli_module", "package", "require_cli")}
    return check(a.root.resolve(), **kw, run_proofs=a.run_proofs)


if __name__ == "__main__":
    sys.exit(main())
