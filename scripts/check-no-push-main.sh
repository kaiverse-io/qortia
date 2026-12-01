#!/usr/bin/env bash
set -euo pipefail

# Block accidental direct pushes to main/master (defense-in-depth for GitHub Free
# private repos where server-side branch protection is unavailable).
# Invoked by git pre-push / pre-commit (reads `<local_ref> <local_sha> <remote_ref> <remote_sha>`
# from stdin when present, and falls back to current branch if stdin is empty).
# Humans can override intentionally with ALLOW_DIRECT_MAIN_PUSH=1.

if [[ "${ALLOW_DIRECT_MAIN_PUSH:-0}" == "1" ]]; then
  exit 0
fi

fail() {
  echo "error: direct push to '$1' is blocked — push a feature branch and open a PR instead." >&2
  echo "       (If a human intentionally needs to override, set ALLOW_DIRECT_MAIN_PUSH=1.)" >&2
  exit 1
}

saw_ref=0
if [[ ! -t 0 ]]; then
  while read -r _local_ref _local_sha remote_ref _remote_sha; do
    [[ -n "${remote_ref:-}" ]] || continue
    saw_ref=1
    if [[ "$remote_ref" == "refs/heads/main" || "$remote_ref" == "refs/heads/master" ]]; then
      fail "${remote_ref#refs/heads/}"
    fi
  done
fi

if [[ "$saw_ref" -eq 0 ]]; then
  branch="$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  if [[ "$branch" == "main" || "$branch" == "master" ]]; then
    fail "$branch"
  fi
fi
