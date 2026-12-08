---
name: adversarial-audit
description: "Run an evidence-backed adversarial security, reliability, and correctness review on code or diffs. Disprove false positives in source before reporting, cite exact file:line trigger paths, and provide minimal fixes and regression tests."
audience: developer
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-07"
  state: "established"
---

# Adversarial Audit

Review the target diff or module as an adversary looking for concrete exploit, failure, or slop paths — report only defects you verify in source or execution.

1. **Hunt concrete failure & slop surfaces:**
   - **Security & trust boundaries:** untrusted input reaching auth/authz, SQL/shell/template/path/redirect sinks, SSRF, secret/env/header leakage, TOCTOU scan-vs-use gaps, or desynced parsers.
   - **Silent failure & resource bugs:** swallowed exceptions, fail-open error handlers, unchecked `None`/empty/NaN values, leaked file handles/locks/child process groups, or unbounded buffers.
   - **Concurrency, state & comment/test theatre:** ordering races, missing idempotency/replay consumption, assertion-free or mock-tautology tests (`scripts/mutate_diff.py`), and `src/` comments violating `scripts/check_anti_slop.py` keep-clauses (`[Why:`/ADR/RFC/issue/URL citations, `# noqa`/`# type: ignore` with `-- reason`, SPDX/copyright headers; no `# ────` banners).
2. **Trace blast radius & prove reproduction (interrogation survival):**
   - Inspect callers, callees, and shared invariants across the full blast radius before concluding.
   - Execute a fast local reproduction or invariant check whenever permitted by host resource policy. Drop disproved suspicions; list unexecuted hypotheses only in a brief `Dropped / Unverified` footer rather than inflating findings.
3. **Rank & pair with a surgical fix:** Order verified defects by severity (`CRITICAL` / `HIGH` / `MEDIUM` / `LOW`) with exact `file:line`, concrete trigger input/interleaving, minimal patch, and a regression test proven to fail before the fix.
