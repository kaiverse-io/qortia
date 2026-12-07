# Copilot Instructions

Read `AGENTS.md` first — it is the canonical instruction file for this repository.

Key context:
- `AGENTS.md` — workflow, project boundaries, and forbidden patterns
- `CONSTITUTION.md` — non-negotiable operating invariants (`CODEOWNERS`-protected)
- `OUTCOMES.md` — North Star, KPIs, and guardrail counter-metrics (`just verify` source of truth)
- `ARCHITECTURE.md` — component overview and diagram (`just ci-arch`)
- `docs/reference/cli-commands.md` and `llms.txt` — generated CLI and docs index (if present)

Key rules: run `just verify` before handoff, never add `Co-authored-by` trailers, and never inline 200+ char prompts (keep them under `prompts/`).
