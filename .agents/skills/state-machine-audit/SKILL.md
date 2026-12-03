---
name: state-machine-audit
description: "Audit stateful code for ordering and concurrency bugs unit tests miss: find implicit state machines (timers, retries, concurrent writers, startup/shutdown, queues), model them with invariants in Quint or TLA+, and turn counterexamples into Hypothesis stateful tests and deterministic regression tests. Use when a module has states, retries, locks, background workers, or a repeatable multi-step workflow."
metadata:
  owner: "project"
  last_reviewed: "2026-12-02"
  state: "proposed"
---

# State-machine audit

Ordering and concurrency bugs live in the gaps between states: a retry fires after shutdown, two writers interleave, a timer outlives its owner. Example-based tests exercise the paths you thought of. This skill finds the state machine you did not draw, checks it, and keeps the bugs it finds from returning.

## Two kinds of machine: do not mix them

| | Build-time workflow FSM | Runtime app FSM |
| --- | --- | --- |
| What | How work gets done: agent task loops, PR/review/release flow, CI stages, skill lifecycle | What the product does while running: order status, connection, job queue, lock, session |
| Failure | Stuck or skipped step, unreviewed merge, loop that never ends | Lost update, double charge, deadlock, leaked resource |
| Checked by | Model plus a CI/hook gate on the transition (a deterministic check, not a prompt) | Model plus Hypothesis tests in `tests/` against the real code |
| Lives in | `docs/`, `.github/`, `justfile`, skills | `src/` |

State which kind you are auditing before step 1. A workflow FSM gets enforced by a gate (hook, CI step, CODEOWNERS); a runtime FSM gets enforced by code and tests. Model-checking a runtime machine to guard a workflow, or the reverse, wastes the effort.

## Steps

1. **Find the implicit machines.** Search for: a `status`/`state` field or enum; boolean flags that combine (`is_running and not is_closed`); retry/backoff loops; timers and schedulers; `lock`/`acquire`/`release`; queues and workers; startup/shutdown/cancel paths; "if X already happened" guards. List each as: states, events, transitions, who can trigger each event, and what runs concurrently. Stop at the 1-3 machines that matter; do not model the codebase.
2. **Write the invariants first.** Safety ("never": two owners hold the lock, a closed job runs, a charge applies twice) and liveness ("eventually": every started job finishes or fails, every retry ends). Each invariant is one sentence a reviewer can falsify.
3. **Model it.** Prefer Quint (typed, TypeScript-like syntax, `quint run` for random simulation, `quint verify` for Apalache bounded checking); use TLA+ with TLC when a team already uses it or fairness/refinement matters. Model only states and transitions relevant to the invariants, with small bounds (2-3 actors, 2-3 retries). Put models in `docs/models/<name>.qnt` (or `.tla`) and name the code it abstracts in a header comment.
4. **Run the checker; read the counterexample.** A violated invariant yields a trace of events. Decide: real bug (fix the code or tighten a guard), wrong model (fix the model), or wrong invariant (fix the invariant and say why).
5. **Convert each counterexample into two tests** in `tests/`:
   - A **deterministic regression test** replaying the exact event sequence. This is the permanent guard; it must fail before the fix.
   - A **Hypothesis `RuleBasedStateMachine`**: one `@rule` per event, `@precondition` mirroring the model's guards, `@invariant` per safety property, run against the real class. This explores sequences the model did not name. Keep the example budget low in CI (`settings(max_examples=50, stateful_step_count=30)`), higher in an on-demand run.
6. **Record it.** One line per machine in `ARCHITECTURE.md` (states, model path, test path), and the invariants as comments next to the code that must uphold them.

## Tooling

Hypothesis is not a default dependency: add it on first use with `uv add --dev hypothesis`. Quint (`npm i -g @informalsystems/quint`) and TLA+ tools are on-demand and need a JVM for `quint verify`/TLC; none run in `just ci`. The checked-in artifacts are the model, the tests, and the doc line.

## Done when

- Each audited machine has named invariants, a model that checks, and tests derived from every counterexample found.
- The deterministic regression tests run in `just ci-test` and are fast.
- You can say which parts of the machine the model does **not** cover. A model proves the model; the Hypothesis run is what ties it to the code.

## When not to use

- Stateless transforms or pure functions: use ordinary property tests.
- Machines with a handful of states and no concurrency or time: a table-driven test is enough.
- Distributed protocols across real networks: this skill finds logic bugs, not partition behaviour. Use a specialised tool.
