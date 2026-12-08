---
name: dev-coach
description: "Coaching loop that finds anti-patterns and unreflected corrections in session, memory and git data, then proposes deterministic checks, skill fixes, or AGENTS.md updates and asks before writing."
audience: developer
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-07"
  state: "established"
---

# Dev Coach

> Deterministic coaching loop (`Codebase > Static Analysis > Runtime Verification > Minimal Prose`).
> Invoke with `/dev-coach` periodically or right after a repeated user correction.

## Steps

1. **Collect signals deterministically.** Run `python3 .agents/skills/dev-coach/scripts/collect_signals.py`.
   This gathers `codeburn`, `.agents/memory/` previews, `.agents/memory/papercuts.md`, `workflow-guard`
   friction (`~/.local/state/workflow-guard/friction.jsonl`), `ctx` correction hits, `git log` rework,
   `pyramid_health` (`src/` comment count, prose bytes, deterministic check count, revert rate, session
   phase tokens), and skill inventory + prune signals in one pass. If `~/.claude/projects/<slug>/memory/`
   exists, inspect it read-only without copying personal context into the repo.

2. **Route every lesson via the check-first hierarchy (check-first correction protocol).** Cross-check each memory
   entry, `.agents/memory/papercuts.md` item, `friction.jsonl` failure, and `ctx` hit against existing
   gates and `AGENTS.md`. Route unpromoted lessons in strict priority order:
   - **Deterministic check first:** Mechanical or repeatable failures (pattern/syntax violations,
     comment/markdown slop, import boundaries, contract drift, ordering bugs) **must** first become an
     `.opengrep/rules/` rule, `ruff` rule, `.importlinter` contract, `scripts/check_anti_slop.py` rule,
     CI gate (`just preflight` / `just ci`), or pytest/Hypothesis test — never prose when code can enforce it.
   - **Prove-fail + diff ratchet:** Before proposing a check, run it against a positive bad fixture (must
     fail) and the current tree (must pass with 0 false positives). If legacy code violates the new check,
     scope enforcement to changed files or a baseline ratchet rather than weakening the rule.
   - **Skill fix second:** Wrong or incomplete multi-step workflows become a concise skill edit (`<=100` lines).
   - **`AGENTS.md` last:** Only non-mechanizable human judgment calls enter `AGENTS.md` (`<=120` lines).

3. **Prune check (instrument-gated).** Read each skill's `prune_signals` from the collector:
   - `no_recorded_runs` applies only when `skills.run_log_present` is `true`.
   - `lift_le_zero` and `regressed_cases` apply only when `ablation` is not `null` (`evals/dev/golden/`).
     `ablation: null` means *unmeasured*, never "no value".
   - Propose `dormant` or `retired` only on valid signals (excluding `state: "proposed"`), never on rework correlation alone.

4. **Delivery & pyramid health (context, not verdict).** Report `delivery.git` (PR batch size, 14-day
   file rework proxy), `delivery.review` (review rounds, post-review edit tax), `delivery.cost`
   (`machine_wide_cost`; `cost_per_merged_pr` stays `null` unless scoped), and `pyramid_health`
   (flag rising `src/` comment ratios, bloated prose, >100-turn mega-sessions, or ungated rules).
   Also flag skill bloat, duplicate instructions, or unverified steps across `.agents/skills/`.

5. **Cross-reference, present evidence, and ask before writing.** Verify no existing `.opengrep/rules/`
   rule, `.importlinter` contract, or `AGENTS.md` line already covers each proposal. Cite exact evidence
   (commit hash, `friction.jsonl` event, or `papercuts.md` bullet), show the exact diff, and **wait for
   approval** before editing. Remove resolved entries from `.agents/memory/papercuts.md` once applied.

## When NOT to use

- Mid-task as a distraction from active delivery, or as a substitute for `evals/`.
