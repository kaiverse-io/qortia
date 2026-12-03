---
name: product-discovery
description: "Product-first discovery, ICP/persona identification, Working Backwards PR/FAQ, and assumption logging in OUTCOMES.md and docs/explanation/customers.md. Use before scoping or building a new user-facing feature, product, or pivot."
metadata:
  owner: "project"
  last_reviewed: "2026-12-03"
  state: "proposed"
---

# Product-First Discovery & Customer Identification

Frame every feature or project around **who the customer is**, **what measurable outcome changes for them**, and **which assumption is being tested** before writing implementation code. Never fabricate `observed` claims — mark untested bets `hypothesis` or `unknown` per `CONSTITUTION.md`.

## Source Files

- `OUTCOMES.md` — Day-0 Working Backwards summary, ICP & personas, North Star, HEART KPIs, pre-committed guardrail counter-metrics, and sunset triggers.
- `docs/explanation/customers.md` — Extended ICP definition, persona table (pain, success signal, dealbreakers), evidence-tagged discovery/assumption log, and dated evolution log.

## Steps

1. **Identify the target persona (never build for "everyone"):**
   - Name the exact persona in `OUTCOMES.md` / `docs/explanation/customers.md` and state what happens right before they need this capability (the trigger event) and who is **non-ICP** (deliberately out of scope).
2. **Write the Working Backwards outcome first:**
   - Draft or update the 1-paragraph launch/value claim: what the user can do after shipping that they could not do before, and why it is worth adopting or paying for.
3. **Define KPI + Counter-Metric before coding:**
   - Map the change to a HEART KPI in `OUTCOMES.md` (with baseline, target, and persona column) paired with at least 1 guardrail counter-metric (latency, cost, churn, or safety floor) that blocks release if breached.
4. **Log assumptions with evidence tags:**
   - Record every unverified belief in `## Discovery & Assumption Log` tagged `hypothesis` or `unknown`, with the exact test or signal (`just verify`, user session, eval, or usage trace) that will promote it to `observed` or mark it invalidated.
5. **Promote status & close the loop after shipping:**
   - Once slots contain real values (no template `<!-- ... -->` placeholders), set `status: active` in `OUTCOMES.md` and `docs/explanation/customers.md` so CI enforces them.
   - Update the dated `## Evolution Log` when evidence shifts the ICP, and run `/docs-drafter` (if enabled) so customer FAQs reflect verified shipped behavior only.

## Done When

- Target persona, non-ICP boundary, HEART KPI, guardrail counter-metric, and testable assumptions are recorded before implementation begins.
- No `hypothesis` item is presented as `observed` fact.
