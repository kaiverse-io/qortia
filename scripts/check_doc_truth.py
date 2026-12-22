#!/usr/bin/env python3
"""Deterministic doc-to-code truthfulness gate for chassis and stamped repositories."""

from __future__ import annotations

import argparse
import pathlib
import re
import sys
import time
from typing import NamedTuple

_P1 = (".agents/", ".claude/", ".codex/", ".devcontainer/", ".github/", ".opengrep/", "docs/")
_P2 = ("evals/", "infra/", "prompts/", "schemas/", "scripts/", "src/", "template/", "tests/")
REPO_PATH_PREFIXES = _P1 + _P2
SLOT_DIRS = frozenset(["specs", "docs/models", "infra", "prompts", "schemas/cli"])
GENERATED_CLI_PATHS = frozenset(["docs/reference/cli-commands.md", "llms.txt"])
_S1 = frozenset(["app", "bin", "dev", "etc", "github-trigger", "healthz", "home", "opt", "orgs"])
_S2 = frozenset(["private", "proc", "projects", "registry", "repos", "skill", "tmp", "usr"])
PATH_SLASH_IGNORE = _S1 | _S2 | frozenset(["var", "workspaces", "compact", "context", "usage"])
CHASSIS_META_DOCS = frozenset(["AGENTS.md", "CLAUDE.md", "README.md", "SECURITY.md"])
_LOC_SECS = ("hard rules", "hard rules & workflow", "workflow & memory")
_CL = [("AGENTS.md", s) for s in _LOC_SECS] + [("CLAUDE.md", s) for s in _LOC_SECS]
CHASSIS_LOCAL_SECTIONS = frozenset([*_CL, ("CONTRIBUTING.md", "working locally")])


def _load_leak_re(root: pathlib.Path) -> re.Pattern[str]:
    terms = ["employ" + "ees/"]
    deny_file = root / ".oss-hygiene-deny.txt"
    if deny_file.is_file():
        lines = [ln.strip() for ln in _read(deny_file).splitlines()]
        terms.extend(ln for ln in lines if ln and not ln.startswith("#"))
    return re.compile(r"(?i)(?:" + "|".join(re.escape(t) for t in terms) + r")")


_RECIPE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)(?:\s[^:]*)?:(?!=)")
_JINJA_IF_RE = re.compile(r"\{[%]-?\s*if\s+[^%]+[%]\}([^{}%]+)\{[%]-?\s*endif\s*-?[%]\}")
_SEE_SECT_RE = re.compile(r'(?:[Ss]ee\s+)`?([A-Za-z0-9_./-]+\.md)`?(?:\'s)?\s+"([^"]+)"')
_BOLD_SECT_RE = re.compile(
    r"\*\*([^*]+)\*\*\s+(?:and\s+\*\*([^*]+)\*\*\s+)?sections?\s+of\s+`([^`]+)`"
)
_STEP_RE = re.compile(
    r"(?:/dev-coach[^.\n]{0,40}?\bsteps?\s+|shape of step\s+|\bstep\s+)(\d+[a-z])\b"
)


class RepoContext(NamedTuple):
    root: pathlib.Path
    is_chassis: bool
    has_cli: bool
    recipes: frozenset[str]
    gate_scripts: frozenset[str]
    tmpl_recipes: frozenset[str]
    copier_defs: dict[str, str]
    gitignored: frozenset[str]
    tmpl_idx: frozenset[str]
    repo_jsonls: frozenset[str]
    skills: frozenset[str]
    coach_steps: frozenset[str]


class ProseLine(NamedTuple):
    lineno: int
    text: str
    heading: str
    in_cockpit: bool


def _read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def slugify_heading(title: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", title)
    text = text.replace("`", "").replace("*", "").replace("_", "").strip().lower()
    return re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", text))


def extract_headings(md_text: str) -> tuple[set[str], set[str]]:
    titles, slugs, in_fence = set(), set(), False
    for line in md_text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and (m := re.match(r"^#{1,6}\s+(.+?)\s*$", line)):
            raw = m.group(1).strip()
            clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw).replace("`", "").replace("*", "")
            titles.add(clean.strip().lower())
            slugs.add(slugify_heading(raw))
    return titles, slugs


def parse_justfile(just_text: str) -> tuple[frozenset[str], frozenset[str]]:
    recipes, gate_scripts, in_gate = set(), set(), False
    for line in just_text.splitlines():
        is_hdr = not line.startswith((" ", "\t", "#", "[")) and ":=" not in line
        if is_hdr and (m := _RECIPE_RE.match(line)):
            rec = m.group(1)
            recipes.add(rec)
            in_gate = rec in {"ci", "preflight"} or rec.startswith(("ci-", "_ci-"))
        elif in_gate and line.startswith((" ", "\t")):
            gate_scripts.update(re.findall(r"\b(scripts/[A-Za-z0-9_.-]+)", line))
    return frozenset(recipes), frozenset(gate_scripts)


def parse_copier_options(copier_file: pathlib.Path) -> dict[str, str]:
    if not copier_file.is_file():
        return {}
    defaults, cur = {}, None
    for line in _read(copier_file).splitlines():
        if m_top := re.match(r"^([a-z][a-z0-9_]*):\s*$", line):
            cur = m_top.group(1)
            defaults[cur] = ""
        elif line and not line.startswith((" ", "#")):
            cur = None
        elif cur and (m_def := re.match(r"^\s{2}default:\s*(.+?)\s*$", line)):
            defaults[cur] = m_def.group(1).strip("\"'")
    return defaults


def parse_gitignore(gi_file: pathlib.Path) -> frozenset[str]:
    lines = _read(gi_file).splitlines() if gi_file.is_file() else ()
    return frozenset(s.rstrip("/") for ln in lines if (s := ln.strip()) and s[0] not in "#!{")


def build_template_index(tdir: pathlib.Path) -> frozenset[str]:
    indexed: set[str] = set()
    for p in tdir.rglob("*") if tdir.is_dir() else ():
        norm = _JINJA_IF_RE.sub(r"\1", p.relative_to(tdir).as_posix()).removesuffix(".jinja")
        parts = norm.split("/")
        indexed.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    return frozenset(indexed)


def discover_repo_jsonl_refs(root: pathlib.Path) -> frozenset[str]:
    found: set[str] = set()
    bases = [root / "scripts", root / ".claude/hooks", root / ".agents/skills"]
    if (root / "template").is_dir():
        bases += [root / "template" / b.relative_to(root) for b in bases]
    for sroot in bases:
        for f in sroot.rglob("*") if sroot.is_dir() else ():
            if f.is_file() and f.suffix in {".py", ".sh"}:
                found.update(re.findall(r"(\.agents/[A-Za-z0-9_./-]+\.jsonl)", _read(f)))
    return frozenset(found)


def discover_skills(root: pathlib.Path) -> frozenset[str]:
    skills: set[str] = set()
    for base in (root / ".agents/skills", root / "template/.agents/skills"):
        for entry in base.iterdir() if base.is_dir() else ():
            name = _JINJA_IF_RE.sub(r"\1", entry.name)
            has_md = (entry / "SKILL.md").is_file() or (entry / "SKILL.md.jinja").is_file()
            if ("{" * 2) not in name and has_md:
                skills.add(name)
    hook = root / ".claude/hooks/session-start-cockpit.sh"
    if hook.is_file() and "graphify" in _read(hook):
        skills.add("graphify")
    return frozenset(skills)


def discover_coach_steps(root: pathlib.Path) -> frozenset[str]:
    for rel in (".agents/skills/dev-coach/SKILL.md", "template/.agents/skills/dev-coach/SKILL.md"):
        if (cand := root / rel).is_file():
            hits = re.findall(r"^\s*(\d+[a-z]?)\.\s+\*\*", _read(cand), re.M)
            return frozenset(h.lower() for h in hits)
    return frozenset()


def _strip_html_comments(raw: str, in_comment: bool) -> tuple[str, bool]:
    work = raw
    if in_comment:
        return ("", True) if "-->" not in work else (work.split("-->", 1)[1], False)
    while "<!--" in work:
        if "-->" in work:
            b, r = work.split("<!--", 1)
            work = b + " " + r.split("-->", 1)[1]
        else:
            return work.split("<!--", 1)[0], True
    return work, False


def iter_prose_lines(text: str) -> list[ProseLine]:
    out, in_fence, in_comment, in_cockpit, cur_h2 = [], False, False, False, ""
    for idx, raw in enumerate(text.splitlines(), 1):
        in_cockpit = (
            in_cockpit or "cockpit-section:start" in raw
        ) and "cockpit-section:end" not in raw
        if raw.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence:
            if m_h := re.match(r"^#{1,2}\s+(.+?)\s*$", raw):
                cur_h2 = m_h.group(1).strip().lower()
            work, in_comment = _strip_html_comments(raw, in_comment)
            if work.strip():
                out.append(ProseLine(idx, work, cur_h2, in_cockpit))
    return out


def check_codeowners_and_gitignore(ctx: RepoContext) -> list[str]:
    errors: list[str] = []
    co = ctx.root / "CODEOWNERS"
    if co.is_file():
        pats: list[str] = []
        for ln, raw in enumerate(_read(co).splitlines(), 1):
            if not (s := raw.strip()) or s.startswith("#"):
                continue
            pat, clean = s.split()[0], s.split()[0].strip("/")
            pats.append(pat)
            if "*" not in pat and clean not in SLOT_DIRS and not (ctx.root / clean).exists():
                errors.append(f"DOC-CODEOWNERS-001 CODEOWNERS:{ln}: pattern `{pat}` does not exist")
        if not any(p.strip("/") in {"scripts", "scripts/*", "scripts/**"} for p in pats):
            listed = {p.lstrip("/") for p in pats}
            errors.extend(
                f"DOC-CODEOWNERS-002 CODEOWNERS: gate script `{gs}` omitted from CODEOWNERS"
                for gs in sorted(ctx.gate_scripts)
                if (ctx.root / gs).is_file() and gs not in listed
            )
    if ctx.is_chassis:
        r_gi = parse_gitignore(ctx.root / ".gitignore")
        t_gi = parse_gitignore(ctx.root / "template/.gitignore.jinja")
        errors.extend(
            f"DOC-TRACK-002 .gitignore: missing `{e}` (present in template/.gitignore.jinja)"
            for e in sorted(t_gi)
            if e.startswith(".agents/memory/") and e not in r_gi
        )
    return errors


def _check_single_adr(ctx: RepoContext, adr: pathlib.Path) -> list[str]:
    rel, txt = adr.relative_to(ctx.root).as_posix(), _read(adr)
    fm = re.match(r"^---\n(.*?)\n---\n", txt, re.DOTALL)
    fm_m = re.search(r"^status:\s*(\S+)", fm.group(1), re.M) if fm else None
    fm_s = fm_m.group(1).strip("\"'").lower() if fm_m else ""
    bd_m = re.search(r"^-\s+\*\*Status:\*\*\s*([A-Za-z]+)", txt, re.M)
    bd_s = bd_m.group(1).lower() if bd_m else ""
    errors: list[str] = []
    if fm_s and bd_s and fm_s != bd_s and bd_m:
        errors.append(f"DOC-ADR-001 {rel}:3: frontmatter `{fm_s}` != body `{bd_m.group(1)}`")
    has_amend = bool(re.search(r"^>\s*\*\*(?:AMENDED|SUPERSEDED)\b", txt, re.M))
    dec = re.search(r"^## Decision\n(.*?)(?=^## |\Z)", txt, re.M | re.DOTALL)
    if (fm_s or bd_s) != "accepted" or has_amend or not dec:
        return errors
    base_ln = txt[: dec.start(1)].count("\n") + 1
    for off, line in enumerate(dec.group(1).splitlines()):
        for m_bt in re.finditer(r"`([^`\n]+)`", line):
            tok = m_bt.group(1).strip().rstrip("/.,:")
            if tok.startswith(("template/.agents/skills/", ".agents/skills/", "tests/checks/")):
                if not ((ctx.root / tok).exists() or tok.removeprefix("template/") in ctx.tmpl_idx):
                    errors.append(f"DOC-ADR-002 {rel}:{base_ln + off}: retired artifact `{tok}`")
            elif re.fullmatch(r"/[a-z][a-z0-9-]{2,}", tok) and tok[1:] not in ctx.skills:
                errors.append(f"DOC-ADR-002 {rel}:{base_ln + off}: retired skill `{tok}`")
    return errors


def check_adrs(ctx: RepoContext) -> list[str]:
    adr_dir = ctx.root / "docs/decisions/adrs"
    files = sorted(adr_dir.glob("adr-*.md")) if adr_dir.is_dir() else []
    return [e for a in files if "adr-000-" not in a.name for e in _check_single_adr(ctx, a)]


def _check_config_comment_file(ctx: RepoContext, rel: str) -> list[str]:
    lines, errors = _read(ctx.root / rel).splitlines(), []
    for idx, line in enumerate(lines, 1):
        for opt, actual in ctx.copier_defs.items():
            if actual and ("{" * 2) not in actual:
                m = re.search(rf"\b{re.escape(opt)}\s*\(default:\s*(\w+)\)", line, re.I)
                if m and m.group(1).lower() != actual.lower():
                    errors.append(f"DOC-COPIER-001 {rel}:{idx}: `{opt}` `{m.group(1)}` != {actual}")
        prev = re.sub(r"^\s*(?://|#)\s*", "", lines[idx - 2]) if idx > 1 else ""
        cur = re.sub(r"^\s*(?://|#)\s*", "", line)
        joined = f"{prev} {cur}" if prev.rstrip().endswith("see") else cur
        for m_s in _SEE_SECT_RE.finditer(joined):
            tf, th = m_s.group(1), m_s.group(2)
            tp = (ctx.root / "template" / tf) if "template/" in rel else (ctx.root / tf)
            if tp.is_file() and th.lower() not in extract_headings(_read(tp))[0]:
                errors.append(f'DOC-SECT-001 {rel}:{idx}: missing section "{th}" in `{tf}`')
    return errors


def check_comments_and_leaks(ctx: RepoContext) -> list[str]:
    errors, seen = [], set()
    c1 = (".agents/memory/MEMORY.md", ".devcontainer/post-create.sh")
    c2 = (".devcontainer/devcontainer.json", "template/.devcontainer/devcontainer.json.jinja")
    for rel in (*c1, *c2):
        p = ctx.root / rel
        if p.is_file() and p.resolve() not in seen:
            seen.add(p.resolve())
            errors.extend(_check_config_comment_file(ctx, rel))
    if ctx.is_chassis and (ctx.root / "template").is_dir():
        leak_re = _load_leak_re(ctx.root)
        self_real = pathlib.Path(__file__).resolve()
        for f in sorted((ctx.root / "template").rglob("*")):
            if not f.is_file() or f.resolve() == self_real or "__pycache__" in f.as_posix():
                continue
            frel = f.relative_to(ctx.root).as_posix()
            for ln, line in enumerate(_read(f).splitlines(), 1):
                if hit := leak_re.search(line):
                    errors.append(f"DOC-GENERIC-001 {frel}:{ln}: forbidden token `{hit.group(0)}`")
                    break
    return errors


def check_plugin_targets(ctx: RepoContext) -> list[str]:
    pfiles = list((ctx.root / "src").glob("*/agent_cli/plugin.py"))
    m = re.search(r"HARNESSES[^=]*=\s*\(([^)]+)\)", _read(pfiles[0])) if pfiles else None
    if not m:
        return []
    allowed = {s.strip().strip("\"'") for s in m.group(1).split(",") if s.strip()}
    errors: list[str] = []
    for tut in sorted((ctx.root / "docs/tutorials").glob("give-your-agent-*.md")):
        rel = tut.relative_to(ctx.root).as_posix()
        for ln, line in enumerate(_read(tut).splitlines(), 1):
            if "target directory" in line.lower():
                cited = set(re.findall(r"`([a-z0-9_-]+)`", line)) - {"MANIFEST.json", "doctor"}
                if extra := sorted(cited - allowed):
                    msg = f"DOC-CLI-001 {rel}:{ln}: target(s) {extra} not in {sorted(allowed)}"
                    errors.append(msg)
    return errors


def _check_links_and_wikilinks(md: pathlib.Path, rel: str, pl: ProseLine) -> list[str]:
    errors: list[str] = []
    for m_lk in re.finditer(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)", pl.text):
        tgt = m_lk.group(2).strip()
        if tgt.startswith(("http://", "https://", "mailto:", "<")):
            continue
        pp, _, anc = tgt.partition("#")
        tp = md if not pp else (md.parent / pp).resolve()
        is_md = bool(anc) and tp.suffix == ".md" and tp.is_file()
        if not tp.exists():
            errors.append(f"DOC-PATH-002 {rel}:{pl.lineno}: broken relative link `{tgt}`")
        elif is_md and anc.lower() not in extract_headings(_read(tp))[1]:
            errors.append(f"DOC-SECT-002 {rel}:{pl.lineno}: broken anchor `#{anc}` in `{tgt}`")
    for m_wk in re.finditer(r"\[\[([A-Za-z0-9_-]+)\]\]", pl.text):
        if not (md.parent / f"{m_wk.group(1)}.md").is_file():
            errors.append(f"DOC-PATH-003 {rel}:{pl.lineno}: broken wikilink `[[{m_wk.group(1)}]]`")
    return errors


def _check_headings(ctx: RepoContext, md: pathlib.Path, rel: str, pl: ProseLine) -> list[str]:
    errors: list[str] = []
    for m_sec in _SEE_SECT_RE.finditer(pl.text):
        tf, th = m_sec.group(1), m_sec.group(2)
        cand = ctx.root / tf if (ctx.root / tf).is_file() else (md.parent / tf).resolve()
        if cand.is_file() and th.lower() not in extract_headings(_read(cand))[0]:
            errors.append(f'DOC-SECT-001 {rel}:{pl.lineno}: missing section "{th}" in `{tf}`')
    for m_bs in _BOLD_SECT_RE.finditer(pl.text):
        cand = ctx.root / m_bs.group(3)
        if cand.is_file():
            titles = extract_headings(_read(cand))[0]
            errors.extend(
                f'DOC-SECT-001 {rel}:{pl.lineno}: missing section "{h}" in `{m_bs.group(3)}`'
                for h in (m_bs.group(1), m_bs.group(2))
                if h and h.lower() not in titles
            )
    for m_st in _STEP_RE.finditer(pl.text.lower()):
        if ctx.coach_steps and m_st.group(1) not in ctx.coach_steps:
            msg = f"DOC-SECT-003 {rel}:{pl.lineno}: `/dev-coach` has no step `{m_st.group(1)}`"
            errors.append(msg)
    return errors


def _check_recipes_and_skills(ctx: RepoContext, rel: str, pl: ProseLine) -> list[str]:
    errors, low = [], pl.text.lower()
    is_loc_sec = not pl.in_cockpit and (rel, pl.heading) in CHASSIS_LOCAL_SECTIONS
    pool = ctx.recipes if (not ctx.is_chassis or is_loc_sec) else (ctx.recipes | ctx.tmpl_recipes)
    for m_j in re.finditer(r"`just(?:\s+|:)([A-Za-z_][A-Za-z0-9_-]*)", pl.text):
        if m_j.group(1) not in pool:
            msg = f"DOC-JUST-001 {rel}:{pl.lineno}: `just {m_j.group(1)}` missing in justfile"
            errors.append(msg)
    for m_sk in re.finditer(r"(?:`|^|\s|\()/([a-z][a-z0-9-]{2,})\b", pl.text):
        sk, p0, p1 = m_sk.group(1), m_sk.start(1) - 1, m_sk.end(1)
        pre_ok = p0 <= 0 or pl.text[p0 - 1] not in "A-Za-z0-9_.:~-"
        ok_b = pre_ok and (p1 >= len(pl.text) or pl.text[p1] != "/")
        is_ret = "retired" in low and sk in {"ub-mode", "security-audit", "arch-review"}
        if ok_b and sk not in PATH_SLASH_IGNORE and not is_ret and sk not in ctx.skills:
            errors.append(f"DOC-SKILL-001 {rel}:{pl.lineno}: unknown skill slash command `/{sk}`")
    return errors


def _check_backtick_paths(ctx: RepoContext, rel: str, pl: ProseLine, prev_text: str) -> list[str]:
    low = pl.text.lower()
    skips = ("not yet drafted", "quick answers & objection handling", "from a clean `chassis`")
    if any(h in low for h in skips) or "chassis's" in prev_text.lower():
        return []
    meta_pfx = ("docs/explanation/", ".agents/skills/")
    errors, is_meta = [], rel in CHASSIS_META_DOCS or rel.startswith(meta_pfx)
    allow_tmpl = ctx.is_chassis and is_meta
    for m_bt in re.finditer(r"`([^`\n]+)`", pl.text):
        tok = m_bt.group(1).strip()
        tail = pl.text[m_bt.end() : m_bt.end() + 20].lower()
        if "_example" in tok or "(if present)" in tail:
            continue
        bad_ch = " " in tok or any(c in tok for c in "*<>{}$|=();")
        if bad_ch or not tok.startswith(REPO_PATH_PREFIXES):
            continue
        clean = tok.rstrip("/.,:")
        if clean == "evals/runtime" and "has_runtime_agent" in f"{prev_text} {pl.text}":
            continue
        if clean.endswith(".jsonl") and clean.startswith(".agents/"):
            if clean not in ctx.repo_jsonls:
                msg = f"DOC-TELEM-001 {rel}:{pl.lineno}: `{clean}` unreferenced in scripts/hooks"
                errors.append(msg)
            continue
        in_gi = clean in ctx.gitignored or any(
            clean.startswith(f"{g}/") for g in ctx.gitignored if "*" not in g and "?" not in g
        )
        in_root = (ctx.root / clean).exists() or clean in SLOT_DIRS or in_gi
        in_cli = ctx.has_cli and clean in GENERATED_CLI_PATHS
        if not (in_root or in_cli or (allow_tmpl and clean in ctx.tmpl_idx)):
            errors.append(f"DOC-PATH-001 {rel}:{pl.lineno}: `{tok}` does not exist")
    return errors


def _check_track_copier(
    ctx: RepoContext, rel: str, pl: ProseLine, prev_low: str, in_ct: bool = False
) -> list[str]:
    errors, win = [], f"{prev_low} {pl.text.lower()}"
    if "git-tracked" in win and not any(n in win for n in ("not git-tracked", "never", "ignored")):
        for gi in ctx.gitignored:
            gb = pathlib.PurePosixPath(gi).name
            if f"`{gi}`" in pl.text or (gb.endswith(".jsonl") and f"`{gb}`" in pl.text):
                msg = f"DOC-TRACK-001 {rel}:{pl.lineno}: gitignored `{gi}` called git-tracked"
                errors.append(msg)
    if in_ct and ctx.copier_defs and pl.text.lstrip().startswith("|"):
        cols = [c.strip() for c in pl.text.strip().strip("|").split("|")]
        if len(cols) >= 2 and re.fullmatch(r"`[a-z][a-z0-9_]*`", cols[0]):
            opt, dcell = cols[0].strip("`"), cols[1].strip("`")
            cval = ctx.copier_defs.get(opt, "")
            if opt not in ctx.copier_defs:
                errors.append(f"DOC-COPIER-002 {rel}:{pl.lineno}: unknown Copier option `{opt}`")
            elif cval and dcell not in {cval, cval.strip("{} ")}:
                errors.append(f"DOC-COPIER-001 {rel}:{pl.lineno}: `{opt}` default `{dcell}`")
    return errors


def check_markdown_docs(ctx: RepoContext) -> list[str]:
    errors, skip_segs = [], (".git/", "graphify-out/", ".venv/")
    for md in sorted(ctx.root.rglob("*.md")):
        rel = md.relative_to(ctx.root).as_posix()
        if any(s in md.as_posix() for s in skip_segs) or rel == "CHANGELOG.md":
            continue
        if rel.startswith("docs/decisions/adrs/") or (
            ctx.is_chassis and rel.startswith(("template/", "evals/"))
        ):
            continue
        prose, in_tbl, in_copier_tbl = iter_prose_lines(_read(md)), False, False
        for idx, pl in enumerate(prose):
            prev = prose[idx - 1].text if idx > 0 and prose[idx - 1].lineno == pl.lineno - 1 else ""
            s = pl.text.lstrip()
            if s.startswith("|"):
                if not in_tbl:
                    hdr_keys = ("option", "flag", "question", "copier")
                    in_tbl, in_copier_tbl = True, any(k in s.lower() for k in hdr_keys)
            else:
                in_tbl = in_copier_tbl = False
            errors.extend(_check_links_and_wikilinks(md, rel, pl))
            if not rel.startswith(".agents/memory/"):
                errors.extend(_check_headings(ctx, md, rel, pl))
                errors.extend(_check_recipes_and_skills(ctx, rel, pl))
                errors.extend(_check_backtick_paths(ctx, rel, pl, prev))
                errors.extend(_check_track_copier(ctx, rel, pl, prev.lower(), in_ct=in_copier_tbl))
    return errors


def build_context(root: pathlib.Path) -> RepoContext:
    ic = (root / "copier.yml").is_file() and (root / "template").is_dir()
    jf, tjf = root / "justfile", root / "template/justfile.jinja"
    rec, gs = parse_justfile(_read(jf)) if jf.is_file() else (frozenset(), frozenset())
    trec = parse_justfile(_read(tjf))[0] if tjf.is_file() else frozenset()
    gi = parse_gitignore(root / ".gitignore")
    gi |= parse_gitignore(root / "template/.gitignore.jinja") if ic else frozenset()
    hcli = ic or any((root / "src").glob("*/agent_cli/__init__.py"))
    tidx = build_template_index(root / "template") if ic else frozenset()
    cdefs = parse_copier_options(root / "copier.yml")
    refs = (discover_repo_jsonl_refs(root), discover_skills(root), discover_coach_steps(root))
    return RepoContext(root, ic, hcli, rec, gs, trec, cdefs, gi, tidx, *refs)


def audit_repository(root: pathlib.Path) -> list[str]:
    ctx = build_context(root)
    f1 = (*check_codeowners_and_gitignore(ctx), *check_adrs(ctx), *check_comments_and_leaks(ctx))
    return sorted(dict.fromkeys((*f1, *check_plugin_targets(ctx), *check_markdown_docs(ctx))))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    root, t0 = ap.parse_args(argv).root.resolve(), time.perf_counter()
    errors, ms = audit_repository(root), (time.perf_counter() - t0) * 1000.0
    for err in errors:
        sys.stderr.write(f"::error::{err}\n")
    if errors:
        sys.stderr.write(f"Doc-truthfulness gate FAILED: {len(errors)} defect(s) in {ms:.1f} ms\n")
        return 1
    sys.stdout.write(f"Doc-truthfulness gate PASSED: 0 defects in {ms:.1f} ms ({root})\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
