#!/usr/bin/env python3
"""Enforce OUTCOMES.md, docs/explanation/customers.md, and feat: PR contracts (stdlib only)."""

from __future__ import annotations

import argparse
import datetime
import os
import pathlib
import re
import sys

_VALID_EVIDENCE = frozenset({"observed", "inferred", "hypothesis", "unknown"})
_VALID_STATUS = frozenset({"draft", "active"})
_PLACEHOLDERS = frozenset(
    {
        "",
        "tbd",
        "todo",
        "fixme",
        "n/a",
        "na",
        "none",
        "fill me",
        "placeholder",
        "filled",
        "example",
        "...",
        "-",
        "—",
        "???",
        "xxx",
    }
)
_SEP_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_BOT_AUTHORS = frozenset({"dependabot[bot]", "renovate[bot]", "release-please[bot]"})
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_NUM_PREFIX_RE = re.compile(r"^\d+\.\s*")
_OUTCOMES_SECTIONS = (
    "Working backwards",
    "ICP & personas",
    "North Star",
    "KPIs",
    "Guardrail counter-metrics",
    "Discovery & assumption log",
    "Sunset and prune triggers",
)
_CUSTOMERS_SECTIONS = (
    "Ideal Customer Profile (ICP)",
    "Personas",
    "Discovery & Assumption Log",
    "Evolution Log",
)
_PERSONA_PAT = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*Target Persona:\*\*|"
    r"\*\*Target Persona\*\*:|Target Persona:)[ \t]*(.*)$",
    re.IGNORECASE | re.MULTILINE,
)
_KPI_PAT = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*OUTCOMES\.md KPI / Guardrail:\*\*|"
    r"\*\*OUTCOMES\.md KPI / Guardrail\*\*:|OUTCOMES\.md KPI / Guardrail:)[ \t]*(.*)$",
    re.IGNORECASE | re.MULTILINE,
)


def _parse_frontmatter(text: str) -> dict[str, str] | None:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        return None
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        kv = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if kv:
            meta[kv.group(1).lower()] = kv.group(2).strip().strip("\"'")
    return meta


def _valid_iso_date(raw: str) -> bool:
    try:
        datetime.date.fromisoformat(raw.strip().strip("\"'"))
        return True
    except ValueError:
        return False


def _is_placeholder(val: str) -> bool:
    clean = re.sub(r"[`*_]", "", val).strip()
    if clean.lower() in _PLACEHOLDERS:
        return True
    return len(re.findall(r"[A-Za-z0-9]", clean)) < 2


def _norm_label(raw: str) -> str:
    clean = re.sub(r"[`*_]", "", raw).strip()
    clean = _NUM_PREFIX_RE.sub("", clean).strip()
    return re.sub(r"\s+", " ", clean).lower()


def _metric_title(raw: str) -> str:
    bold = re.search(r"\*\*([^*]+)\*\*", raw)
    if bold:
        return _norm_label(bold.group(1))
    head = re.split(r"\s+[\u2014\u2013-]\s+", raw, maxsplit=1)[0]
    return _norm_label(head)


def _section_body(text: str, heading_prefix: str) -> str | None:
    pat = rf"^## {re.escape(heading_prefix)}(?:[^\n]*)\n(.*?)(?=^## |\Z)"
    match = re.search(pat, text, re.MULTILINE | re.DOTALL)
    return match.group(1) if match else None


def _table_rows(section: str, *, min_cols: int) -> tuple[bool, list[list[str]]]:
    has_header = False
    has_sep = False
    rows: list[list[str]] = []
    for raw in section.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        if _SEP_RE.match(line) and "-" in line:
            has_sep = True
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if not has_header:
            has_header = len(cols) >= min_cols
            continue
        if has_sep:
            rows.append(cols)
    return (has_header and has_sep), rows


def _check_frontmatter(path: str, text: str, expected_kind: str, errors: list[str]) -> str | None:
    fm = _parse_frontmatter(text)
    if fm is None:
        errors.append(f"::error file={path}::missing YAML frontmatter")
        return None
    if fm.get("kind", "").lower() != expected_kind:
        errors.append(f"::error file={path}::frontmatter kind must be {expected_kind!r}")
    status = fm.get("status", "").lower()
    if status not in _VALID_STATUS:
        errors.append(f"::error file={path}::frontmatter status must be 'draft' or 'active'")
        return None
    reviewed = fm.get("last_reviewed", "")
    if not _valid_iso_date(reviewed):
        errors.append(f"::error file={path}::frontmatter last_reviewed must be YYYY-MM-DD")
    return status


def _check_prose_section(path: str, body: str | None, name: str, errors: list[str]) -> None:
    if body is None:
        return
    lines = [
        ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith(">")
    ]
    if not lines or all(
        _is_placeholder(re.sub(r"^[-*]\s*\*\*[^*]+:\*\*\s*", "", ln)) for ln in lines
    ):
        errors.append(f"::error file={path}::section '{name}' has no real non-placeholder content")


def _check_bullet_value(path: str, body: str | None, label: str, errors: list[str]) -> None:
    if body is None:
        return
    pat = re.compile(rf"^[ \t]*[-*][ \t]+\*\*{re.escape(label)}[^*]*:\*\*[ \t]*(.*)$", re.M | re.I)
    match = pat.search(body)
    if not match or _is_placeholder(match.group(1)):
        errors.append(f"::error file={path}::bullet '{label}' must have a non-placeholder value")


def _check_evidence_rows(
    path: str,
    rows: list[list[str]],
    col_idx: int,
    *,
    active: bool,
    table_name: str,
    errors: list[str],
) -> None:
    for row in rows:
        if len(row) <= col_idx:
            if active:
                errors.append(f"::error file={path}::{table_name} row has too few columns")
            continue
        cell = row[col_idx].strip()
        if not active and "<!--" in cell:
            continue
        tag = cell.strip("`").lower()
        if tag not in _VALID_EVIDENCE:
            errors.append(
                f"::error file={path}::invalid evidence tag '{tag}' in {table_name} "
                f"(expected one of {sorted(_VALID_EVIDENCE)})"
            )


def _check_active_rows(
    path: str,
    rows: list[list[str]],
    *,
    min_cols: int,
    table_name: str,
    allow_unknown_col: int | None,
    errors: list[str],
) -> None:
    if not rows:
        errors.append(f"::error file={path}::{table_name} must contain at least 1 data row")
        return
    for row in rows:
        if len(row) < min_cols:
            errors.append(
                f"::error file={path}::{table_name} row has {len(row)} cols (need {min_cols})"
            )
            continue
        for idx, cell in enumerate(row[:min_cols]):
            if (
                allow_unknown_col is not None
                and idx == allow_unknown_col
                and cell.strip().strip("`").lower() == "unknown"
            ):
                continue
            if _is_placeholder(cell):
                errors.append(
                    f"::error file={path}::{table_name} contains placeholder/empty cell {cell!r}"
                )


def _check_persona_refs(
    path: str,
    rows: list[list[str]],
    col_idx: int,
    defined: set[str],
    table_name: str,
    errors: list[str],
) -> None:
    if not defined:
        return
    for row in rows:
        if len(row) <= col_idx:
            continue
        for part in row[col_idx].split(","):
            norm = _norm_label(part)
            if not norm or norm not in defined:
                errors.append(
                    f"::error file={path}::{table_name} references undefined Persona "
                    f"{part.strip()!r} (must match docs/explanation/customers.md ## Personas)"
                )


def _extract_customers_personas(ctext: str) -> tuple[bool, list[list[str]], set[str]]:
    sec = _section_body(ctext, "Personas")
    if sec is None:
        return False, [], set()
    ok, rows = _table_rows(sec, min_cols=5)
    defined = {_norm_label(r[0]) for r in rows if r and not _is_placeholder(r[0])}
    return ok, rows, defined


def _extract_metrics(otext: str) -> set[str]:
    metrics: set[str] = set()
    for heading, min_cols in (("KPIs", 7), ("Guardrail counter-metrics", 4)):
        sec = _section_body(otext, heading)
        if sec is None:
            continue
        _, rows = _table_rows(sec, min_cols=min_cols)
        for row in rows:
            if row and not _is_placeholder(row[0]):
                metrics.add(_norm_label(row[0]))
                title = _metric_title(row[0])
                if title:
                    metrics.add(title)
    return metrics


def _validate_structure(
    o_text: str, c_text: str, errors: list[str]
) -> tuple[str | None, str | None]:
    o_status = _check_frontmatter("OUTCOMES.md", o_text, "outcomes-contract", errors)
    c_status = _check_frontmatter("docs/explanation/customers.md", c_text, "explanation", errors)
    for h in _OUTCOMES_SECTIONS:
        if _section_body(o_text, h) is None:
            errors.append(f"::error file=OUTCOMES.md::missing section '## {h}'")
    if "docs/explanation/customers.md" not in o_text:
        errors.append("::error file=OUTCOMES.md::must link to docs/explanation/customers.md")
    for h in _CUSTOMERS_SECTIONS:
        if _section_body(c_text, h) is None:
            errors.append(f"::error file=docs/explanation/customers.md::missing section '## {h}'")
    if o_status and c_status and o_status != c_status:
        errors.append(f"::error file=OUTCOMES.md::status mismatch ({o_status} vs {c_status})")
    return o_status, c_status


def _parse_all_tables(
    o_text: str, c_text: str, errors: list[str]
) -> tuple[dict[str, list[list[str]]], set[str]]:
    specs = (
        ("o_icp", "OUTCOMES.md", o_text, "ICP & personas", 4),
        ("o_kpi", "OUTCOMES.md", o_text, "KPIs", 7),
        ("o_gr", "OUTCOMES.md", o_text, "Guardrail counter-metrics", 4),
        ("o_disc", "OUTCOMES.md", o_text, "Discovery & assumption log", 5),
        ("c_per", "docs/explanation/customers.md", c_text, "Personas", 5),
        ("c_disc", "docs/explanation/customers.md", c_text, "Discovery & Assumption Log", 6),
        ("c_evo", "docs/explanation/customers.md", c_text, "Evolution Log", 3),
    )
    tables: dict[str, list[list[str]]] = {}
    for key, label, text, heading, mcols in specs:
        ok, rows = _table_rows(_section_body(text, heading) or "", min_cols=mcols)
        if not ok:
            errors.append(f"::error file={label}::missing required table under '## {heading}'")
        tables[key] = rows
    defined = {_norm_label(r[0]) for r in tables["c_per"] if r and not _is_placeholder(r[0])}
    return tables, defined


def _validate_active_contracts(
    o_text: str,
    c_text: str,
    tables: dict[str, list[list[str]]],
    defined_personas: set[str],
    errors: list[str],
) -> None:
    o_doc, c_doc = "OUTCOMES.md", "docs/explanation/customers.md"
    for label, txt in ((o_doc, o_text), (c_doc, c_text)):
        if "<!--" in txt or "-->" in txt:
            errors.append(f"::error file={label}::active file still has HTML comment placeholders")
    o_icp_body = _section_body(o_text, "ICP & personas")
    c_icp_body = _section_body(c_text, "Ideal Customer Profile (ICP)")
    for sec in ("Working backwards", "Sunset and prune triggers"):
        _check_prose_section(o_doc, _section_body(o_text, sec), sec, errors)
    for label, body, bullet in (
        (o_doc, o_icp_body, "Target ICP"),
        (o_doc, o_icp_body, "Non-ICP"),
        (o_doc, _section_body(o_text, "North Star"), "North Star"),
        (c_doc, c_icp_body, "Primary segment"),
        (c_doc, c_icp_body, "Non-ICP"),
    ):
        _check_bullet_value(label, body, bullet, errors)
    for label, key, mcols, tname, ucol in (
        (o_doc, "o_icp", 4, "ICP & personas", None),
        (o_doc, "o_kpi", 7, "KPIs", 4),
        (o_doc, "o_gr", 4, "Guardrail counter-metrics", None),
        (o_doc, "o_disc", 5, "Discovery & assumption log", None),
        (c_doc, "c_per", 5, "Personas", None),
        (c_doc, "c_disc", 6, "Discovery & Assumption Log", None),
        (c_doc, "c_evo", 3, "Evolution Log", None),
    ):
        _check_active_rows(
            label,
            tables[key],
            min_cols=mcols,
            table_name=tname,
            allow_unknown_col=ucol,
            errors=errors,
        )
    for row in tables["c_evo"]:
        if row and not _valid_iso_date(row[0]):
            errors.append(f"::error file={c_doc}::Evolution Log date {row[0]!r} invalid")
    for label, key, col, tname in (
        (o_doc, "o_icp", 0, "ICP & personas"),
        (o_doc, "o_kpi", 1, "KPIs"),
        (o_doc, "o_disc", 1, "Discovery & assumption log"),
        (c_doc, "c_disc", 2, "Discovery & Assumption Log"),
    ):
        _check_persona_refs(label, tables[key], col, defined_personas, tname, errors)


def validate_contracts(root: pathlib.Path) -> tuple[str, list[str]]:
    """Validate OUTCOMES.md and docs/explanation/customers.md; return (status, errors)."""
    o_path, c_path = root / "OUTCOMES.md", root / "docs/explanation/customers.md"
    errors: list[str] = []
    for rel, fp in (("OUTCOMES.md", o_path), ("docs/explanation/customers.md", c_path)):
        if not fp.is_file():
            errors.append(f"::error file={rel}::{rel} is missing")
    if errors:
        return "missing", errors
    o_text = o_path.read_text(encoding="utf-8", errors="replace")
    c_text = c_path.read_text(encoding="utf-8", errors="replace")
    o_status, c_status = _validate_structure(o_text, c_text, errors)
    if o_status is None or c_status is None or o_status != c_status:
        return o_status or "invalid", errors
    active = o_status == "active"
    tables, defined_personas = _parse_all_tables(o_text, c_text, errors)
    for label, key, col, tname in (
        ("OUTCOMES.md", "o_icp", 3, "ICP & personas"),
        ("OUTCOMES.md", "o_disc", 2, "Discovery & assumption log"),
        ("docs/explanation/customers.md", "c_disc", 3, "Discovery & Assumption Log"),
    ):
        _check_evidence_rows(
            label, tables[key], col, active=active, table_name=tname, errors=errors
        )
    if not active:
        return "draft", errors
    _validate_active_contracts(o_text, c_text, tables, defined_personas, errors)
    return "active", errors


def _matches_any_ref(value: str, candidates: set[str]) -> bool:
    norm = _norm_label(value)
    if not norm:
        return False
    return any(cand and (cand in norm or norm in cand) for cand in candidates)


def _check_pr_refs(root: pathlib.Path, persona_raw: str, kpi_raw: str) -> list[str]:
    errs: list[str] = []
    c_text = (root / "docs/explanation/customers.md").read_text(encoding="utf-8", errors="replace")
    o_text = (root / "OUTCOMES.md").read_text(encoding="utf-8", errors="replace")
    _, _, defined_personas = _extract_customers_personas(c_text)
    defined_metrics = _extract_metrics(o_text)
    if not any(_matches_any_ref(p, defined_personas) for p in persona_raw.split(",")):
        errs.append(
            f"::error::Target Persona {persona_raw.strip()!r} does not match any Persona "
            "in docs/explanation/customers.md ## Personas."
        )
    if not any(_matches_any_ref(k, defined_metrics) for k in kpi_raw.split(",")):
        errs.append(
            f"::error::OUTCOMES.md KPI / Guardrail {kpi_raw.strip()!r} does not match any "
            "KPI or Guardrail in OUTCOMES.md."
        )
    return errs


_FEAT_TITLE_RE = re.compile(r"^feat(?:\([^)]+\))?!?:\s*\S", re.IGNORECASE)


def _check_required_section(body: str, heading: str, errors: list[str]) -> None:
    sec = _section_body(body, heading)
    if sec is None:
        errors.append(f"::error::PR body must include a non-empty '## {heading}' section.")
        return
    cleaned = _HTML_COMMENT_RE.sub("", sec)
    lines = [re.sub(r"^[-*]\s*(?:\[[ xX]\]\s*)?", "", ln).strip() for ln in cleaned.splitlines()]
    if not any(ln and not _is_placeholder(ln) for ln in lines):
        errors.append(f"::error::'## {heading}' section has no real non-placeholder content.")


def validate_pr_gate(
    root: pathlib.Path, title: str, body: str, *, author: str = "", is_draft: bool = False
) -> list[str]:
    if author.strip().lower() in _BOT_AUTHORS or is_draft:
        reason = "draft PR" if is_draft else f"bot author {author!r}"
        print(f"Product gate: skipping {reason}.")
        return []
    errors: list[str] = []
    _check_required_section(body, "Summary", errors)
    _check_required_section(body, "Verification & Safety", errors)
    if not _FEAT_TITLE_RE.match(title.strip()):
        return errors
    status, contract_errs = validate_contracts(root)
    errors.extend(contract_errs)
    if status != "active":
        errors.append(
            f"::error::feat: PRs require active OUTCOMES.md & customers.md (found status={status})."
        )
    if contract_errs or status != "active":
        return errors
    sec = _section_body(body, "Customer & Outcome")
    if sec is None:
        errors.append("::error::feat: PR body must include '## Customer & Outcome'.")
        return errors
    if "<!--" in sec or "-->" in sec:
        errors.append("::error::Customer & Outcome section contains HTML comment placeholders.")
        return errors
    persona_m, kpi_m = _PERSONA_PAT.search(sec), _KPI_PAT.search(sec)
    persona_val = persona_m.group(1) if persona_m else ""
    kpi_val = kpi_m.group(1) if kpi_m else ""
    if _is_placeholder(persona_val):
        errors.append("::error::feat: PR requires a real Target Persona (N/A forbidden).")
    if _is_placeholder(kpi_val):
        errors.append("::error::feat: PR requires a real KPI/Guardrail (N/A forbidden).")
    return errors if errors else _check_pr_refs(root, persona_val, kpi_val)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    ap.add_argument("--pr-gate", action="store_true")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    if args.pr_gate:
        title, body = os.environ.get("PR_TITLE", ""), os.environ.get("PR_BODY", "")
        author = os.environ.get("PR_AUTHOR", "")
        is_draft = os.environ.get("PR_DRAFT", "").strip().lower() == "true"
        errors = validate_pr_gate(root, title, body, author=author, is_draft=is_draft)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print("Customer & Outcome PR gate passed.")
        return 0
    status, errors = validate_contracts(root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    msg = "active contracts verified." if status == "active" else "status=draft (Day-0 valid)."
    print(f"OUTCOMES.md & docs/explanation/customers.md: {msg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
