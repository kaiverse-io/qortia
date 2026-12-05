---
name: statechart
description: "Generate a visual Mermaid stateDiagram-v2 statechart and invariant table from stateful source code as a PR review artifact alongside state-machine-audit. Use when reviewing or adding enums, status transitions, retries, locks, queues, or workflow state machines."
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-04"
  state: "proposed"
---

# Statechart Review Artifact

> Companion to `.agents/skills/state-machine-audit/SKILL.md`: turn implicit or explicit FSM code
> into a reviewer-readable Mermaid `stateDiagram-v2` and invariant table before merging.

## When to use

- A PR introduces or modifies a `state`/`status` enum, transition table, retry/backoff loop, lock/lease lifecycle, job queue, or multi-step workflow.
- A reviewer wants to verify terminal states, error/timeout branches, and unreachable or illegal transitions without tracing dozens of `if`/`elif` branches by hand.

## Steps

1. **Locate the state surface in source.** Inspect the module(s) under `src/` (or workflow/contract files for build-time FSMs) for:
   - state enums, string literals, or boolean flag combinations;
   - entry/terminal states (`[*] --> ...`, `... --> [*]`);
   - every transition trigger, guard condition, and side effect;
   - failure, cancellation, and timeout transitions (missing error edges are the #1 bug).
2. **Draw the `stateDiagram-v2` block.** Render all states and transitions in a Mermaid `stateDiagram-v2` fenced block in the PR description (or `docs/models/<name>.md` when durable):
   - Use exact state and event/method names from the code — never invent unimplemented states.
   - Label transitions with `event [guard] / effect` where helpful.
   - Explicitly show error, timeout, and cancellation edges; mark terminal states with `--> [*]`.
3. **Build the invariant table.** Directly below the diagram, include a table mapping each safety or liveness invariant to where it is enforced and tested:

   | Invariant | Type | Enforced in | Pinned by test / gate |
   |---|---|---|---|
   | e.g. `closed` never transitions back to `running` | Safety | `src/<pkg>/worker.py` (`Worker.start`) | `tests/boundary/test_worker.py` |

4. **Cross-check with `/state-machine-audit`.** If the diagram exposes missing guards, ambiguous concurrency, or unmodeled timeout paths, run `/state-machine-audit` to model it in Quint/TLA+ (`docs/models/<name>.qnt`) and convert counterexamples into deterministic regression + Hypothesis `RuleBasedStateMachine` tests.

## Output rules

- Every state, transition, and guard in the diagram must map 1:1 to verified code or config read in the PR.
- Flag any transition allowed by the code that violates a stated invariant as a finding before approving.
