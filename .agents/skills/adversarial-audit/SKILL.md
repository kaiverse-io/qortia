---
name: adversarial-audit
description: "Run an evidence-backed adversarial security, reliability, and correctness review on code or diffs. Disprove false positives in source before reporting, cite exact file:line trigger paths, and provide minimal fixes and regression tests."
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-06"
  state: "established"
---

# Adversarial Audit

Review the target diff or module as an adversary looking for concrete exploit or failure paths — report only defects you verify in the code.

1. **Hunt the real failure surfaces:**
   - **Security & trust boundaries:** untrusted input to auth/authz, SQL/shell/template/path sinks, SSRF, secret/env leakage, desynced validation.
   - **Silent failure & resource bugs:** swallowed exceptions, fallback masking errors, unchecked `None`/empty values, leaked handles/locks/subprocesses.
   - **Concurrency & ordering:** TOCTOU races, unguarded shared state, retries after cancel/shutdown, missing idempotency.
2. **Disprove before reporting:** Trace data and control flow from entry to sink. Drop any suspicion whose guard or caller already blocks the trigger; keep only verified defects with exact `file:line`, concrete trigger input/interleaving, and impact.
3. **Rank & pair with a fix:** Order findings by severity (`HIGH` / `MEDIUM` / `LOW`). Give the minimal surgical patch and exact regression test that fails before the fix.
