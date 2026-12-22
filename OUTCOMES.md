---
kind: outcomes-contract
status: active
last_reviewed: "2026-12-22"
---

# Qortia — Outcomes

> Working-backwards contract for Qortia, aligned with [docs/explanation/customers.md](docs/explanation/customers.md).

## Working backwards

Teams operating AI agents can drop in a standalone FastAPI + Postgres/pgvector memory service with hybrid BM25 + vector RRF recall, entity-graph traversal, background reflection consolidation, and multi-tenant isolation enforced by Postgres row-level security.

## ICP & personas

- **Target ICP:** Engineering teams building multi-agent or long-horizon AI services that need portable, multi-tenant memory outside any single framework.
- **Non-ICP:** In-memory toy scripts or single-user local notebooks that need zero database dependencies.

| Persona | Job to be done | Primary surface | Evidence |
| --- | --- | --- | --- |
| **Agent Platform Engineer** | Deploy and operate a multi-tenant RLS-isolated memory layer with reliable hybrid recall and consolidation. | FastAPI HTTP API (`/v1/*`) & `qortia-worker` | `observed` |

## North Star

- **North Star:** Accurate, tenant-isolated memory recall at bounded context cost across hybrid lexical + vector queries.

## KPIs (3–5, HEART)

| KPI | Persona | HEART | Measured by | Baseline | Target | By |
| --- | --- | --- | --- | --- | --- | --- |
| **Hybrid recall quality** | Agent Platform Engineer | Task success | `evals/run_reh.py` & `evals/run_scale_eval.py` | `unknown` | Maintain/raise measured floors | 2027-03-31 |
| **Test coverage floor** | Agent Platform Engineer | Reliability | `pytest --cov-fail-under=90` | `90%` | >= 90% | 2027-03-31 |

## Guardrail counter-metrics (1–3, pre-committed)

| Guardrail | Floor / ceiling | Measured by | On breach |
| --- | --- | --- | --- |
| **Tenant isolation (RLS)** | 0 cross-tenant leaks | Postgres RLS integration tests | Block PR |
| **Code duplication (`DRY`)** | `< 0.80` AST Jaccard | `scripts/check_dry.py` | Refactor before merge |

## Discovery & assumption log

| Assumption | Persona | Evidence | Test / Signal | Status / Changed |
| --- | --- | --- | --- | --- |
| Postgres RLS GUCs isolate tenants without app-layer trust | Agent Platform Engineer | `observed` | Integration tests (`tenant_transaction`) | Active |
| Hybrid BM25 + pgvector RRF recall outperforms single-mode retrieval | Agent Platform Engineer | `inferred` | `evals/run_reh.py` & `evals/run_scale_eval.py` | Active |

## Sunset and prune triggers

- Any KPI that fails to inform a decision across two review cycles is removed.
- Any eval harness that duplicates another without new signal is consolidated.
