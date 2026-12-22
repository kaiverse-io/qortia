#!/usr/bin/env python3
"""Verify formal/stateful model sync_commit freshness and compiled Mermaid statecharts."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

MODEL_DIRS = ("specs", "docs/models")
MODEL_SUFFIXES = (".qnt", ".tla", ".lean", ".fsm.json")
_HEADER_RE = re.compile(
    r"^\s*(?:#|//|\\\*|--|\(\*+|\*)\s*(covers|sync_commit|chart_file)\s*:\s*(.+?)\s*(?:\*\))?\s*$"
)
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def _parse_headers(text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in text.splitlines()[:40]:
        if m := _HEADER_RE.match(line):
            headers[m.group(1)] = m.group(2).strip()
    return headers


def _clean_mmd(text: str) -> str:
    return re.sub(r"[\r\n]+|-->|:", " ", text).strip()


def _clean_state(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", text.strip())


def compile_fsm_mermaid(spec: dict[str, object]) -> str:
    """Deterministically compile a JSON FSM spec into Mermaid stateDiagram-v2."""
    initial = _clean_state(str(spec.get("initial") or ""))
    lines = ["stateDiagram-v2"]
    if initial:
        lines.append(f"    [*] --> {initial}")
    raw_transitions = spec.get("transitions")
    if isinstance(raw_transitions, list):
        for item in raw_transitions:
            if not isinstance(item, dict):
                continue
            src = _clean_state(str(item.get("from") or ""))
            dst = _clean_state(str(item.get("to") or ""))
            action = _clean_mmd(str(item.get("action") or ""))
            guard = _clean_mmd(str(item.get("guard") or ""))
            if not src or not dst:
                continue
            label = f"{action} [{guard}]" if (action and guard) else (action or guard)
            arrow = f"    {src} --> {dst}: {label}" if label else f"    {src} --> {dst}"
            lines.append(arrow)
    terminals = spec.get("terminal")
    if isinstance(terminals, list):
        for term in terminals:
            lines.append(f"    {_clean_state(str(term))} --> [*]")
    return "\n".join(lines) + "\n"


def _check_git_sync(root: Path, model_rel: str, sync_commit: str, covers: list[str]) -> list[str]:
    if not _SHA_RE.match(sync_commit):
        return [f"{model_rel}: invalid sync_commit {sync_commit!r} (expected 7-40 hex git SHA)"]
    git_exe = shutil.which("git")
    if not git_exe:
        return [f"{model_rel}: git is required to verify sync_commit {sync_commit}"]
    if not (root / ".git").exists():
        return [f"{model_rel}: missing .git repository; cannot verify sync_commit {sync_commit}"]
    cat = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [git_exe, "-C", str(root), "cat-file", "-t", sync_commit],
        capture_output=True,
        text=True,
        check=False,
    )
    if cat.returncode != 0 or cat.stdout.strip() != "commit":
        return [f"{model_rel}: sync_commit {sync_commit} does not exist in git history"]
    anc = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [git_exe, "-C", str(root), "merge-base", "--is-ancestor", sync_commit, "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if anc.returncode != 0:
        return [f"{model_rel}: sync_commit {sync_commit} is not an ancestor of HEAD"]
    diff = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [git_exe, "-C", str(root), "diff", "--name-only", sync_commit, "--", *covers],
        capture_output=True,
        text=True,
        check=False,
    )
    untracked = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
        [git_exe, "-C", str(root), "ls-files", "--others", "--exclude-standard", "--", *covers],
        capture_output=True,
        text=True,
        check=False,
    )
    drifted_list = sorted(
        {
            *(diff.stdout.strip().splitlines() if diff.returncode == 0 else ()),
            *(untracked.stdout.strip().splitlines() if untracked.returncode == 0 else ()),
        }
    )
    if drifted_list:
        drifted = ", ".join(drifted_list)
        return [
            f"{model_rel}: covered code changed since sync_commit {sync_commit} ({drifted}) — "
            "re-verify the model (including able-to-fail mutation check) and advance sync_commit"
        ]
    return []


def _parse_fsm_json(
    root: Path, rel: str, text: str, *, write_charts: bool
) -> tuple[list[str], str, list[str]]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        return [], "", [f"{rel}: invalid JSON FSM spec: {exc}"]
    if not isinstance(data, dict):
        return [], "", [f"{rel}: FSM spec must be a JSON object"]
    raw_covers = data.get("covers")
    covers = [str(c) for c in raw_covers] if isinstance(raw_covers, list) else []
    sync_commit = str(data.get("sync_commit") or "").strip()
    chart_rel = str(data.get("chart_file") or f"{rel[:-9]}.mmd").strip()
    rendered = compile_fsm_mermaid(data)
    chart_path = (root / chart_rel).resolve()
    if not chart_path.is_relative_to(root.resolve()):
        return [], "", [f"{rel}: chart_file {chart_rel!r} escapes repository root"]
    errs: list[str] = []
    if write_charts:
        chart_path.parent.mkdir(parents=True, exist_ok=True)
        chart_path.write_text(rendered, encoding="utf-8")
    elif not chart_path.is_file() or chart_path.read_text(encoding="utf-8") != rendered:
        errs.append(
            f"{rel}: compiled statechart {chart_rel} is missing or out of date — "
            "run `python3 scripts/check_formal_models.py --write-charts` (never hand-draw)"
        )
    return covers, sync_commit, errs


def _check_one_model(root: Path, mpath: Path, *, write_charts: bool) -> list[str]:
    rel = mpath.relative_to(root).as_posix()
    text = mpath.read_text(encoding="utf-8", errors="replace")
    errors: list[str] = []
    if mpath.name.endswith(".fsm.json"):
        covers, sync_commit, errs = _parse_fsm_json(root, rel, text, write_charts=write_charts)
        if errs and not covers and not sync_commit:
            return errs
        errors.extend(errs)
    else:
        hdrs = _parse_headers(text)
        covers = [c.strip() for c in hdrs.get("covers", "").split(",") if c.strip()]
        sync_commit = hdrs.get("sync_commit", "")
        if mpath.suffix == ".tla" and not mpath.with_suffix(".cfg").is_file():
            cfg_name = mpath.with_suffix(".cfg").name
            errors.append(f"{rel}: TLA+ model requires sibling {cfg_name}")
        if mpath.suffix == ".qnt" and (quint_exe := shutil.which("quint")):
            qres = subprocess.run(  # noqa: S603 -- quint resolved via shutil.which
                [quint_exe, "typecheck", str(mpath)],
                capture_output=True,
                text=True,
                check=False,
            )
            if qres.returncode != 0:
                detail = (qres.stderr.strip() or qres.stdout.strip()).splitlines()[:3]
                errors.append(f"{rel}: quint typecheck failed: {' | '.join(detail)}")
    if not covers:
        errors.append(f"{rel}: missing `covers:` declaration naming guarded src/ paths")
        return errors
    code_prefixes = ("src/", "scripts/", "infra/", "tests/")
    if not any(c.startswith(code_prefixes) for c in covers):
        errors.append(f"{rel}: `covers:` must include at least one code path under {code_prefixes}")
    errors.extend(
        f"{rel}: covered path {c!r} does not exist" for c in covers if not (root / c).exists()
    )
    if not sync_commit:
        errors.append(f"{rel}: missing `sync_commit:` SHA declaration")
    else:
        errors.extend(_check_git_sync(root, rel, sync_commit, covers))
    return errors


def check_models(root: Path, *, write_charts: bool = False) -> list[str]:
    model_files = [
        p
        for dname in MODEL_DIRS
        if (mdir := root / dname).is_dir()
        for p in sorted(mdir.rglob("*"))
        if p.is_file() and any(p.name.endswith(sfx) for sfx in MODEL_SUFFIXES)
    ]
    return [
        err
        for mpath in model_files
        for err in _check_one_model(root, mpath, write_charts=write_charts)
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument(
        "--write-charts",
        "--compile",
        dest="write_charts",
        action="store_true",
        help="Compile .fsm.json -> .mmd charts",
    )
    args = ap.parse_args(argv)
    errors = check_models(args.root.resolve(), write_charts=args.write_charts)
    if errors:
        for err in errors:
            print(f"::error::{err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
