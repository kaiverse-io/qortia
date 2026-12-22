#!/usr/bin/env python3
"""Deterministic AST, comment-ratchet, Markdown-sprawl, and steering-prose anti-slop gate."""

from __future__ import annotations

import argparse
import ast
import io
import os
import re
import shutil
import subprocess
import sys
import tokenize
import tomllib
from pathlib import Path

_ROOT_MD_A = ("README.md", "AGENTS.md", "CLAUDE.md", "CONSTITUTION.md", "OUTCOMES.md")
_ROOT_MD_B = ("ARCHITECTURE.md", "CONTRIBUTING.md", "CHANGELOG.md", "SECURITY.md", "LICENSE.md")
ALLOWED_ROOT_MD = frozenset((*_ROOT_MD_A, *_ROOT_MD_B))
ALLOWED_MD_PREFIXES = ("docs/", ".agents/", ".claude/", ".github/", ".opengrep/", "prompts/")
BASELINE_FILE = ".anti-slop-baseline.txt"
_ERROR_RE = re.compile(r"^::error file=([^,:]+)(?:,line=\d+)?::([A-Z]+-SLOP-\d+)\b")
ALLOWED_README_TREES = frozenset({"evals", "tests", "schemas", "specs", "infra"})
STEERING_MD_GLOBS = ("AGENTS.md", "CONSTITUTION.md")
_SKIP_A = (".git", ".venv", ".terraform", "node_modules", ".cache", "__pycache__", "graphify-out")
_SKIP_B = (".pytest_cache", ".mypy_cache", ".ruff_cache", "build", "dist")
SKIP_DIRS = frozenset((*_SKIP_A, *_SKIP_B))
MOCK_MODULES = frozenset({"unittest.mock", "mock", "pytest_mock"})
MOCK_SYMBOLS = frozenset({"Mock", "MagicMock", "AsyncMock", "NonCallableMock", "patch"})

_SUPPRESSION_RE = re.compile(r"^#\s*(?:ruff:\s*)?(noqa|type:\s*ignore)\b(.*)$", re.IGNORECASE)
_NOQA_CODE_RE = re.compile(r"^:\s*[A-Za-z]+\d+")
_TYPE_IGNORE_CODE_RE = re.compile(r"^\[\s*[A-Za-z][A-Za-z0-9_,\s-]*\]")
_UNTRACKED_TODO_RE = re.compile(
    r"^#\s*(?:TODO|FIXME|XXX)\b(?!\((?:#\d+|GH-\d+|ADR-\d+|[A-Z]+-\d+)\):)",
    re.IGNORECASE,
)
_ALIBI_RE = re.compile(
    r"^#\s*(?:HACK|WORKAROUND|TEMP(?:ORARY)?)\b|\b(?:fine for now|do not remove)\b",
    re.IGNORECASE,
)
_BANNER_RE = re.compile(r"^#\s*[-=*~─━]{6,}\s*$")
_NARRATION_RE = re.compile(
    r"^#\s*(?:Arrange|Act|Assert|Given|When|Then|Step\s+\d+\b|"
    r"(?:Initialize|Increment|Decrement|Return\s+the|Loop\s+(?:over|through)|"
    r"Iterate\s+(?:over|through)|Set\s+up\s+the)\b)\s*:?",
    re.IGNORECASE,
)
_BIDI_EXTS = (".py", ".sh", ".md", ".json", ".yaml", ".yml", ".toml")
_CITATION_RE = re.compile(r"(?:https?://|\bADR-\d+|\bRFC\s*\d+|#\d{2,}|\bGH-\d+|\[Why:)")
_AI_BUZZWORDS_RE = re.compile(
    r"\b(delve|delves|delving|pivotal|testament|vibrant|tapestry|utilize|utilizes|utilizing|"
    r"it is important to note that|in order to)\b",
    re.IGNORECASE,
)
_RESTATED_LABEL_RE = re.compile(r"^\s*[-*]?\s*\*\*([A-Za-z]{4,}):\*\*\s+\1\b", re.IGNORECASE)
_TOK_EX_A = (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING)
_TOK_EX_B = (tokenize.ENDMARKER, tokenize.INDENT, tokenize.DEDENT)
_CODE_TOKEN_EXCLUDE = frozenset((*_TOK_EX_A, *_TOK_EX_B))


def _load_config(root: Path) -> tuple[str, float, int, tuple[str, ...]]:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return "", 0.08, 30, ()
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    pkg = str(data.get("project", {}).get("name", "")).strip().replace("-", "_")
    cfg = data.get("tool", {}).get(pkg, {}).get("anti_slop", {}) if pkg else {}
    ratio = float(cfg.get("max_comment_ratio", 0.08))
    min_lines = int(cfg.get("min_lines_for_ratio", 30))
    extra_md = tuple(str(x) for x in cfg.get("extra_allowed_markdown_prefixes", ()))
    return pkg, ratio, min_lines, extra_md


def _iter_repo_files(root: Path, explicit_paths: list[Path]) -> list[Path]:
    if explicit_paths:
        return [p.resolve() for p in explicit_paths if p.is_file()]
    if (root / ".git").exists() and (git_exe := shutil.which("git")):
        cmd = [
            git_exe,
            "-C",
            str(root),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ]
        res = subprocess.run(cmd, capture_output=True, check=False)  # noqa: S603 -- git resolved via _which_git
        if res.returncode == 0:
            out: list[Path] = []
            for raw in res.stdout.split(b"\x00"):
                if not raw:
                    continue
                cand = root / raw.decode("utf-8", errors="replace")
                if cand.is_file():
                    out.append(cand)
            return out
    found: list[Path] = []
    for dirpath, dirs, filenames in os.walk(root, topdown=True):
        dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
        found.extend(Path(dirpath) / name for name in sorted(filenames))
    return found


def _check_bidi(rel: str, text: str) -> list[str]:
    errs: list[str] = []
    for ln, line in enumerate(text.splitlines(), 1):
        for ch in line:
            cp = ord(ch)
            if 0x202A <= cp <= 0x202E or 0x2066 <= cp <= 0x2069:
                errs.append(f"::error file={rel},line={ln}::SEC-SLOP-010 BiDi override U+{cp:04X}")
                break
    return errs


def _markdown_allowed(rel: str, extra_prefixes: tuple[str, ...]) -> bool:
    if rel in ALLOWED_ROOT_MD or rel.startswith(ALLOWED_MD_PREFIXES + extra_prefixes):
        return True
    parts = rel.split("/")
    return parts[-1] == "README.md" and parts[0] in ALLOWED_README_TREES


def _check_steering_prose(rel: str, text: str) -> list[str]:
    is_steering = rel in STEERING_MD_GLOBS or (
        rel.startswith(".agents/skills/") and rel.endswith("/SKILL.md")
    )
    if not is_steering:
        return []
    errors: list[str] = []
    in_fence = False
    for idx, line in enumerate(text.splitlines(), start=1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        scrubbed = re.sub(r"`[^`]*`", "", line)
        if hit := _AI_BUZZWORDS_RE.search(scrubbed):
            errors.append(
                f"::error file={rel},line={idx}::PROSE-SLOP-009 steering file uses AI filler "
                f"{hit.group(0)!r} — state concrete mechanism or cut"
            )
        if _RESTATED_LABEL_RE.match(scrubbed):
            errors.append(
                f"::error file={rel},line={idx}::PROSE-SLOP-009 bold label restates its own "
                "opening word — lead directly with the fact"
            )
    return errors


def _call_verifies(
    func: ast.expr,
    helpers: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    visited: set[str],
) -> bool:
    if isinstance(func, ast.Attribute):
        if func.attr in {"raises", "warns", "deprecated_call", "fail"} or func.attr.startswith(
            "assert"
        ):
            return True
        is_self = isinstance(func.value, ast.Name) and func.value.id in {"self", "cls"}
        return (
            is_self
            and func.attr in helpers
            and func.attr not in visited
            and _has_verification(helpers[func.attr], helpers, visited | {func.attr})
        )
    if isinstance(func, ast.Name):
        if func.id in {"run_state_machine_as_test", "fail"} or func.id.startswith("assert"):
            return True
        return (
            func.id in helpers
            and func.id not in visited
            and _has_verification(helpers[func.id], helpers, visited | {func.id})
        )
    return False


def _has_verification(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    helpers: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    seen: set[str] | None = None,
) -> bool:
    visited = seen or set()
    if any(
        "mark.skip" in ast.unparse(d) or "mark.xfail" in ast.unparse(d) for d in fn.decorator_list
    ):
        return True
    return any(
        isinstance(n, ast.Assert)
        or (isinstance(n, ast.Call) and _call_verifies(n.func, helpers, visited))
        for n in ast.walk(fn)
    )


def _is_tautology(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Constant):
        return bool(expr.value)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return isinstance(expr.operand, ast.Constant) and not bool(expr.operand.value)
    if isinstance(expr, ast.BoolOp):
        vals = [_is_tautology(v) for v in expr.values]
        return all(vals) if isinstance(expr.op, ast.And) else any(vals)
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and len(expr.comparators) == 1:
        rhs = expr.comparators[0]
        if isinstance(expr.ops[0], (ast.Eq, ast.Is)) and ast.dump(expr.left) == ast.dump(rhs):
            return True
        return isinstance(expr.left, ast.Constant) and isinstance(rhs, ast.Constant)
    return False


def _classify_comment_text(rel: str, ln: int, text: str) -> tuple[str | None, bool]:
    if (ln == 1 and text.startswith("#!")) or text.startswith(
        ("# CHASSIS-OWNED", "# SPDX-License-Identifier:", "# Copyright")
    ):
        return None, False
    if sup := _SUPPRESSION_RE.match(text):
        kind, tail = sup.group(1).lower(), sup.group(2).strip()
        parts = re.split(r"--|#", tail, maxsplit=1)
        code_part = parts[0].strip()
        has_code = bool(
            _NOQA_CODE_RE.match(code_part)
            if kind == "noqa"
            else _TYPE_IGNORE_CODE_RE.match(code_part)
        )
        has_reason = len(parts) >= 2 and len(parts[1].strip()) >= 4
        test_scoped_type_ignore = rel.startswith("tests/") and kind != "noqa" and has_code
        if not has_code or (not has_reason and not test_scoped_type_ignore):
            return (
                f"::error file={rel},line={ln}::TOK-SLOP-004 {sup.group(1)} requires a "
                "specific code and rationale (e.g. `# noqa: S603 -- argv list, shell=False`)",
                False,
            )
        return None, False
    err: str | None = None
    if _UNTRACKED_TODO_RE.match(text):
        err = (
            f"::error file={rel},line={ln}::TOK-SLOP-005 untracked TODO/FIXME; "
            "cite an issue or ADR (`# TODO(#123): ...` or `# TODO(ADR-004): ...`)"
        )
    elif _BANNER_RE.match(text):
        err = f"::error file={rel},line={ln}::TOK-SLOP-005 remove ASCII divider banner"
    elif _NARRATION_RE.match(text):
        err = f"::error file={rel},line={ln}::TOK-SLOP-005 remove step/what narration comment"
    elif _ALIBI_RE.search(text) and not _CITATION_RE.search(text):
        err = f"::error file={rel},line={ln}::TOK-SLOP-005 workaround comment without issue/ADR/URL"
    return err, not _CITATION_RE.search(text)


def _check_comments(rel: str, src: str, *, max_ratio: float, min_lines: int) -> list[str]:
    errors: list[str] = []
    prose_comments = 0
    code_lines: set[int] = set()
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError) as exc:
        return [f"::error file={rel}::TOK-SLOP-000 invalid Python token syntax: {exc}"]
    for tok in tokens:
        if tok.type not in _CODE_TOKEN_EXCLUDE:
            code_lines.add(tok.start[0])
        elif tok.type == tokenize.COMMENT:
            err, is_prose = _classify_comment_text(rel, tok.start[0], tok.string.strip())
            if err:
                errors.append(err)
            prose_comments += int(is_prose)
    if len(code_lines) >= min_lines and (prose_comments / len(code_lines)) > max_ratio:
        pct = (prose_comments / len(code_lines)) * 100
        errors.append(
            f"::error file={rel}::TOK-SLOP-006 non-citation comment density {prose_comments}/"
            f"{len(code_lines)} ({pct:.1f}%) exceeds {max_ratio * 100:.0f}% ceiling — delete "
            "restatement comments and keep only external-constraint notes"
        )
    return errors


def _check_src_sleep(rel: str, tree: ast.AST, pkg: str) -> list[str]:
    mod_aliases: set[str] = {"time", "asyncio"}
    sleep_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mod_aliases.update(a.asname or a.name for a in node.names if a.name in mod_aliases)
        elif isinstance(node, ast.ImportFrom) and node.module in {"time", "asyncio"}:
            sleep_aliases.update(a.asname or a.name for a in node.names if a.name == "sleep")
    errors: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        hit_attr = (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "sleep"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in mod_aliases
        )
        hit_name = isinstance(node.func, ast.Name) and node.func.id in sleep_aliases
        if hit_attr or hit_name:
            errors.append(
                f"::error file={rel},line={node.lineno}::AST-SLOP-008 raw sleep() in src/ "
                f"outside adapters/; inject a clock/backoff in `{pkg or '<pkg>'}.adapters`"
            )
    return errors


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    doc_types = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, doc_types)
        and n.body
        and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }


def _patch_arg_str_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        is_patch = (isinstance(fn, ast.Name) and fn.id == "patch") or (
            isinstance(fn, ast.Attribute)
            and (fn.attr == "patch" or (isinstance(fn.value, ast.Name) and fn.value.id == "patch"))
        )
        if is_patch:
            ids.update(id(s) for a in node.args for s in ast.walk(a) if isinstance(s, ast.Constant))
    return ids


def _detect_mock_isolation(tree: ast.AST, pkg: str) -> tuple[bool, bool]:
    uses_mock = touches_sut = False
    sut_roots = {pkg, "scripts", "evals"} - {""}
    excluded = _docstring_constant_ids(tree) | _patch_arg_str_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            uses_mock |= any(a.name in MOCK_MODULES for a in node.names)
            touches_sut |= any(a.name.split(".")[0] in sut_roots for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            uses_mock |= mod in MOCK_MODULES or any(a.name in MOCK_SYMBOLS for a in node.names)
            touches_sut |= mod.split(".")[0] in sut_roots or node.level > 0
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                uses_mock |= "mocker" in {a.arg for a in (*node.args.args, *node.args.kwonlyargs)}
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "mocker":
                uses_mock |= node.attr in (*MOCK_SYMBOLS, "spy", "stub")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            s_ok = ("scripts/", "evals/", pkg or "__none__")
            touches_sut |= id(node) not in excluded and any(r in node.value for r in s_ok)
    return uses_mock, touches_sut


def _check_ast(rel: str, src: str, *, pkg: str) -> list[str]:
    try:
        tree = ast.parse(src, filename=rel)
    except SyntaxError as exc:
        return [f"::error file={rel},line={exc.lineno or 1}::AST-SLOP-000 syntax: {exc.msg}"]
    ad_re = rf"^src/{re.escape(pkg)}/adapters/" if pkg else r"^src/[^/]+/adapters/"
    in_src = rel.startswith("src/") and not re.match(ad_re, rel)
    errors = _check_src_sleep(rel, tree, pkg) if in_src else []
    fname = Path(rel).name
    if not (rel.startswith("tests/") and (fname.startswith("test_") or fname.endswith("_test.py"))):
        return errors
    uses_mock, touches_sut = _detect_mock_isolation(tree, pkg)
    if uses_mock and not touches_sut:
        errors.append(
            f"::error file={rel}::AST-SLOP-003 mock-only test never exercises `{pkg or 'src/'}`"
        )
    helpers = {
        n.name: n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("test_")
    }
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_") and not _has_verification(node, helpers):
                msg = f"AST-SLOP-001 `{node.name}` has no verification"
                errors.append(f"::error file={rel},line={node.lineno}::{msg}")
        elif isinstance(node, ast.Assert) and _is_tautology(node.test):
            errors.append(
                f"::error file={rel},line={node.lineno}::AST-SLOP-002 tautological assertion"
            )
    return errors


def _load_baseline(root: Path) -> dict[tuple[str, str], int]:
    bfile = root / BASELINE_FILE
    if not bfile.is_file():
        return {}
    allowed: dict[tuple[str, str], int] = {}
    for raw in bfile.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[2].isdigit():
            allowed[(parts[0], parts[1])] = int(parts[2])
    return allowed


def _group_errors(errors: list[str]) -> dict[tuple[str, str], list[str]]:
    grouped: dict[tuple[str, str], list[str]] = {}
    for err in errors:
        m = _ERROR_RE.match(err)
        key = (m.group(1), m.group(2)) if m else ("<repo>", "UNKNOWN")
        grouped.setdefault(key, []).append(err)
    return grouped


def _group_metric(code: str, group: list[str]) -> int:
    if code == "TOK-SLOP-006" and (m := re.search(r"density (\d+)/", group[0])):
        return int(m.group(1))
    return len(group)


def _apply_baseline(errors: list[str], baseline: dict[tuple[str, str], int]) -> list[str]:
    if not baseline:
        return errors
    kept: list[str] = []
    for key, group in _group_errors(errors).items():
        ceiling = baseline.get(key)
        count = _group_metric(key[1], group)
        if ceiling is None:
            kept.extend(group)
        elif count > ceiling:
            kept.extend(group)
            kept.append(
                f"::error file={key[0]}::{key[1]} count {count} exceeds "
                f"{BASELINE_FILE} ratchet ceiling ({ceiling})"
            )
        elif count < ceiling:
            print(f"::notice file={key[0]}::{key[1]} dropped {ceiling}->{count}; tighten baseline")
    return kept


def _write_baseline(root: Path, errors: list[str]) -> int:
    bfile = root / BASELINE_FILE
    grouped = _group_errors(errors)
    if not grouped:
        if bfile.exists():
            bfile.unlink()
        return 0
    rows = [
        "# Anti-slop baseline ratchet — counts may only decrease, never increase.",
        *[f"{r}\t{c}\t{_group_metric(c, g)}" for (r, c), g in sorted(grouped.items())],
    ]
    bfile.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."), help="Repository root")
    ap.add_argument(
        "--write-baseline",
        action="store_true",
        help="Write current per-file rule counts to .anti-slop-baseline.txt (ratchet floor)",
    )
    ap.add_argument("paths", nargs="*", type=Path, help="Optional subset of files for inner loop")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    pkg, max_ratio, min_lines, extra_md = _load_config(root)

    errors: list[str] = []
    for path in _iter_repo_files(root, args.paths):
        if not path.is_relative_to(root):
            continue
        rel = path.relative_to(root).as_posix()
        if rel.endswith(_BIDI_EXTS):
            text = path.read_text(encoding="utf-8", errors="replace")
            errors.extend(_check_bidi(rel, text))
        if rel.endswith(".md"):
            if not _markdown_allowed(rel, extra_md):
                errors.append(
                    f"::error file={rel}::MD-SLOP-007 unsolicited Markdown file `{rel}` — place "
                    "durable docs under `docs/` (Diataxis) or lessons under `.agents/memory/`"
                )
            errors.extend(_check_steering_prose(rel, text))
        elif rel.endswith(".py"):
            errors.extend(_check_comments(rel, text, max_ratio=max_ratio, min_lines=min_lines))
            errors.extend(_check_ast(rel, text, pkg=pkg))

    if args.write_baseline:
        if args.paths:
            print("--write-baseline requires a full-repository scan", file=sys.stderr)
            return 2
        return _write_baseline(root, errors)

    errors = _apply_baseline(errors, _load_baseline(root))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
