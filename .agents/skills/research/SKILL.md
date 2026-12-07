---
name: research
description: "Conduct grounded technical research on libraries, architecture trade-offs, papers, or APIs before designing or recommending solutions. Separates verified primary-source facts from unknowns and states decision reversal conditions."
audience: developer
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-07"
  state: "established"
---

# Technical Research

Ground design choices in primary evidence (inspected code, official docs, locked releases, benchmarks, or papers) — never synthesize APIs, flags, or numbers from memory.

1. **Verify primary sources first:** Inspect installed/locked versions, official documentation, upstream specs, or primary papers and cite exact identifiers, versions, and dates (`Codebase > Static Analysis > Runtime Verification > Prose`).
2. **Separate Verified vs Unknown:** List directly observed facts under **Measured / Verified** and unconfirmed items under **Unknowns** (with the exact check that resolves each).
3. **Compare options on failure modes & cost:** Evaluate 2–3 serious options across operational failure modes, determinism, maintenance cost, and lock-in. Conclude with one clear recommendation, `[Why: ...]`, and `[Revisit if: ...]`.
