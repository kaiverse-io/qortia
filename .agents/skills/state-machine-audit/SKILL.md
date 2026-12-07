---
name: state-machine-audit
description: "Audit stateful code and workflow transitions: draw a verified Mermaid stateDiagram-v2 and invariant table, model subtle concurrency or ordering bugs in Quint or TLA+, and pin counterexamples with Hypothesis and deterministic regression tests. Use when reviewing or modifying status enums, retries, locks, queues, or startup/shutdown lifecycles."
audience: developer
metadata:
  owner: "project"
  last_reviewed: "2026-12-07"
  state: "established"
---

# State-machine audit

Ordering, concurrency, and missing-error-edge bugs hide between states. Inspect real source transitions first, draw or compile the machine, verify invariants, and prove tests fail on broken guards.

## Build-time vs runtime machines

- **Build-time workflow FSM** (`docs/`, `.github/`, `justfile`, hooks, skills): enforce transitions mechanically with CI gates, hooks, or `CODEOWNERS` — not prompts.
- **Runtime app FSM** (`src/`): enforce transitions with explicit guards, Quint/TLA+ models when non-trivial, and Hypothesis + deterministic regression tests in `tests/`.

## Steps

1. **Locate the state surface.** Inspect `src/` (or workflow files) for `state`/`status` enums, implicit boolean-flag products, retries/backoff, locks/leases, queues, and startup/shutdown/cancel paths. Focus on the 1–3 machines that carry real ordering risk.
2. **Draw `stateDiagram-v2` + invariant table (or compile `.fsm.json`).** Render exact implemented state names and `event [guard] / effect` labels in Mermaid `stateDiagram-v2` (or `docs/models/<name>.fsm.json` compiled via `python3 scripts/check_formal_models.py --write-charts`), marking error, timeout, cancellation, and terminal (`--> [*]`) edges. Write an invariant table mapping each safety ("never") and liveness ("eventually") property to `Enforced in` and `Pinned by test / gate`.
3. **Model subtle races & stamp `sync_commit`.** When concurrency, timers, or multi-actor ordering matter, model small bounds (2–3 actors/retries) in Quint (`docs/models/<name>.qnt`) or TLA+ (`docs/models/<name>.tla`) with `covers: src/...` and `sync_commit: <git-sha>` headers verified by `scripts/check_formal_models.py`.
4. **Pin with able-to-fail tests.** Add: (a) a fast deterministic regression test replaying every counterexample and illegal transition (`just test-fast`), and (b) a Hypothesis `RuleBasedStateMachine` (`tests/conftest.py` loads `dev`/`ci` profiles). Verify the test is able-to-fail by breaking one guard in scratch or running `python3 scripts/mutate_diff.py`.
5. **Record scope.** Add one line in `ARCHITECTURE.md` (states, model path, test path) and state what the model leaves out.

## When not to use

- Pure stateless transforms (use ordinary `@given` property tests) or trivial 2-state flags with no concurrency/time (use a table-driven test).
