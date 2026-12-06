---
name: research
description: "Conduct grounded technical research on libraries, architecture trade-offs, papers, or APIs before designing or recommending solutions. Separates verified primary-source facts from unknowns and states decision reversal conditions."
metadata:
  owner: "chassis"
  last_reviewed: "2026-12-06"
  state: "established"
---

# Technical Research

Ground design choices in primary evidence (code read, official docs, releases, benchmarks, or papers) — never synthesize APIs or benchmarks from memory.

1. **Verify primary sources first:** Check official documentation, installed/locked versions, specs, or primary papers and cite exact identifiers, versions, and dates.
2. **Separate Verified vs Unknown:** Explicitly list what was directly observed under **Measured / Verified** and what remains unconfirmed under **Unknown** (with how to check it). Never guess unverified flags, limits, or numbers.
3. **Compare options on failure modes & cost:** Evaluate 2–3 serious options across operational failure modes, migration/maintenance cost, and lock-in. Conclude with one clear recommendation, `[Why: ...]` and `[Revisit if: ...]`.
