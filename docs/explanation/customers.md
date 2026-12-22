---
kind: explanation
status: active
audience: developer
last_reviewed: "2026-12-22"
---

# Qortia — Customers, ICP & Discovery Log

> Extended customer model for [OUTCOMES.md](../../OUTCOMES.md).

## Ideal Customer Profile (ICP)

- **Primary segment:** Engineering teams building multi-agent or long-horizon AI services that need portable, multi-tenant memory outside any single framework (`observed`).
- **Non-ICP:** In-memory toy scripts or single-user local notebooks that need zero database dependencies.

## Personas

| Persona | Stage / Horizon | Core pain | Success signal | What they reject |
| --- | --- | --- | --- | --- |
| **Agent Platform Engineer** | H0 | Operating persistent, multi-tenant agent memory without framework lock-in or cross-tenant leaks | Hybrid recall passes eval floors and Postgres RLS isolates every tenant | App-only tenant checks, vendor-locked memory APIs, or unmeasured recall changes |

## Discovery & Assumption Log

| ID | Assumption | Persona | Evidence | Validation test / signal | Outcome & date |
| --- | --- | --- | --- | --- | --- |
| A1 | Postgres RLS session GUCs enforce tenant isolation reliably under FastAPI concurrency | Agent Platform Engineer | `observed` | `tenant_transaction` + integration tests | Active |
| A2 | Standalone LiteLLM-compatible API works across hosted and local Ollama models | Agent Platform Engineer | `inferred` | `just stack-up` + `evals/run_reh.py` | Active |

## Evolution Log

| Date | Change to ICP, personas, or scope | Evidence that triggered it |
| --- | --- | --- |
| 2026-12-22 | Promoted `customers.md` and `OUTCOMES.md` from `draft` to `active` grounded in shipped README and eval harnesses. | `observed` |
