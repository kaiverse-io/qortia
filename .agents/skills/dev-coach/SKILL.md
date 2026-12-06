---
name: dev-coach
description: "Coaching loop that finds anti-patterns and unreflected corrections in session, memory and git data, then proposes AGENTS.md and skill improvements and asks before writing. Run periodically or right after a corrected mistake."
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-06"
  state: "established"
---

# Dev Coach

> The chassis's coaching loop: anti-pattern detection + an AGENTS.md/skills auditor
> that writes improvements back. Invoke with `/dev-coach`.
>
> **Complements [AI Engineer Coach](https://github.com/microsoft/ai-engineering-coach)**
> (installed by `.devcontainer/post-create.sh` — 45 anti-pattern rules, practice scores, skill
> mining, VS Code dashboard). AEC's harness support documents GitHub Copilot; its Claude Code
> session-log coverage is unconfirmed. This skill is Claude-Code-native: it reads this project's
> own memory files and AGENTS.md directly via tools Claude Code already has, no dashboard needed.
> Use both — AEC for the broader practice-score view, `/dev-coach` for closing the
> feedback-memory-to-AGENTS.md loop specifically.
>
> **Also draws on `ctx`** (same `post-create.sh` bucket-C cockpit) where present — see step 2a. Not required; it sharpens the signal beyond memory files and git log.

## What this skill does

Reviews recent agent-assisted work in this repo, finds recurring friction (corrections the user
had to repeat, rework, low one-shot rate), and proposes specific additions to `AGENTS.md` or new
skills — then asks before writing anything. It never edits silently.

## Steps

1. **Collect signals deterministically.** Run `python3 .agents/skills/dev-coach/scripts/collect_signals.py`.
   This gathers `codeburn`, `.agents/memory/` previews, `papercuts.md`, `workflow-guard` error
   friction (`~/.local/state/workflow-guard/friction.jsonl`), `ctx` correction hits,
   `git log` rework commits, and skill inventory + staleness/bloat/ablation prune signals in one pass. If Claude Code's
   private auto-memory exists at `~/.claude/projects/<project-slug>/memory/`, read it read-only
   (quote nothing personal into the repo).

2. **Find unpromoted lessons and friction (check-first hierarchy).** Check each memory file,
   `.agents/memory/papercuts.md` entry, and `ctx` hit against existing checks and `AGENTS.md`
   ("Hard rules", "Forbidden patterns", "How to work here"). Flag any correction not yet promoted,
   and route each fix using a strict **check-first hierarchy**:
   - **Deterministic check first:** Mechanical or repeatable failures (pattern/syntax violations,
     import boundaries, contract drift, ordering bugs) **must** first become a deterministic check —
     an `.opengrep/rules/` rule, `ruff` rule, `.importlinter` contract, CI gate, or
     pytest/Hypothesis test — before considering prose.
   - **Skill fix:** Wrong or incomplete tool steps become a targeted skill edit.
   - **`AGENTS.md` last:** Only non-mechanizable judgment calls go into `AGENTS.md`.

3. **Prune check (instrument-gated).** Read each skill's `prune_signals` from the collector.
   `no_recorded_runs` is valid only when `skills.run_log_present` is `true`. `lift_le_zero` and
   `regressed_cases` are valid only when the skill's `ablation` is not `null` (a fixture in
   `evals/dev/golden/`). A skill with `ablation: null` is *unmeasured*, never "no value".
   A signal opens a proposal to mark the skill `dormant` or `retired`, excluding `example` and
   `state: "proposed"` skills. Never prune on rework correlation alone.

3b. **Delivery signals (context, not verdict).** Report `delivery.git` (batch size per merged
   commit, file-level 14-day rework proxy), `delivery.review` (per merged PR: review rounds,
   commits after first review, agent vs human; needs `gh`) and `delivery.cost`
   (`machine_wide_cost`; `cost_per_merged_pr` stays `null` unless codeburn is scoped to this repo,
   because codeburn documents no per-project filter). Each says why it is `null` when its instrument is
   missing; do not estimate around that. Flag large-batch PRs (`over_limit`) and a rising rework
   ratio as friction for step 2.

4. **Quality-rubric report (judgement only, never blocks).** Note any *rajasic* signs (skill
   bloat, duplicate instructions) or *tamasic* signs (ungated/unverified steps) across
   `.agents/skills/`.

5. **Cross-reference, report, then ask.** Verify no existing opengrep rule, import-linter contract,
   or `AGENTS.md` rule already covers each proposal. Present the evidence (memory file, commit
   hash, or papercut entry) and exact proposed text, and **wait for approval** before editing.
   After applying approved papercut fixes, remove the resolved entries from `papercuts.md`.

## When to use

- Periodically (e.g. weekly, or after a noticeably frustrating session) to close the loop between
  "the user corrected something" and "the rule is now durable in AGENTS.md."
- Right after a session where the user repeated a correction they'd already given before — that's
  the strongest signal this skill exists to catch.

## When NOT to use

- Mid-task, as a distraction from the actual work.
- As a substitute for the real eval harness (`evals/`) — this is about dev-process friction, not
  product-quality scoring.
