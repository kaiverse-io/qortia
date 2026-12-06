---
name: state-machine-audit
description: "Audit stateful code and workflow transitions: draw a verified Mermaid stateDiagram-v2 and invariant table, model subtle concurrency or ordering bugs in Quint or TLA+, and pin counterexamples with Hypothesis and deterministic regression tests. Use when reviewing or modifying status enums, retries, locks, queues, or startup/shutdown lifecycles."
metadata:
  owner: "project"
  last_reviewed: "2026-12-06"
  state: "established"
---

# State-machine audit

Ordering, concurrency, and missing-error-edge bugs hide between states. Inspect real source transitions first, draw the machine, check invariants, and lock fixes in tests.

## Build-time vs runtime machines

- **Build-time workflow FSM** (`docs/`, `.github/`, `justfile`, hooks, skills): enforce transitions mechanically with CI gates, hooks, or `CODEOWNERS` — not prompts.
- **Runtime app FSM** (`src/`): enforce transitions with explicit guards, Quint/TLA+ models when non-trivial, and Hypothesis + deterministic regression tests in `tests/`.

## Steps

1. **Locate the state surface.** Inspect `src/` (or workflow files) for `state`/`status` enums, combining flags, retries/backoff, locks/leases, queues, and startup/shutdown/cancel paths. Stop at the 1–3 machines that matter.
2. **Draw `stateDiagram-v2` + invariant table.** Render exact implemented state names and `event [guard] / effect` labels in Mermaid `stateDiagram-v2`, explicitly marking error, timeout, cancellation, and terminal (`--> [*]`) edges. Below it, write an invariant table mapping each safety ("never") and liveness ("eventually") property to `Enforced in` and `Pinned by test / gate`.
3. **Model & check subtle races.** When concurrency, timers, or multi-step ordering matter, model small bounds (2–3 actors/retries) in Quint (`docs/models/<name>.qnt`) or TLA+ and trace any counterexample to a code bug, guard fix, or model fix.
4. **Pin with tests.** Add: (a) a fast deterministic regression test replaying every counterexample/illegal transition (`just ci-test`), and (b) a Hypothesis `RuleBasedStateMachine` (`settings(max_examples=50, stateful_step_count=30)`) for complex runtime machines.
5. **Record scope.** Add one line in `ARCHITECTURE.md` (states, model path, test path) and note what the model does **not** cover.

## When not to use

- Pure stateless transforms (use ordinary property tests) or trivial state with no concurrency/time (use a table-driven test).
