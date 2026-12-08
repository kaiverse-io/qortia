#!/usr/bin/env bash
# Logs skill slash-command invocations (/skill-name) across Claude Code and Antigravity
# without recording prompt text.
set -euo pipefail

ag_mode=0
if [ "${1:-}" = "--antigravity" ]; then
  ag_mode=1
fi

if [ -n "${CLAUDE_PROJECT_DIR:-}" ]; then
  cd "$CLAUDE_PROJECT_DIR" 2>/dev/null || true
elif [ ! -d ".agents" ] && [ -d "../.agents" ]; then
  cd .. 2>/dev/null || true
fi

PYTHONDONTWRITEBYTECODE=1 python3 -c '
import datetime, json, pathlib, re, subprocess, sys

try:
    payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        sys.exit(0)
except Exception:
    sys.exit(0)

repo_root = pathlib.Path.cwd()
if not (repo_root / ".agents/skills").is_dir():
    cand = payload.get("cwd") or ((payload.get("workspacePaths") or [""])[0] if isinstance(payload.get("workspacePaths"), list) else "")
    if cand and (pathlib.Path(str(cand)) / ".agents/skills").is_dir():
        repo_root = pathlib.Path(str(cand))

prompt = str(payload.get("prompt") or payload.get("lastUserInput") or payload.get("userInput") or "")
m = re.match(r"^\s*/([a-z0-9-]+)\b", prompt)
if not m:
    sys.exit(0)

skill = m.group(1)
if not (repo_root / ".agents/skills" / skill / "SKILL.md").is_file():
    sys.exit(0)

rev = None
dirty = None
try:
    r = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        timeout=2,
    )
    if r.returncode == 0 and r.stdout.strip():
        rev = r.stdout.strip()
        s = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if s.returncode == 0:
            dirty = bool(s.stdout.strip())
except Exception:
    pass

log = repo_root / ".agents/memory/skill-runs.jsonl"
log.parent.mkdir(parents=True, exist_ok=True)
entry = {
    "ts": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "skill": skill,
    "vcs.revision": rev,
    "vcs.dirty": dirty,
}
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(entry) + "\n")
' 2>/dev/null || true

if [ "$ag_mode" = 1 ]; then
  echo "{}"
fi
exit 0
