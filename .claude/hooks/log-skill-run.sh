#!/usr/bin/env bash
# Logs skill slash-command invocations (/skill-name) without recording prompt text.
# Reads Claude Code UserPromptSubmit JSON on stdin; never blocks or fails the prompt.
set -euo pipefail

python3 -c '
import datetime, json, pathlib, re, sys

try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)

prompt = payload.get("prompt") or ""
m = re.match(r"^\s*/([a-z0-9-]+)\b", prompt)
if not m:
    sys.exit(0)

skill = m.group(1)
if not (pathlib.Path(".agents/skills") / skill / "SKILL.md").is_file():
    sys.exit(0)

log = pathlib.Path(".agents/memory/skill-runs.jsonl")
log.parent.mkdir(parents=True, exist_ok=True)
entry = {
    "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "skill": skill,
}
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(entry) + "\n")
' 2>/dev/null || true
exit 0
