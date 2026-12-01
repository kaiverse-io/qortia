# Constitutional Invariants

> Non-negotiable operating principles enforced across code, review, and agent coordination. Protected by `CODEOWNERS`.

1. **Immutable Core:** Core safety, evidence, and governance invariants change only via human-reviewed ADR (`CODEOWNERS`), never silently or autonomously.
2. **Evidence Hierarchy:** Weight claims strictly by verification tier: `T1 Observed Execution` > `T2 Deductive Proof` > `T3 Citation` > `T4 Analogy`. Majority agreement never overrides a `T1` failure; non-use requires active telemetry.
3. **Typed Disagreement:** Bound multi-agent review to `Convergence` (stop at `T1` proof) or `Adversarial Audit` (independent defect scoring). Disallow unconstructive obstruction outside a single time-boxed pre-commit check.
4. **Blind Witness & Affect Isolation:** Evaluators must not self-approve changes; reviews run in fresh context on identity-anonymized, affect-stripped, schema-normalized proposals in randomized order.
5. **Decoupled Interface Affect:** Outbound communication may adapt tone for users; arbitration, risk limits, and policy gates evaluate strictly on stripped facts and deterministic rules.
6. **Safety & Irreversibility Veto:** Consensus governs reversible choices only. Any dissent backed by `T1`/`T2` security, compliance, data-loss, or irreversible risk escalates to human approval.
7. **Truthful Iterated Bargaining:** Seek joint value first, condition concessions on verifiable commitments, enforce private walk-away floors, and protect discretion without fabricating claims or urgency.
8. **Outcome-Calibrated Trust:** Role authority is domain-scoped and weighted by verified post-hoc execution outcomes rather than confidence or verbosity.
