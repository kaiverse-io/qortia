---
kind: outcomes-contract
status: draft
last_reviewed: <!-- update when reviewing -->
---

# Qortia — Outcomes

> The source of truth for what "ran it like a user" means here. `just verify` (see the
> `justfile`) and anything under `evals/` should check *these* outcomes, not a second,
> private idea of success. Fill the slots on day 0 — a rough number you can later beat or
> miss is worth more than a perfect one you never wrote down. Keep this file under ~120 lines;
> overflow detailed ICP/discovery notes into [docs/explanation/customers.md](docs/explanation/customers.md).

## Working backwards

One paragraph, written as if the launch announcement already shipped. Who is the user, what can
they now do that they could not, and what would make them say it was worth it?

<!-- TODO: press-release paragraph -->

## ICP & personas

State who this product serves and mark Day-0 claims honestly as `hypothesis` or `unknown` until
real user evidence upgrades them. Expand deeper profiles in
[docs/explanation/customers.md](docs/explanation/customers.md).

- **Target ICP (Day-0 `hypothesis`):** <!-- who has this problem urgently enough to adopt/pay -->
- **Non-ICP:** <!-- who we are explicitly NOT building for in v1 -->

| Persona | Job to be done | Primary surface | Evidence |
| --- | --- | --- | --- |
| <!-- e.g. Operator / Developer / Buyer --> | <!-- concrete job --> | <!-- CLI / API / UI --> | `hypothesis` |
<!-- | Tool-Driving Agent | Drive CLI tools via `--json`, `mcp`, `guide`, and `doctor`, halting at `exit 4` on `person`/`spend` boundaries | CLI `--json` / MCP / `llms.txt` | `inferred` | -->

## North Star

One metric that moves when users get real value (not activity). Name it, its unit, how it is
measured, and where the number comes from.

- **North Star:** <!-- e.g. weekly tasks completed end-to-end without human rescue -->

## KPIs (3–5, HEART)

Pick from Happiness, Engagement, Adoption, Retention, Task success — only what applies. Every KPI
names a **Persona**, a baseline (`unknown` until measured), and a target with a date.

| KPI | Persona | HEART | Measured by | Baseline | Target | By |
| --- | --- | --- | --- | --- | --- | --- |
| <!-- name --> | <!-- persona --> | <!-- T --> | <!-- query / eval / dashboard --> | `unknown` | <!-- n --> | <!-- date --> |

## Guardrail counter-metrics (1–3, pre-committed)

What must **not** get worse while the KPIs improve. Commit to the floor now, before a KPI win
tempts you to rationalise a regression. Crossing a floor blocks the release, not just the report.

| Guardrail | Floor / ceiling | Measured by | On breach |
| --- | --- | --- | --- |
| <!-- e.g. p95 latency, cost per task, error rate --> | <!-- n --> | <!-- source --> | <!-- stop ship / revert --> |

## Discovery & assumption log

Track product assumptions by evidence (`observed` > `inferred` > `hypothesis` > `unknown`). When
this table grows past ~8 rows, move history into [docs/explanation/customers.md](docs/explanation/customers.md).

| Assumption | Persona | Evidence | Test / Signal | Status / Changed |
| --- | --- | --- | --- | --- |
| <!-- core value/willingness assumption --> | <!-- persona --> | `hypothesis` | <!-- interview / eval / conversion --> | <!-- open / confirmed / invalidated --> |

## Sunset and prune triggers

A KPI, guardrail, or feature that no longer changes a decision is dead weight. State when each is
dropped, and review this section at every quarterly review.

- A KPI that has not moved a decision in two review cycles is removed.
- A feature whose KPI contribution is flat or negative for <!-- N --> cycles is a pruning candidate.
- <!-- project-specific sunset condition -->
