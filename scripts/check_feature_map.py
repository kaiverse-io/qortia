#!/usr/bin/env python3
"""Verify docs/feature-map.md exists, cited repo paths resolve, and CLI leaves are listed."""

from __future__ import annotations

import argparse
import importlib
import re
import sys
import tomllib
from pathlib import Path

PATH_PREFIXES = ("src/", "tests/", "scripts/", "agents/", "schemas/", "docs/", "prompts/", "evals/")
ROOT_FILENAMES = frozenset(
    {"AGENTS.md", "OUTCOMES.md", "CONSTITUTION.md", "ARCHITECTURE.md", "justfile", "pyproject.toml"}
)
_SEPARATOR_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")


def _is_separator(line: str) -> bool:
    if not _SEPARATOR_RE.match(line):
        return False
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return bool(cells) and all("-" in c and set(c) <= set("-:") for c in cells)


def _split_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _parse_table_rows(text: str) -> list[list[str]]:
    """Return data rows from markdown tables, skipping fenced blocks, headers, and separators."""
    rows: list[list[str]] = []
    in_fence = False
    in_table = False
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            in_table = False
            continue
        if in_fence or not stripped.startswith("|"):
            in_table = False
            continue
        if in_table:
            if not _is_separator(stripped):
                rows.append(_split_row(stripped))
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
    if any(ch in token for ch in "*?<>") or "..." in token:
        return False
    return token.startswith(PATH_PREFIXES) or token in ROOT_FILENAMES


def _extract_repo_paths(rows: list[list[str]]) -> list[str]:
    paths: list[str] = []
    for cells in rows:
        if _is_placeholder_row(cells):
            continue
        for cell in cells:
            for match in _CODE_SPAN_RE.finditer(cell):
                token = match.group(1).strip()
                if _is_repo_path(token):
                    paths.append(token)
    return sorted(set(paths))


def _infer_package(root: Path, explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return ""
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    proj = data.get("project", {})
    if isinstance(proj, dict) and isinstance(proj.get("name"), str):
        return proj["name"].strip().replace("-", "_")
    return ""


def _resolve_cli_factory(root: Path, cli_module: str, package: str, require_cli: bool) -> str:
    if cli_module.strip():
        raw = cli_module.strip()
        return raw if ":" in raw else f"{raw}:build_parser"
    if not require_cli:
        return ""
    pkg = _infer_package(root, package)
    if not pkg:
        return ""
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        cfg = data.get("tool", {}).get(pkg, {}).get("agent_cli", {})
        if isinstance(cfg, dict):
            factory = str(cfg.get("parser_factory") or "").strip()
            if factory:
                return factory if ":" in factory else f"{factory}:build_parser"
    if (root / "src" / pkg / "cli.py").is_file():
        return f"{pkg}.cli:build_parser"
    return ""


def _load_parser(root: Path, factory: str) -> argparse.ArgumentParser:
    mod_name, attr_name = factory.split(":", 1)
    src_dir = str((root / "src").resolve())
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    module = importlib.import_module(mod_name)
    builder = getattr(module, attr_name)
    parser = builder()
    if not isinstance(parser, argparse.ArgumentParser):
        raise TypeError(f"{factory} did not return an argparse.ArgumentParser")
    return parser


def _walk_leaf_commands(
    parser: argparse.ArgumentParser, prefix: tuple[str, ...] = ()
) -> list[tuple[str, ...]]:
    subs: dict[str, argparse.ArgumentParser] = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                if isinstance(sub, argparse.ArgumentParser):
                    subs[str(name)] = sub
    if not subs:
        return [prefix] if prefix else []
    leaves: list[tuple[str, ...]] = []
    for name in sorted(subs):
        leaves.extend(_walk_leaf_commands(subs[name], (*prefix, name)))
    return leaves


def _check_cli_commands(root: Path, factory: str, text: str) -> list[str]:
    try:
        parser = _load_parser(root, factory)
    except Exception as exc:
        return [f"failed to load CLI parser {factory!r}: {exc}"]
    errors: list[str] = []
    for parts in _walk_leaf_commands(parser):
        leaf = parts[-1]
        pattern = rf"(?<![A-Za-z0-9_-]){re.escape(leaf)}(?![A-Za-z0-9_-])"
        if not re.search(pattern, text):
            errors.append(
                f"CLI leaf command {leaf!r} ({' '.join(parts)}) missing from docs/feature-map.md"
            )
    return errors


def check(
    root: Path,
    *,
    feature_map: Path,
    cli_module: str = "",
    package: str = "",
    require_cli: bool = False,
) -> int:
    """Validate feature map existence, table rows, cited repo paths, and CLI commands."""
    target = feature_map if feature_map.is_absolute() else (root / feature_map)
    if not target.is_file():
        print("::error file=docs/feature-map.md::docs/feature-map.md is missing", file=sys.stderr)
        return 1

    text = target.read_text(encoding="utf-8", errors="replace")
    rows = _parse_table_rows(text)
    if not rows:
        print(
            "::error file=docs/feature-map.md::docs/feature-map.md must contain "
            "at least 1 markdown table data row",
            file=sys.stderr,
        )
        return 1

    errors: list[str] = []
    cited_paths = _extract_repo_paths(rows)
    for rel in cited_paths:
        if not (root / rel).exists():
            errors.append(f"referenced path does not exist: {rel}")

    factory = _resolve_cli_factory(root, cli_module, package, require_cli)
    if factory:
        errors.extend(_check_cli_commands(root, factory, text))

    if errors:
        for err in errors:
            print(f"::error file=docs/feature-map.md::{err}", file=sys.stderr)
        return 1

    print(
        f"docs/feature-map.md: verified {len(rows)} row(s), {len(cited_paths)} referenced path(s)."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for _ci-feature-map."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."), help="Repository root")
    ap.add_argument("--feature-map", type=Path, default=Path("docs/feature-map.md"))
    ap.add_argument("--cli-module", default="", help="Parser factory module[:callable]")
    ap.add_argument("--package", default="", help="Python package name")
    ap.add_argument("--require-cli", action="store_true", help="Check CLI when present")
    args = ap.parse_args(argv)
    return check(
        args.root.resolve(),
        feature_map=args.feature_map,
        cli_module=args.cli_module,
        package=args.package,
        require_cli=args.require_cli,
    )


if __name__ == "__main__":
    sys.exit(main())
