---
name: ub-mode
description: >
  Disciplined TDD, minimal root-cause edits, and enforced CRAP (<10), DRY (<0.8),
  and diff-mutation quality gates. Use when implementing or refactoring code.
metadata:
  owner: maintainer
  last_reviewed: "2026-12-21"
  state: "established"
---

# ub-mode (Chassis Adapted)

> `AGENTS.md` always wins any conflict. Never push directly to `main` or delete worktrees/branches
> without explicit operator confirmation.

## 1. First Make It Work

- **TDD (Red-Before-Green):** Write a failing test first, verify it fails for the expected reason,
  then write the minimal code to make it pass.
- **Data shape & boundaries:** Validate external input once at the boundary; keep core logic pure.
- **Idempotency & root cause:** Reproduce the defect before editing; fix the cause, not the symptom.
- **Subtract before you add:** Remove dead complexity before introducing new abstractions.

## 2. Then Make It Right (Deterministic Gates)

- **CRAP < 10:** Run `just ci-crap` (`scripts/check_crap.py`). Reduce any function with CRAP >= 10
  by splitting complexity, adding targeted tests, or both.
- **DRY < 0.8:** Run `just ci-dry` (`scripts/check_dry.py`). Eliminate structural AST duplicates
  with Jaccard similarity >= 0.8.
- **Mutation kill:** Run `just ci-mutate-diff` (`scripts/mutate_diff.py`) to verify tests catch
  real behavioral mutations on changed `src/` lines.
- **Fast inner loop:** Run `just preflight` before committing.

## 3. Follow Practice

- Commit small, verifiable units on a **feature branch** with Conventional Commits and zero
  `Co-authored-by` trailers.
- Open a PR and verify full CI (`just ci` / `just ci-remote`) is green before handoff.
