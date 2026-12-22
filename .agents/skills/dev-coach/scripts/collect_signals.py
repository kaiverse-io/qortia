#!/usr/bin/env python3
"""Collect deterministic coaching signals for /dev-coach (stdlib only)."""

from __future__ import annotations

import datetime
import io
import json
import os
import pathlib
import re
import shutil
import statistics
import subprocess
import sys
import tokenize

WINDOW_DAYS = 30
PR_LIMIT = 30
REWORK_DAYS = 14
BATCH_LIMIT = 400
NOISE_FILES = ("uv.lock", "package-lock.json", "CHANGELOG.md")
AGENT_PR_MARKER = re.compile(
    r"Generated with|Claude Code|Codex|Antigravity|Gemini|adlc|\U0001f916", re.IGNORECASE
)
MAX_DEV_SKILLS = 6
MAX_SKILL_BODY_LINES = 120
STALE_REVIEW_DAYS = 90
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _today_utc() -> datetime.date:
    return datetime.datetime.now(datetime.UTC).date()


def _parse_ts(value: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _run(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    exe = shutil.which(cmd[0])
    if not exe:
        return 1, ""
    try:
        res = subprocess.run(  # noqa: S603 -- exe resolved from hardcoded tool names via shutil.which
            [exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout, check=False
        )
        return res.returncode, res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def collect_codeburn() -> dict | str | None:
    if not shutil.which("codeburn"):
        return None
    since = (_today_utc() - datetime.timedelta(days=WINDOW_DAYS)).isoformat()
    rc, out = _run(["codeburn", "report", "--from", since, "--format", "json"], timeout=60)
    if rc != 0 or not out:
        rc, out = _run(["codeburn"])
    try:
        return json.loads(out)
    except ValueError:
        return out[:2000] if out else None


def collect_memory() -> dict:
    mem_dir = pathlib.Path(".agents/memory")
    if not mem_dir.is_dir():
        return {"files": [], "papercuts": []}
    files, papercuts = [], []
    for p in sorted(mem_dir.glob("*.md")):
        raw = _HTML_COMMENT_RE.sub("", p.read_text(errors="replace"))
        if p.name == "papercuts.md":
            papercuts.extend(
                s[:300] for ln in raw.splitlines() if (s := ln.strip()).startswith(("- ", "## "))
            )
        else:
            lns = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            files.append(dict(file=p.name, lines=len(lns), preview=" | ".join(lns[:5])[:300]))
    return {"files": files, "papercuts": papercuts[:50]}


def collect_ctx() -> dict[str, list[str]] | None:
    if not shutil.which("ctx"):
        return None
    hits: dict[str, list[str]] = {}
    for phrase in ("actually", "no, don't", "I already told you"):
        rc, out = _run(["ctx", "search", phrase])
        if rc == 0 and out:
            hits[phrase] = out.splitlines()[:10]
    return hits


def collect_git_rework() -> dict:
    rc, log_out = _run(["git", "log", "--oneline", "-30"])
    if rc != 0 or not log_out:
        return {"commits": [], "rework_commits": []}
    commits = log_out.splitlines()
    rework_re = re.compile(r"\b(fix|typo|revert|oops|wip)\b", re.IGNORECASE)
    rework = [c for c in commits if rework_re.search(c.split(" ", 1)[1] if " " in c else c)]
    return {"recent_count": len(commits), "rework_commits": rework[:15]}


def _read_run_counts() -> tuple[bool, dict[str, int]]:
    run_log = pathlib.Path(".agents/memory/skill-runs.jsonl")
    if not run_log.is_file():
        return False, {}
    counts: dict[str, int] = {}
    for line in run_log.read_text(errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(sk := entry.get("skill"), str):
            counts[sk] = counts.get(sk, 0) + 1
    return True, counts


def _parse_skill_meta(skill_md: pathlib.Path) -> tuple[int, dict[str, str]]:
    lines = skill_md.read_text(errors="replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return len(lines), {}
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return len(lines), {}
    meta: dict[str, str] = {}
    in_meta = False
    for ln in lines[1:end]:
        if ln.strip() == "metadata:":
            in_meta = True
        elif in_meta and ln.startswith("  "):
            if m := re.match(r"^\s+([A-Za-z0-9_-]+):\s*(.+)$", ln):
                val = m.group(2).strip().strip("\"'")
                meta[m.group(1)] = val
                if m.group(1) == "audience":
                    meta.setdefault("audience", val)
        else:
            in_meta = False
            if m := re.match(r"^(audience):\s*(.+)$", ln):
                meta[m.group(1)] = m.group(2).strip().strip("\"'")
    return len(lines) - end - 1, meta


def _is_stale_review(last_reviewed: str | None) -> bool:
    if not last_reviewed:
        return False
    try:
        dt = datetime.date.fromisoformat(last_reviewed.strip())
        return (_today_utc() - dt).days > STALE_REVIEW_DAYS
    except ValueError:
        return False


def collect_skills() -> dict:
    skills_dir = pathlib.Path(".agents/skills")
    if not skills_dir.is_dir():
        return dict(
            skills=[],
            run_log_present=False,
            dev_skill_count=0,
            max_dev_skills=MAX_DEV_SKILLS,
            over_budget=False,
        )
    run_log_present, run_counts = _read_run_counts()
    ablation = collect_ablation()
    skills, dev_count = [], 0
    for d in sorted(skills_dir.iterdir()):
        skill_md = d / "SKILL.md"
        if not (d.is_dir() or d.is_symlink()) or not skill_md.is_file():
            continue
        body_lines, meta = _parse_skill_meta(skill_md)
        dev_count += int(meta.get("audience") != "operator")
        ab = ablation.get(d.name)
        checks = (
            ("no_recorded_runs", run_log_present and not run_counts.get(d.name, 0)),
            ("lift_le_zero", ab is not None and ab["lift"] <= 0),
            ("zero_lift_token_tax", bool(ab and ab.get("zero_lift_token_tax"))),
            ("regressed_cases", bool(ab and ab.get("regressions")) and ab["k"] >= 3),
            ("bloated_skill", body_lines > MAX_SKILL_BODY_LINES),
            ("stale_review_90d", _is_stale_review(meta.get("last_reviewed"))),
        )
        runs = run_counts.get(d.name, 0) if run_log_present else None
        sigs = [s for s, hit in checks if hit]
        row = dict(name=d.name, body_lines=body_lines, metadata=meta, recorded_runs=runs)
        skills.append({**row, "ablation": ab, "prune_signals": sigs})
    return dict(
        skills=skills,
        run_log_present=run_log_present,
        dev_skill_count=dev_count,
        max_dev_skills=MAX_DEV_SKILLS,
        over_budget=dev_count > MAX_DEV_SKILLS,
    )


def _default_ref() -> str:
    rc, out = _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    return out if rc == 0 and out else "HEAD"


def _batch_stats(sizes: list[int]) -> dict:
    if not sizes:
        return {"count": 0}
    ordered = sorted(sizes)
    p90 = ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))]
    med, over = int(statistics.median(sizes)), sum(1 for s in sizes if s > BATCH_LIMIT)
    return dict(
        count=len(sizes), median_lines=med, p90_lines=p90, over_limit=over, limit_lines=BATCH_LIMIT
    )


def _rework_lines() -> tuple[int, int]:
    since_arg = f"--since={WINDOW_DAYS + REWORK_DAYS} days ago"
    flags = ["--numstat", "--no-merges", "--format=%x01%ct"]
    _rc, out = _run(["git", "log", _default_ref(), since_arg, *flags], timeout=30)
    window_start = datetime.datetime.now(datetime.UTC).timestamp() - WINDOW_DAYS * 86400
    touches: dict[str, list[tuple[int, int]]] = {}
    for block in out.split("\x01")[1:]:
        lines = block.strip().splitlines()
        if not lines or not lines[0].isdigit():
            continue
        ts = int(lines[0])
        for row in lines[1:]:
            p = row.split("\t")
            if len(p) == 3 and p[0].isdigit() and p[1].isdigit() and not p[2].endswith(NOISE_FILES):
                touches.setdefault(p[2], []).append((ts, int(p[0]) + int(p[1])))
    total = rework = 0
    for entries in touches.values():
        entries.sort()
        for i, (ts, n) in enumerate(entries):
            if ts >= window_start:
                total += n
                if i and ts - entries[i - 1][0] <= REWORK_DAYS * 86400:
                    rework += n
    return total, rework


def collect_git_delivery() -> dict:
    flags = ["--first-parent", f"--since={WINDOW_DAYS} days ago", "--shortstat", "--format=%x01%H"]
    rc, out = _run(["git", "log", _default_ref(), *flags], timeout=30)
    if rc != 0:
        return {"available": False, "reason": "not a git repository or no history"}
    ins_del_re = re.compile(r"(\d+) (?:insertion|deletion)")
    sizes = [
        sum(nums)
        for b in out.split("\x01")[1:]
        if (nums := [int(n) for n in ins_del_re.findall(b)])
    ]
    total, rework = _rework_lines()
    proxy = {
        "lines_changed": total,
        "lines_in_files_retouched_within_14d": rework,
        "ratio": round(rework / total, 3) if total else None,
        "definition": "file-level proxy, not line-level churn",
    }
    return dict(
        available=True,
        window_days=WINDOW_DAYS,
        merged_commits=len(sizes),
        batch_size=_batch_stats(sizes),
        rework_proxy=proxy,
    )


def collect_review_signals() -> dict:
    if not shutil.which("gh"):
        return {"available": False, "reason": "gh CLI not installed"}
    fields = "number,mergedAt,additions,deletions,reviews,commits,body"
    since = (_today_utc() - datetime.timedelta(days=WINDOW_DAYS)).isoformat()
    cmd = ["gh", "pr", "list", "--state", "merged", "--search", f"merged:>={since}"]
    rc, out = _run([*cmd, "--limit", str(PR_LIMIT), "--json", fields], timeout=60)
    if rc != 0 or not out:
        return {"available": False, "reason": "gh pr list failed (no remote, or not authenticated)"}
    try:
        prs = json.loads(out)
    except ValueError:
        return {"available": False, "reason": "gh returned non-JSON"}
    cutoff = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=WINDOW_DAYS)
    groups: dict[str, list[dict]] = {"agent": [], "human": []}
    for pr in prs:
        if not pr.get("mergedAt") or _parse_ts(pr["mergedAt"]) < cutoff:
            continue
        revs = [
            r
            for r in pr.get("reviews", [])
            if r.get("submittedAt")
            and not (r.get("author") or {}).get("login", "").endswith("[bot]")
        ]
        first = min((_parse_ts(r["submittedAt"]) for r in revs), default=None)
        after = sum(
            1 for c in pr.get("commits", []) if first and _parse_ts(c["committedDate"]) > first
        )
        rounds = sum(1 for r in revs if r.get("state") == "CHANGES_REQUESTED")
        sz = pr.get("additions", 0) + pr.get("deletions", 0)
        bucket = "agent" if AGENT_PR_MARKER.search(pr.get("body") or "") else "human"
        groups[bucket].append(dict(size=sz, rounds=rounds, edit_tax=after))

    def summary(rows: list[dict]) -> dict:
        if not rows:
            return {"count": 0}
        return dict(
            count=len(rows),
            batch_size=_batch_stats([r["size"] for r in rows]),
            changes_requested_rounds_mean=round(sum(r["rounds"] for r in rows) / len(rows), 2),
            commits_after_first_review_mean=round(sum(r["edit_tax"] for r in rows) / len(rows), 2),
        )

    note = "human reviews only (logins ending [bot] are excluded)"
    total_prs = len(groups["agent"]) + len(groups["human"])
    return dict(
        available=True,
        merged_prs=total_prs,
        capped=len(prs) >= PR_LIMIT,
        reviews_counted=note,
        agent=summary(groups["agent"]),
        human=summary(groups["human"]),
    )


def collect_cost_per_merged(cost_report: object, review: dict) -> dict:
    val = (cost_report.get("overview") or {}).get("cost") if isinstance(cost_report, dict) else None
    cost = float(val) if isinstance(val, int | float) else None
    scoped = os.environ.get("CODEBURN_SCOPED_TO_REPO") == "1"
    merged = (
        review.get("merged_prs") if review.get("available") and not review.get("capped") else None
    )
    out: dict = {"machine_wide_cost": cost, "window_days": WINDOW_DAYS, "cost_per_merged_pr": None}
    if cost is None:
        out["reason"] = "codeburn missing or no .overview.cost"
    elif not scoped:
        out["reason"] = (
            "codeburn cost is not scoped to this repo (set CODEBURN_SCOPED_TO_REPO=1 if it is)"
        )
    elif not merged:
        out["reason"] = "no complete merged-PR count (gh missing, no PRs, or PR list was capped)"
    else:
        out.update(cost_per_merged_pr=round(cost / merged, 2), merged=merged)
    return out


def collect_ablation() -> dict[str, dict]:
    script, golden = pathlib.Path("evals/dev/ablate_skill.py"), pathlib.Path("evals/dev/golden")
    if not script.is_file() or not golden.is_dir():
        return {}
    if not any(p for p in golden.glob("*.json") if not p.name.endswith(".example.json")):
        return {}
    rc, out = _run([sys.executable, str(script)], timeout=30)
    if rc != 0 or not out:
        return {}
    try:
        results = json.loads(out)
    except ValueError:
        return {}
    return {
        r["skill"]: dict(
            lift=r["lift"],
            regressions=r["regressions"],
            k=r.get("k", 1),
            zero_lift_token_tax=bool(r.get("zero_lift_token_tax")),
            model=r.get("model"),
        )
        for r in results
        if isinstance(r, dict) and "skill" in r and "lift" in r
    }


def collect_workflow_friction(limit: int = 30) -> list[dict]:
    path = pathlib.Path.home() / ".local" / "state" / "workflow-guard" / "friction.jsonl"
    if not path.is_file():
        return []
    cwd, rows = str(pathlib.Path.cwd()), []
    for line in path.read_text(errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("cwd") == cwd:
            rows.append(entry)
    return rows[-limit:]


def _count_src_comments() -> int:
    src_dir = pathlib.Path("src")
    if not src_dir.is_dir():
        return 0
    total = 0
    for py in src_dir.rglob("*.py"):
        try:
            reader = io.StringIO(py.read_text(errors="replace")).readline
            total += sum(1 for t in tokenize.generate_tokens(reader) if t.type == tokenize.COMMENT)
        except (tokenize.TokenError, IndentationError, SyntaxError):
            continue
    return total


def _scan_repo_sessions() -> dict[str, int]:
    slug = str(pathlib.Path.cwd().resolve()).replace("/", "-")
    claude_dir = pathlib.Path.home() / ".claude" / "projects" / slug
    if not claude_dir.is_dir():
        return dict(sessions_scanned=0, assistant_turns_total=0, mega_sessions_gt_100_turns=0)
    logs = sorted(claude_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
    mega = turns_total = 0
    for log in logs:
        lns = log.read_text(errors="replace").splitlines()
        turns = sum(1 for ln in lns if '"type":"assistant"' in ln or '"type": "assistant"' in ln)
        turns_total += turns
        mega += int(turns > 100)
    return dict(
        sessions_scanned=len(logs),
        assistant_turns_total=turns_total,
        mega_sessions_gt_100_turns=mega,
    )


def collect_pyramid_health(git_rework: dict) -> dict:
    prose_paths = [pathlib.Path("AGENTS.md"), *pathlib.Path(".agents/skills").glob("*/SKILL.md")]
    prose_bytes = sum(p.stat().st_size for p in prose_paths if p.is_file())
    og_dir = pathlib.Path(".opengrep/rules")
    og_files = {
        p for pat in ("*.yaml", "*.yml") for p in (og_dir.rglob(pat) if og_dir.is_dir() else ())
    }
    og_rules = sum(
        len(re.findall(r"^\s*-\s*id:\s*\S+", p.read_text(errors="replace"), re.M))
        for p in og_files
        if p.is_file()
    )
    il_f = pathlib.Path(".importlinter")
    il_n = (
        len(re.findall(r"^\[importlinter:contract:", il_f.read_text(errors="replace"), re.M))
        if il_f.is_file()
        else 0
    )
    t_dir = pathlib.Path("tests")
    py_tests = len(list(t_dir.rglob("test_*.py"))) if t_dir.is_dir() else 0
    recent = int(git_rework.get("recent_count") or 0)
    reverts = sum(
        1 for c in git_rework.get("rework_commits", []) if re.search(r"\brevert\b", c, re.I)
    )
    return dict(
        src_comment_lines=_count_src_comments(),
        agent_prose_bytes=prose_bytes,
        deterministic_check_count=og_rules + il_n + py_tests,
        revert_rate=round(reverts / recent, 3) if recent else 0.0,
        repo_sessions=_scan_repo_sessions(),
    )


def collect_longitudinal_telemetry() -> dict:
    fpath = pathlib.Path(".agents/memory/friction.jsonl")
    total = blank_cwd = over_35 = over_100 = 0
    if fpath.is_file():
        for raw in fpath.read_text(errors="replace").splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            total += 1
            if not str(row.get("cwd") or "").strip():
                blank_cwd += 1
            turns = int(row.get("turns") or 0) if str(row.get("turns") or "").isdigit() else 0
            over_35 += int(turns > 35)
            over_100 += int(turns > 100)
    rc, rev_out = _run(["git", "log", "--since=7.days", "--grep=^Revert", "--oneline"])
    reverts_7d = len(rev_out.splitlines()) if rc == 0 and rev_out else 0
    return dict(
        friction_entries=total,
        blank_cwd_pct=round((blank_cwd / total) * 100.0, 2) if total else 0.0,
        turn_warning_count=over_35,
        mega_session_share=round(over_100 / total, 3) if total else 0.0,
        reverts_7d=reverts_7d,
    )


def main() -> int:
    cost = collect_codeburn()
    git_deliv, review, rework = (
        collect_git_delivery(),
        collect_review_signals(),
        collect_git_rework(),
    )
    payload = dict(
        codeburn=cost,
        delivery=dict(git=git_deliv, review=review, cost=collect_cost_per_merged(cost, review)),
        memory=collect_memory(),
        workflow_friction=collect_workflow_friction(),
        ctx_corrections=collect_ctx(),
        git_rework=rework,
        pyramid_health=collect_pyramid_health(rework),
        longitudinal=collect_longitudinal_telemetry(),
        skills=collect_skills(),
    )
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
