#!/usr/bin/env bash
# SessionStart hook — reports installed cockpit tools truthfully without blocking startup.
set -uo pipefail

ag_mode=0
if [ "${1:-}" = "--antigravity" ]; then
  ag_mode=1
fi

if [ -n "${CLAUDE_PROJECT_DIR:-}" ]; then
  cd "$CLAUDE_PROJECT_DIR" 2>/dev/null || true
elif [ ! -d ".agents" ] && [ -d "../.agents" ]; then
  cd .. 2>/dev/null || true
fi

run_bounded() {
  local secs="$1"
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout "$secs" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then
    gtimeout "$secs" "$@"
  else
    "$@" &
    local pid=$!
    ( sleep "$secs" 2>/dev/null && kill "$pid" 2>/dev/null ) &
    local watcher=$!
    wait "$pid" 2>/dev/null
    local rc=$?
    kill "$watcher" 2>/dev/null || true
    wait "$watcher" 2>/dev/null || true
    return "$rc"
  fi
}

report="graphify-out/GRAPH_REPORT.md"
refreshed=0
if command -v graphify >/dev/null 2>&1; then
  run_bounded 5 graphify update . >/dev/null 2>&1 && refreshed=1
fi

have_ctx=0
if command -v ctx >/dev/null 2>&1; then
  have_ctx=1
  run_bounded 3 ctx setup >/dev/null 2>&1 || true
fi

lines=""
if [ -f "$report" ]; then
  if [ "$refreshed" = 1 ]; then
    lines+="- graphify: $report was just refreshed — check its God Nodes /
  communities before exploring unfamiliar code, instead of re-grepping from scratch.
"
  else
    lines+="- graphify: $report exists but was not refreshed this session, so it may be
  stale — treat its God Nodes / communities as a starting point, not as current fact.
"
  fi
fi
# shellcheck disable=SC2016  # backticks are literal text for the agent
if [ "$have_ctx" = 1 ]; then
  lines+='- ctx: run `ctx search "<topic>"` before starting non-trivial work — it searches full
  past session transcripts, not just memory files, for prior decisions or corrections.
'
fi
if [ -f .agents/skills/dev-coach/SKILL.md ]; then
  lines+='- /dev-coach: run periodically, or right after a corrected mistake, to promote recurring
  friction into deterministic checks first (lint/AST/import-linter/test) and AGENTS.md last.
'
fi

if [ "$ag_mode" = 1 ]; then
  if [ -n "$lines" ]; then
    msg=$(printf 'AI-usage cockpit for this project (detail in docs/explanation/harness-and-cockpit.md):\n%s' "$lines")
    PYTHONDONTWRITEBYTECODE=1 python3 -c 'import json,sys; print(json.dumps({"injectSteps":[{"systemMessage":{"systemMessage":sys.argv[1]}}]}))' "$msg" 2>/dev/null || echo "{}"
  else
    echo "{}"
  fi
  exit 0
fi

if [ -n "$lines" ]; then
  printf 'AI-usage cockpit for this project (detail in\ndocs/explanation/harness-and-cockpit.md):\n%s' "$lines"
fi

exit 0
