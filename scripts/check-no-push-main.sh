#!/usr/bin/env bash
set -euo pipefail

if [[ "${ALLOW_DIRECT_MAIN_PUSH:-0}" == "1" ]]; then
  exit 0
fi

fail() {
  echo "error: direct push to '$1' is blocked — push a feature branch and open a PR instead." >&2
  echo "       (If a human intentionally needs to override, set ALLOW_DIRECT_MAIN_PUSH=1.)" >&2
  exit 1
}

is_protected_ref() {
  local ref="${1:-}"
  [[ "$ref" == "main" || "$ref" == "master" || "$ref" == "refs/heads/main" || "$ref" == "refs/heads/master" ]]
}

saw_ref=0
for arg in "$@"; do
  if is_protected_ref "${arg#*:}"; then
    fail "${arg#*:}"
  elif [[ "$arg" == "--tags" || "$arg" == refs/tags/* ]]; then
    saw_ref=1
  fi
done

if [[ -n "${PRE_COMMIT_REMOTE_BRANCH:-}" ]]; then
  if is_protected_ref "$PRE_COMMIT_REMOTE_BRANCH"; then
    fail "${PRE_COMMIT_REMOTE_BRANCH#refs/heads/}"
  fi
  saw_ref=1
fi

if [[ ! -t 0 ]]; then
  while read -r _local_ref _local_sha remote_ref _remote_sha; do
    [[ -n "${remote_ref:-}" ]] || continue
    saw_ref=1
    if is_protected_ref "$remote_ref"; then
      fail "${remote_ref#refs/heads/}"
    fi
  done
  if [[ "$saw_ref" -eq 0 && -z "${PRE_COMMIT_LOCAL_BRANCH:-}" && -z "${PRE_COMMIT_FROM_REF:-}" ]]; then
    exit 0
  fi
fi

if [[ "$saw_ref" -eq 0 ]]; then
  if is_protected_ref "${PRE_COMMIT_LOCAL_BRANCH:-}"; then
    fail "${PRE_COMMIT_LOCAL_BRANCH#refs/heads/}"
  fi
  branch="$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  if is_protected_ref "$branch"; then
    fail "$branch"
  fi
fi
