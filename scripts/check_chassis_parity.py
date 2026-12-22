#!/usr/bin/env python3
"""Anti-drift parity gate verifying stamped pyproject.toml and .importlinter floors."""

from __future__ import annotations

import argparse
import pathlib
import re
import sys
import tomllib

_REQUIRED_RUFF_RULES = frozenset(
    {
        "E",
        "W",
        "F",
        "I",
        "S",
        "C901",
        "UP",
        "B",
        "N",
        "RUF",
        "PGH",
        "BLE",
        "TID",
        "ERA",
        "T20",
        "PT",
        "SIM",
        "PIE",
    }
)
_PY_VER_RE = re.compile(r"(\d+\.\d+)")
_WAIVER_RE = re.compile(r"#\s*parity-waiver:\s*ADR-\d+", re.IGNORECASE)


def _check_pyproject(root: pathlib.Path) -> list[str]:
    pp = root / "pyproject.toml"
    if not pp.is_file():
        return []
    errors: list[str] = []
    data = tomllib.loads(pp.read_text(encoding="utf-8"))
    ruff_cfg = data.get("tool", {}).get("ruff", {})
    select_raw = ruff_cfg.get("lint", {}).get("select", [])
    selected = {str(item) for item in select_raw} if isinstance(select_raw, list) else set()
    missing_ruff = sorted(_REQUIRED_RUFF_RULES - selected)
    if missing_ruff:
        errors.append(
            "::error file=pyproject.toml::ruff lint.select dropped chassis baseline rules: "
            f"{', '.join(missing_ruff)} — reconcile during copier update."
        )
    mypy_cfg = data.get("tool", {}).get("mypy", {})
    for key in ("strict", "warn_unreachable", "warn_unused_ignores"):
        if mypy_cfg.get(key) is not True:
            errors.append(
                f"::error file=pyproject.toml::[tool.mypy] {key} must be true (anti-drift floor)."
            )
    req_py = str(data.get("project", {}).get("requires-python", ""))
    req_m = _PY_VER_RE.search(req_py)
    mypy_py = str(mypy_cfg.get("python_version", ""))
    ruff_target = str(ruff_cfg.get("target-version", "")).lstrip("py")
    if req_m:
        major_minor = req_m.group(1)
        if mypy_py and mypy_py != major_minor:
            errors.append(
                f"::error file=pyproject.toml::mypy python_version ({mypy_py}) != "
                f"requires-python ({major_minor})."
            )
        expected_ruff = major_minor.replace(".", "")
        if ruff_target and ruff_target != expected_ruff:
            errors.append(
                f"::error file=pyproject.toml::ruff target-version (py{ruff_target}) != "
                f"requires-python (py{expected_ruff})."
            )
    return errors


def _check_importlinter(root: pathlib.Path) -> list[str]:
    il = root / ".importlinter"
    if not il.is_file():
        return []
    text = il.read_text(encoding="utf-8", errors="replace")
    if _WAIVER_RE.search(text):
        return []
    if "exclude_type_checking_imports = False" not in text:
        return [
            "::error file=.importlinter::missing 'exclude_type_checking_imports = False' "
            "(add it back or cite '# parity-waiver: ADR-NNN')."
        ]
    return []


def check_parity(root: pathlib.Path) -> list[str]:
    return [*_check_pyproject(root), *_check_importlinter(root)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    args = ap.parse_args(argv)
    errors = check_parity(args.root.resolve())
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Chassis parity gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
