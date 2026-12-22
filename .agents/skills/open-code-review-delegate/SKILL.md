---
name: open-code-review-delegate
description: "Review workspace changes, PRs, commits, or branch comparisons with the host agent's model using the deterministic ocr CLI for file selection and rule grouping (LLM-free on the OCR side). Verifies candidate findings empirically before reporting or editing."
audience: developer
metadata:
  owner: "chassis"
  upstream: "alibaba/open-code-review@v1.14.17"
  license: "Apache-2.0"
  last_reviewed: "2026-12-21"
  state: "established"
---

# Open Code Review — Delegation Mode

Use the deterministic `ocr` CLI (LLM-free in delegate mode) to select reviewable files and group review rules, then perform the review with the active host agent session.

## Prerequisite

Requires the SHA-256-pinned `ocr` binary on `PATH` (preinstalled in the devcontainer and CI, or install via `scripts/bootstrap-global-harness.sh --with-cockpit`). If missing, report the prerequisite and stop; do not substitute `ocr review` or ask for an API key.

## Workflow

1. **Preview — determine what to review:**
   ```bash
   ocr delegate preview --format json [--from <ref> [--to <ref>]] [--commit <hash>] [--exclude <patterns>]
   ```
   Shortcut for comparing against `main`: `just review-preview`. Omit `--from`/`--commit` for workspace mode (includes untracked files). Range mode compares `merge_base..to` (`--to` defaults to `HEAD`) and excludes uncommitted changes; range and commit flags are mutually exclusive.
2. **Fetch grouped rules:**
   ```bash
   ocr delegate rule --format json [--from <ref> [--to <ref>]] [--commit <hash>] <path1> <path2> ...
   ```
   Pass the `reviewable_files` paths and the exact same range/commit flags used in Step 1.
3. **Read plain diffs (`git --no-pager`):**
   - Range: `git --no-pager diff --no-ext-diff --no-textconv --no-color <merge_base>..<to> -- "<path>"`
   - Commit: `git --no-pager show --no-ext-diff --no-textconv --no-color <commit> -- "<path>"`
   - Workspace tracked: `git --no-pager diff --no-ext-diff --no-textconv --no-color HEAD -- "<path>"`
   - Workspace untracked: read `<path>` directly.
   Use `--output="<abs-tmp-file>"` outside the repo for large diffs, then remove the temp file after reading.
4. **Review every previewed file:** Track each `(path, status)` entry as `reviewed` or `skipped` (with concrete reason). Batch large diffs by shared rule group. Do not stop at the first high-severity issue. Inspect callers, contracts, or deleted files when assessing behavior changes. Do not pass `--analysis` to `ocr delegate`.
5. **Verify before reporting (`Blind Witness` / `T1`):**
   - Empirically verify every candidate finding in source, callers, or tests before reporting or editing.
   - Discard false positives silently — never report unverified guesses or trigger spurious edits.
6. **Report:** State mode (`delegation`), coverage (`total_files`, `reviewed_files`, `skipped_files`, `coverage_rate`, reasons for skips), and findings ranked by severity (`critical`, `high`, `medium`, `low`) with `path`, `start_line`–`end_line`, `category`, and concrete impact/fix. Report material intentional behavior changes separately (before vs after, supporting location).
7. **Fix (only if requested):** Apply `critical`/`high` fixes directly, summarize `medium` items needing judgment, and skip `low` nits unless trivial.

## Notes

- Use `--repo <path>` when running outside the target repository root.
- If `--background-file` exceeds limits (1 MiB raw / 8000 chars sanitized), summarize review-critical requirements cleanly and pass via `--background` (or a new bounded file) instead of silently truncating.
- If an older `ocr` rejects `--format json` with `unknown flag: --format`, rerun without `--format` and consume text output directly without fabricating JSON fields.
