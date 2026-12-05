---
kind: agent-context
status: active
last_reviewed: <!-- update when reviewing -->
---

# Qortia — Agent Context

> **Canonical agent context** (AGENTS.md open standard — Linux Foundation AAIF).
> `CLAUDE.md` imports this file (`@AGENTS.md`), and Codex reads it directly. Update here only.

Portable memory layer for AI agents (standalone FastAPI + Postgres/pgvector).

> **Doc authority:** [`ARCHITECTURE.md`](ARCHITECTURE.md) and
> [`docs/index.md`](docs/index.md) describe current behavior.
> Host-platform extraction dumps live under
> [`docs/archive/extraction/`](docs/archive/extraction/) — historical only.
> See [`docs/decisions/adrs/adr-001-standalone-extraction.md`](docs/decisions/adrs/adr-001-standalone-extraction.md).

## Project structure

```
ARCHITECTURE.md                  — component docs; just ci-arch enforces coverage (see below)
CONSTITUTION.md                  — non-negotiable operating invariants (CODEOWNERS-protected)
OUTCOMES.md                      — what success means: North Star, KPIs, guardrail counter-metrics (source of truth for `just verify`)
src/qortia/   — application source (see import contracts in .importlinter)
tests/                           — pytest suite; tests/boundary/ = behaviour contracts that survive a rewrite (slot)
prompts/                         — versioned prompt artifacts (never inline — see prompts/README.md)
evals/                           — dev-agent evals: skill ablation gate, pass^k, cost per pass (`just eval-gate`; see evals/README.md)
docs/tutorials/                  — learning-oriented guides
docs/how-to/                     — task-oriented recipes (review-agent-changes.md: who reviews agent PRs)
docs/feature-map.md              — feature → entry point → code → tests; start here to find where to change
docs/reference/                  — API / config reference
docs/explanation/                — concepts, theory, and customers.md (ICP & discovery log)
docs/decisions/adrs/             — MADR decision records
.opengrep/rules/                 — custom semantic lint rules (self-weakening + prompts-as-code + project)
.agents/skills/                  — reusable agent skills (SKILL.md open standard; .claude/skills/ symlinks here)
.mcp.json                        — the only MCP servers agents may use here; reviewed (CODEOWNERS)
.agents/memory/                  — project lessons agents write on purpose; git-tracked, so public if the repo is
```

## Hard rules

- Enforce [CONSTITUTION.md](CONSTITUTION.md) (evidence hierarchy, blind review, safety veto, truthful bargaining).
<!-- ── PROJECT INVARIANTS SLOT ────────────────────────────────────────────── -->
- Tenant-scoped DB access goes through `qortia.db.tenant_transaction` (RLS GUCs).
- Auth is API-key + `X-Agent-Id` — no JWT, no Vault, no host IDP in this repo.
- Embeddings go through `qortia.embeddings` only; run `qortia-worker` / `just worker`
  alongside the API (`docs/how-to/embeddings.md`). Model/dim via
  `QORTIA_EMBEDDING_MODEL` / `QORTIA_EMBEDDING_DIMENSION` (defaults `bge-m3` / `1024`).
- `ARCHITECTURE.md` wins over archived extraction docs on conflict.
- New significant decisions → MADR under `docs/decisions/adrs/` (never append to the archive ADR dump).
<!-- ─────────────────────────────────────────────────────────────────────── -->

## How to work here

- **Inner loop** during iteration: `just test-fast <paths>` (or `uv run pytest <paths>`) — skips
  the whole-package coverage floor so targeted single-file runs pass fast — plus
  `uv run ruff check <paths>` on changed files.
- **Pre-handoff gate**: run `just verify` before saying a task is done. It runs `just ci`
  (identical to CI: lint, type-check, import boundaries, shell lint, file-size and gate-integrity
  checks, `just ci-test` with `--cov-fail-under`, docs links, architecture coverage — don't invent
  a second linter run) plus this project's end-to-end checks from [OUTCOMES.md](OUTCOMES.md) (KPIs
  and guardrail counter-metrics; fill its slots on day 0 and run `/product-discovery` before
  building new user-facing features). Never claim done without `just verify` green on `HEAD`; if
  this environment cannot run it, state so explicitly in the handoff (a green CI run for the exact
  `HEAD` commit covers `just ci`, not `verify`'s project-specific extensions).
- `just clean` to clear `.pytest_cache`, `.ruff_cache`, `.mypy_cache`, `.coverage*`, and build
  artifacts. In containers, `/tmp` is often RAM-backed `tmpfs`: keep large scratch files out of
  `/tmp` (or delete them in test/module teardown); `tmp_path_retention_policy = "failed"` keeps
  only the last failed test's temp dir.
- `just fmt` to auto-format (ruff format + ruff check --fix).
- `just sync` after changing `pyproject.toml`.
- Conventional commits enforced: `feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`.
- All significant decisions → MADR ADR in `docs/decisions/adrs/` first.
- Coverage ratchet: `fail_under` in `[tool.coverage.report]` (and matching
  `--cov-fail-under` in `just ci-test`) — only ever increase it. Initial floor is
  stamped from the Copier answer `coverage_fail_under` (per package via
  `python_package_name` as the cov target); raise both values together after measuring.

## Architecture documentation

Every top-level module or package directly under `src/qortia/` needs a
matching `## <Name>` section in `ARCHITECTURE.md`: purpose, public interface, dependencies, and
— if its internal flow isn't obvious from the name — a small ASCII/Unicode box diagram in a
plain (untagged) fenced code block. Hand-drawn, not Mermaid: a diagram you redraw in the same PR
as the code change, not a separate rendering step.

`ARCHITECTURE.md` carries two diagrams above the per-component sections: the **System
Overview** (runtime view — data/control flow, external services included) and the **Component
Diagram** (static view — one box per top-level component, an arrow wherever one imports
another; it should agree with `.importlinter`). Redraw the Component Diagram in the same PR that
adds, removes or re-wires a component.

- `just ci-arch` blocks CI if a component has no section, or no box in the Component Diagram —
  mechanical presence only.
- It does **not** verify the content still matches the code. Run `/arch-review`
  (`.agents/skills/arch-review/SKILL.md`) periodically, or after a PR that changes a documented
  component's behavior, to catch drift the coverage check can't see.
- Add the component's section and its Component Diagram box in the **same PR** that adds the
  component — don't defer it.

## Agent-memory convention

After a significant multi-step task, save reusable learnings to `.agents/memory/`. It is
git-tracked and travels with the repo, so treat it as **public**: project lessons only
(decisions, gotchas, conventions), never personal context, preferences, budgets or secrets.

Claude Code's own auto-memory (`~/.claude/projects/<project-slug>/memory/`) is separate and
private to the machine; it is not linked into the repo. It does not survive a remote or cloud
container rebuild, so write anything worth keeping to `.agents/memory/` on purpose.

When you hit friction (a command that needed a retry, a doc or skill step that was wrong, a
gotcha), append an entry to `.agents/memory/papercuts.md`: what you tried, what you expected,
what happened, a suggested fix, and the file or skill involved. Describe the project, never the
operator. `/dev-coach` reads it and clears the entries it has acted on.

One file per insight; `MEMORY.md` index (one line per entry). This prevents knowledge
loss across sessions and feeds the coaching loop (Factor 2/3 of 12-factor-agents).

<!-- cockpit-section:start (kept in sync with chassis's own root AGENTS.md — see justfile ci-lint) -->
## AI-usage cockpit & coaching

Detail: [docs/explanation/harness-and-cockpit.md](docs/explanation/harness-and-cockpit.md)
(per-harness safety config for Claude Code, Codex and goose, and the cockpit tools).

- The safety floor is CI and git, which apply to every harness. Per-harness config
  (`.claude/settings.json`, `.codex/`, goose's `GOOSE_MODE`) takes effect only after a human
  trusts the project in that harness; stamping it is necessary, never sufficient.
- `just metrics` (cost/burn by project, model, task) and `just monitor` (live context %, tokens,
  rate limits) are devcontainer tools. graphify and `ctx` exist only where installed; the
  session-start hook states which are present.
- `/dev-coach` — run periodically, or right after a corrected mistake, to turn the correction
  into a durable AGENTS.md rule. See `.agents/skills/dev-coach/SKILL.md`.

<!-- cockpit-section:end -->

## Forbidden patterns — never do these

- `git commit --no-verify` — fix the violation, never skip the gate.
- Inline prompt literals (200+ chars) — move to `prompts/` and load at runtime.
- Bare `# noqa` or `# type: ignore` without a specific code and reason.
- Hardcode secrets — use `.env` (gitignored) and `.env.example` as the template.
- Lower the coverage floor (`fail_under` or `--cov-fail-under`) — raise both together.
- `continue-on-error: true` in CI to silence a failing step.
- `pre-commit uninstall` — the hooks are the guardrails, not obstacles.
- Commit to `main` without CI green.
