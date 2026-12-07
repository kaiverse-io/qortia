#!/usr/bin/env python3
"""Collect deterministic coaching signals for /dev-coach (Code Mode).

Gathers codeburn metrics, .agents/memory/ files, papercuts.md, ctx correction
hits, git rework heuristic, delivery signals (PR batch size, 14-day rework proxy, review
rounds and edit tax, cost per merged PR), pyramid_health, and skill inventory + run-log
counts + ablation lift into a single bounded JSON summary on stdout. Uses stdlib only.
"""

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


def _today_utc() -> datetime.date:
    return datetime.datetime.now(datetime.UTC).date()


def _run(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    exe = shutil.which(cmd[0])
    if not exe:
        return 1, ""
    try:
        res = subprocess.run(  # noqa: S603 -- exe resolved from hardcoded tool names via shutil.which
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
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
    files = []
    papercuts = []
    for p in sorted(mem_dir.glob("*.md")):
        if p.name == "papercuts.md":
            for line in p.read_text(errors="replace").splitlines():
                stripped = line.strip()
                if "<!--" in stripped:
                    continue
                if stripped.startswith(("- ", "## ")):
                    papercuts.append(stripped[:300])
        else:
            lines = [ln.strip() for ln in p.read_text(errors="replace").splitlines() if ln.strip()]
            preview = " | ".join(lines[:5])[:300]
            files.append({"file": p.name, "lines": len(lines), "preview": preview})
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
        sk = entry.get("skill")
        if isinstance(sk, str):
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
            continue
        if in_meta and ln.startswith("  "):
            m = re.match(r"^\s+([A-Za-z0-9_-]+):\s*(.+)$", ln)
            if m:
                val = m.group(2).strip().strip("\"'")
                meta[m.group(1)] = val
                if m.group(1) == "audience" and "audience" not in meta:
                    meta["audience"] = val
        else:
            in_meta = False
            m = re.match(r"^(audience):\s*(.+)$", ln)
            if m:
                meta[m.group(1)] = m.group(2).strip().strip("\"'")
    return len(lines) - end - 1, meta


def _is_stale_review(last_reviewed: str | None) -> bool:
    if not last_reviewed:
        return False
    try:
        reviewed = datetime.date.fromisoformat(last_reviewed.strip())
    except ValueError:
        return False
    return (_today_utc() - reviewed).days > STALE_REVIEW_DAYS


def collect_skills() -> dict:
    skills_dir = pathlib.Path(".agents/skills")
    if not skills_dir.is_dir():
        return {
            "skills": [],
            "run_log_present": False,
            "dev_skill_count": 0,
            "max_dev_skills": MAX_DEV_SKILLS,
            "over_budget": False,
        }

    run_log_present, run_counts = _read_run_counts()
    ablation = collect_ablation()
    skills = []
    dev_skill_count = 0
    for d in sorted(skills_dir.iterdir()):
        if not (d.is_dir() or d.is_symlink()):
            continue
        skill_md = d / "SKILL.md"
        if not skill_md.is_file():
            continue
        body_lines, meta = _parse_skill_meta(skill_md)
        if meta.get("audience") != "operator":
            dev_skill_count += 1
        ab = ablation.get(d.name)
        signals = [
            s
            for s, hit in (
                ("no_recorded_runs", run_log_present and not run_counts.get(d.name, 0)),
                ("lift_le_zero", ab is not None and ab["lift"] <= 0),
                ("zero_lift_token_tax", bool(ab and ab.get("zero_lift_token_tax"))),
                ("regressed_cases", bool(ab and ab.get("regressions")) and ab["k"] >= 3),
                ("bloated_skill", body_lines > MAX_SKILL_BODY_LINES),
                ("stale_review_90d", _is_stale_review(meta.get("last_reviewed"))),
            )
            if hit
        ]
        skills.append(
            {
                "name": d.name,
                "body_lines": body_lines,
                "metadata": meta,
                "recorded_runs": run_counts.get(d.name, 0) if run_log_present else None,
                "ablation": ab,
                "prune_signals": signals,
            }
        )
    return {
        "skills": skills,
        "run_log_present": run_log_present,
        "dev_skill_count": dev_skill_count,
        "max_dev_skills": MAX_DEV_SKILLS,
        "over_budget": dev_skill_count > MAX_DEV_SKILLS,
    }


def _pct(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def _default_ref() -> str:
    rc, out = _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    return out if rc == 0 and out else "HEAD"


def _batch_stats(sizes: list[int]) -> dict:
    if not sizes:
        return {"count": 0}
    return {
        "count": len(sizes),
        "median_lines": int(statistics.median(sizes)),
        "p90_lines": _pct(sizes, 0.9),
        "over_limit": sum(1 for s in sizes if s > BATCH_LIMIT),
        "limit_lines": BATCH_LIMIT,
    }


def _rework_lines() -> tuple[int, int]:
    lookback = f"{WINDOW_DAYS + REWORK_DAYS} days ago"
    _rc, out = _run(
        [
            "git",
            "log",
            _default_ref(),
            f"--since={lookback}",
            "--numstat",
            "--no-merges",
            "--format=%x01%ct",
        ],
        timeout=30,
    )
    window_start = datetime.datetime.now(datetime.UTC).timestamp() - WINDOW_DAYS * 86400
    touches: dict[str, list[tuple[int, int]]] = {}
    for block in out.split("\x01")[1:]:
        lines = block.strip().splitlines()
        if not lines or not lines[0].isdigit():
            continue
        ts = int(lines[0])
        for row in lines[1:]:
            parts = row.split("\t")
            if len(parts) != 3 or not (parts[0].isdigit() and parts[1].isdigit()):
                continue
            if parts[2].endswith(NOISE_FILES):
                continue
            touches.setdefault(parts[2], []).append((ts, int(parts[0]) + int(parts[1])))
    total = rework = 0
    for entries in touches.values():
        entries.sort()
        for i, (ts, n) in enumerate(entries):
            if ts < window_start:
                continue
            total += n
            if i and ts - entries[i - 1][0] <= REWORK_DAYS * 86400:
                rework += n
    return total, rework


def collect_git_delivery() -> dict:
    since = f"{WINDOW_DAYS} days ago"
    rc, out = _run(
        [
            "git",
            "log",
            _default_ref(),
            "--first-parent",
            f"--since={since}",
            "--shortstat",
            "--format=%x01%H",
        ],
        timeout=30,
    )
    if rc != 0:
        return {"available": False, "reason": "not a git repository or no history"}
    sizes = [
        sum(nums)
        for block in out.split("\x01")[1:]
        if (nums := [int(n) for n in re.findall(r"(\d+) (?:insertion|deletion)", block)])
    ]
    total, rework = _rework_lines()
    return {
        "available": True,
        "window_days": WINDOW_DAYS,
        "merged_commits": len(sizes),
        "batch_size": _batch_stats(sizes),
        "rework_proxy": {
            "lines_changed": total,
            "lines_in_files_retouched_within_14d": rework,
            "ratio": round(rework / total, 3) if total else None,
            "definition": "file-level proxy, not line-level churn",
        },
    }


def _parse_ts(value: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def collect_review_signals() -> dict:
    if not shutil.which("gh"):
        return {"available": False, "reason": "gh CLI not installed"}
    fields = "number,mergedAt,additions,deletions,reviews,commits,body"
    since = (_today_utc() - datetime.timedelta(days=WINDOW_DAYS)).isoformat()
    cmd = ["gh", "pr", "list", "--state", "merged", "--search", f"merged:>={since}"]
    cmd += ["--limit", str(PR_LIMIT), "--json", fields]
    rc, out = _run(cmd, timeout=60)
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
        reviews = [
            r
            for r in pr.get("reviews", [])
            if r.get("submittedAt")
            and not (r.get("author") or {}).get("login", "").endswith("[bot]")
        ]
        first = min((_parse_ts(r["submittedAt"]) for r in reviews), default=None)
        after = (
            sum(1 for c in pr.get("commits", []) if first and _parse_ts(c["committedDate"]) > first)
            if first
            else 0
        )
        groups["agent" if AGENT_PR_MARKER.search(pr.get("body") or "") else "human"].append(
            {
                "size": pr.get("additions", 0) + pr.get("deletions", 0),
                "rounds": sum(1 for r in reviews if r.get("state") == "CHANGES_REQUESTED"),
                "edit_tax": after,
            }
        )

    def summary(rows: list[dict]) -> dict:
        if not rows:
            return {"count": 0}
        return {
            "count": len(rows),
            "batch_size": _batch_stats([r["size"] for r in rows]),
            "changes_requested_rounds_mean": round(sum(r["rounds"] for r in rows) / len(rows), 2),
            "commits_after_first_review_mean": round(
                sum(r["edit_tax"] for r in rows) / len(rows), 2
            ),
        }

    return {
        "available": True,
        "merged_prs": len(groups["agent"]) + len(groups["human"]),
        "capped": len(prs) >= PR_LIMIT,
        "reviews_counted": "human reviews only (logins ending [bot] are excluded)",
        "agent": summary(groups["agent"]),
        "human": summary(groups["human"]),
    }


def collect_cost_per_merged(cost_report: object, review: dict) -> dict:
    cost = None
    if isinstance(cost_report, dict):
        value = (cost_report.get("overview") or {}).get("cost")
        cost = float(value) if isinstance(value, int | float) else None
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
        out["reason"] = (
            "no complete merged-PR count (gh missing, no PRs, or the PR list was capped)"
        )
    else:
        out.update(cost_per_merged_pr=round(cost / merged, 2), merged=merged)
    return out


def collect_ablation() -> dict[str, dict]:
    script = pathlib.Path("evals/dev/ablate_skill.py")
    golden_dir = pathlib.Path("evals/dev/golden")
    if not script.is_file() or not golden_dir.is_dir():
        return {}
    if not any(p for p in golden_dir.glob("*.json") if not p.name.endswith(".example.json")):
        return {}
    rc, out = _run([sys.executable, str(script)], timeout=30)
    if rc != 0 or not out:
        return {}
    try:
        results = json.loads(out)
    except ValueError:
        return {}
    return {
        r["skill"]: {
            "lift": r["lift"],
            "regressions": r["regressions"],
            "k": r.get("k", 1),
            "zero_lift_token_tax": bool(r.get("zero_lift_token_tax")),
            "model": r.get("model"),
        }
        for r in results
        if isinstance(r, dict) and "skill" in r and "lift" in r
    }


def collect_workflow_friction(limit: int = 30) -> list[dict]:
    path = pathlib.Path.home() / ".local" / "state" / "workflow-guard" / "friction.jsonl"
    if not path.is_file():
        return []
    cwd = str(pathlib.Path.cwd())
    rows: list[dict] = []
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
        return {"sessions_scanned": 0, "assistant_turns_total": 0, "mega_sessions_gt_100_turns": 0}
    logs = sorted(claude_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
    mega = turns_total = 0
    for log in logs:
        turns = sum(
            1
            for ln in log.read_text(errors="replace").splitlines()
            if '"type":"assistant"' in ln or '"type": "assistant"' in ln
        )
        turns_total += turns
        mega += int(turns > 100)
    return {
        "sessions_scanned": len(logs),
        "assistant_turns_total": turns_total,
        "mega_sessions_gt_100_turns": mega,
    }


def collect_pyramid_health(git_rework: dict) -> dict:
    prose_paths = [pathlib.Path("AGENTS.md"), *pathlib.Path(".agents/skills").glob("*/SKILL.md")]
    prose_bytes = sum(p.stat().st_size for p in prose_paths if p.is_file())
    og_rules = sum(
        len(re.findall(r"^\s*-\s*id:\s*\S+", p.read_text(errors="replace"), re.MULTILINE))
        for p in pathlib.Path(".opengrep/rules").rglob("*.yaml")
        if p.is_file()
    )
    il_file = pathlib.Path(".importlinter")
    il_contracts = (
        len(re.findall(r"^\[importlinter:contract:", il_file.read_text(errors="replace"), re.M))
        if il_file.is_file()
        else 0
    )
    tests_dir = pathlib.Path("tests")
    py_tests = len(list(tests_dir.rglob("test_*.py"))) if tests_dir.is_dir() else 0
    recent = int(git_rework.get("recent_count") or 0)
    reverts = sum(
        1 for c in git_rework.get("rework_commits", []) if re.search(r"\brevert\b", c, re.I)
    )
    return {
        "src_comment_lines": _count_src_comments(),
        "agent_prose_bytes": prose_bytes,
        "deterministic_check_count": og_rules + il_contracts + py_tests,
        "revert_rate": round(reverts / recent, 3) if recent else 0.0,
        "repo_sessions": _scan_repo_sessions(),
    }


def main() -> int:
    cost_report = collect_codeburn()
    git_delivery = collect_git_delivery()
    review = collect_review_signals()
    rework = collect_git_rework()
    payload = {
        "codeburn": cost_report,
        "delivery": {
            "git": git_delivery,
            "review": review,
            "cost": collect_cost_per_merged(cost_report, review),
        },
        "memory": collect_memory(),
        "workflow_friction": collect_workflow_friction(),
        "ctx_corrections": collect_ctx(),
        "git_rework": rework,
        "pyramid_health": collect_pyramid_health(rework),
        "skills": collect_skills(),
    }
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
