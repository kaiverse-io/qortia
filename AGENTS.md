---
kind: agent-context
status: active
last_reviewed: "2026-12-07"
---

# Qortia — Agent Context

> Canonical context (`CLAUDE.md` imports `@AGENTS.md`; Codex reads directly). Keep <=120 lines.

Portable memory layer for AI agents (standalone FastAPI + Postgres/pgvector).

> **Doc authority:** [`ARCHITECTURE.md`](ARCHITECTURE.md) and [`docs/index.md`](docs/index.md) describe current behavior; [`docs/archive/extraction/`](docs/archive/extraction/) is historical only ([ADR-001](docs/decisions/adrs/adr-001-standalone-extraction.md)).

## Hard rules & invariants

- Enforce [CONSTITUTION.md](CONSTITUTION.md) (evidence hierarchy, blind review, safety veto, truthful bargaining).
- [OUTCOMES.md](OUTCOMES.md) & `docs/explanation/customers.md` define target users, KPIs, and `just verify` checks (`docs/how-to/review-agent-changes.md`).
<!-- ── PROJECT INVARIANTS SLOT ────────────────────────────────────────────── -->
- Tenant-scoped DB access goes through `qortia.db.tenant_transaction` (RLS GUCs).
- Auth is API-key + `X-Agent-Id` — no JWT, no Vault, no host IDP in this repo.
- Embeddings go through `qortia.embeddings` only; run `qortia-worker` / `just worker` alongside the API (`docs/how-to/embeddings.md`). Model/dim via `QORTIA_EMBEDDING_MODEL` / `QORTIA_EMBEDDING_DIMENSION` (`bge-m3` / `1024`).
- `ARCHITECTURE.md` wins over archived extraction docs on conflict.
- New significant decisions → MADR under `docs/decisions/adrs/` (never append to the archive ADR dump).
<!-- ─────────────────────────────────────────────────────────────────────── -->

## Rule-to-enforcer map

| Rule | Enforced by |
|---|---|
| Architecture layers, `_private` boundaries, vendor-free `core/` (even `TYPE_CHECKING`) | `importlinter:layered-architecture`, `importlinter:pure-core-no-vendor-sdks`, `just:ci-arch` |
| Anti-slop: real assertions, <=8% prose comments, no stray `.md`, rationale on suppressions | `script:scripts/check_anti_slop.py`, `opengrep:agent-no-bare-noqa`, `opengrep:agent-no-bare-type-ignore` |
| Prompts >=200 chars stored in `prompts/` (12FA F2) | `opengrep:no-inline-prompt-literals` |
| Conventional Commits, zero `Co-authored-by` trailers, no direct `main` push, no `--no-verify` | `just:_ci-commits`, `script:scripts/check-no-push-main.sh`, `script:scripts/workflow_guard.py`, `opengrep:agent-no-skip-verify` |
| Feature map, doc-to-code truthfulness & formal `sync_commit` freshness | `just:_ci-feature-map`, `script:scripts/check_doc_truth.py`, `script:scripts/check_formal_models.py` |
| Coverage floor & workflow gate parity | `just:_ci-gate-integrity` |
| Significant architectural trade-offs recorded in `docs/decisions/adrs/` before code | [judgment] |

## Workflow & memory

- **Inner loop**: `just test-fast <paths>` + `uv run ruff check <paths>` + `just preflight` (<1s local static gate).
- **Pre-handoff**: `just verify` (or `just ci-remote` on cloud runners). Create PRs via `gh pr create --body-file` matching `.github/PULL_REQUEST_TEMPLATE.md` (`## Summary`, `## Customer & Outcome`, `## Verification & Safety`); never claim done on red/cancelled CI.
- `.agents/memory/` is git-tracked and **public** (`just:_ci-memory`): project lessons only (`MEMORY.md` index; never personal context or secrets). Log friction to `.agents/memory/papercuts.md` for `/dev-coach` to encode into deterministic checks.

<!-- cockpit-section:start (kept in sync with chassis's own root AGENTS.md — see justfile ci-lint) -->
## AI-usage cockpit & coaching

- Detail: [docs/explanation/harness-and-cockpit.md](docs/explanation/harness-and-cockpit.md). Harness sandboxes require human trust; CI + git remain the floor.
- `just metrics` / `just monitor` run inside devcontainers; the session-start hook reports whether `graphify` and `ctx` are present.
- Run `/dev-coach` periodically (or after corrections) to promote `.agents/memory/papercuts.md` lessons into deterministic checks first and `AGENTS.md` last.
<!-- cockpit-section:end -->
