---
name: dev-coach
description: "Coaching loop that finds anti-patterns and unreflected corrections in session, memory and git data, then proposes AGENTS.md and skill improvements and asks before writing. Run periodically or right after a corrected mistake."
metadata:
  owner: "chassis"
  last_reviewed: "2026-11-30"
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
   This gathers `codeburn`, `.agents/memory/` previews, `papercuts.md`, `ctx` correction hits,
   `git log` rework commits, and skill inventory + run-log counts in one pass. If Claude Code's
   private auto-memory exists at `~/.claude/projects/<project-slug>/memory/`, read it read-only
   (quote nothing personal into the repo).

2. **Find unpromoted lessons and friction.** Check each memory file and `ctx` hit against `AGENTS.md`
   ("Hard rules", "Forbidden patterns", "How to work here"). Flag any correction not yet promoted.
   Group `.agents/memory/papercuts.md` entries by file, command, or skill: mechanical failures become a
   deterministic check (lint/hook/CI), judgement calls become an `AGENTS.md` rule, and wrong skill
   steps become a skill fix.

3. **Prune check (run-log gated).** Inspect `skills.run_log_present` in the collector output.
   Only when `run_log_present` is `true`, flag skills with `recorded_runs == 0` (excluding `example`
   or `state: "proposed"`) as candidates to mark `dormant` or `retired`. When `run_log_present` is
   `false`, state that non-use cannot be concluded (no run log) and skip pruning.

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
