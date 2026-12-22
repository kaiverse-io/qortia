---
kind: explanation
status: active
audience: developer
owner: founder
last_reviewed: "2026-12-07"
---

# Harness configuration and the AI-usage cockpit

The detail behind the short section in `AGENTS.md`. It describes per-harness adapters and cockpit
tools (installed automatically in devcontainers or via `bootstrap-global-harness.sh --with-cockpit`
on bare hosts), kept here so every session does not pay its context cost up front.

## Harness-specific configuration

This project's safety and quality floor comes from two places: universally, in CI and git
(Guardrails and Ratchet run regardless of which harness or human wrote the commit), and
per-harness, via that harness's own workspace config — which requires a human to trust this
project on their machine before it takes effect:

- **Antigravity**: `.agents/hooks.json` (`SessionStart` running `.claude/hooks/session-start-cockpit.sh --antigravity`, and `PreToolUse`, `PostToolUse`, and `Stop` hooks invoking `scripts/workflow_guard.py`, which imports `scripts/surface_router.py` on `Stop`, blocking destructive git/shell commands and host credential-store reads while logging friction to `~/.local/state/workflow-guard/friction.jsonl`).
- **Claude Code**: `.claude/settings.json` (`permissions.allow`/`deny`, `SessionStart` -> `.claude/hooks/session-start-cockpit.sh`, and `PreToolUse`/`PostToolUse`/`PostToolUseFailure`/`Stop` -> `scripts/workflow_guard.py`) — active once you accept the workspace-trust dialog.
- **Codex CLI**: `.codex/config.toml` (`approval_policy`, `sandbox_mode`) and
  `.codex/rules/default.rules` (denies `git commit --no-verify` /
  `git push --no-verify` and destructive prefixes; see that file's comment for positional-prefix
  matching limits) — active only once you mark this project trusted in Codex.
- **goose**: no project-level config file exists for goose. `GOOSE_MODE=smart_approve` is set for
  every process in the devcontainer via `.devcontainer/devcontainer.json`'s `containerEnv` — a
  session-wide posture, not a per-command allow/deny list.

None of the four is a substitute for CI. See
[chassis's docs/explanation/design.md](https://github.com/kaiverse-io/chassis/blob/main/docs/explanation/design.md#harness-neutrality-whats-guaranteed-vs-whats-harness-specific)
for the full reasoning.

## Machine-global harness unification

The single-source pattern applies at both repository and machine scope so standing rules and lean skills stay consistent across harnesses:

- **Repository level:** keep `AGENTS.md` and `.agents/skills/` canonical; point harness adapters at them (`CLAUDE.md` via `@AGENTS.md`, `.github/copilot-instructions.md` referencing `AGENTS.md`, `.claude/skills/` symlinked to `.agents/skills/`). Workspace lifecycle hooks live in `.agents/hooks.json` (Antigravity) and `.claude/settings.json` (Claude Code), calling `scripts/workflow_guard.py` (which imports `scripts/surface_router.py`). Remote CI offloading uses `just ci-remote` (`scripts/ci-remote`).
- **Machine-global level (`~/`):** keep standing operator posture and local resource policy in `~/.agents/AGENTS.md` and shared lean skills under `~/.agents/skills/`. Run `scripts/bootstrap-global-harness.sh` from a clean `chassis` checkout on any machine to sync versioned global skills and link `~/.codex/AGENTS.md`, `~/.gemini/config/GEMINI.md`, `@~/.agents/AGENTS.md` in `~/.claude/CLAUDE.md`, and per-harness `skills/` dirs; pass `scripts/bootstrap-global-harness.sh --with-cockpit` on bare hosts to also install pinned `ctx`, `codeburn`, `abtop`, and `graphify`.

## AI-usage cockpit & coaching

Every cockpit tool is a **passive observer**, **on-demand advisor**, or **loud gate** — never a
silent read-path rewriter/interceptor ([ADR-004](https://github.com/kaiverse-io/chassis/blob/main/docs/decisions/adrs/adr-004-no-silent-rewriters.md),
[ADR-002](https://github.com/kaiverse-io/chassis/blob/main/docs/decisions/adrs/adr-002-ai-usage-cockpit.md)):

- **codeburn** (`just metrics`) and **abtop** (`just monitor`) are optional host-side tools
  (`scripts/bootstrap-global-harness.sh --with-cockpit`). Both read local session data with no OTEL required. Cost note:
  `abtop`'s optional session summaries shell out to `claude --print`, making a real API call — the
  only cockpit feature that spends tokens rather than observing local files.
- **graphify** (`/graphify`, [Graphify-Labs/graphify](https://github.com/Graphify-Labs/graphify))
  — builds a queryable knowledge graph (`graphify-out/graph.json` and `GRAPH_REPORT.md`),
  installed via `uv tool install graphifyy`. Check `graphify-out/GRAPH_REPORT.md` God Nodes and
  communities before exploring unfamiliar code. Scope boundary: `graphify` derives real code
  call/import edges via AST/tree-sitter and produces `0` doc-to-code edges on Markdown prose
  (`scripts/check_doc_truth.py` verifies doc-to-code path, recipe, skill, and section claims
  deterministically instead).
- **ctx** ([ctxrs/ctx](https://github.com/ctxrs/ctx)) — indexes full local session transcripts
  across 30+ coding agents for `ctx search "…"`, installed from a pinned GitHub Release binary
  verified against `SHA256SUMS` (never an unpinned installer script). Its `~/.ctx` index is
  ephemeral across container rebuilds and self-heals via `ctx setup`.
- **OTEL telemetry:** Console OTEL exporters were removed from `.claude/settings.json` because
  raw stdout JSON every 60s polluted CLI/TUI pipes; `codeburn` and `abtop` read session logs
  directly with no OTEL required. Add an OTLP collector endpoint in `.claude/settings.json` only
  when operating a multi-user telemetry backend.
- **`ocr` (`just review-preview` / `/open-code-review-delegate`)** — SHA-256-pinned `alibaba/open-code-review` (`v1.14.17`, `Apache-2.0`) run in **delegation mode** (100% LLM-free on the OCR side) so `ocr` selects reviewable files and groups review rules while the active agent session performs semantic review with `T1` verification. Preinstalled in Layer 1 `runtime`, Layer 2 `devcontainer`, CI, and `scripts/bootstrap-global-harness.sh --with-cockpit`; see [ADR-016](https://github.com/kaiverse-io/chassis/blob/main/docs/decisions/adrs/adr-016-delegated-code-review-and-self-dogfooding.md).
- **`/dev-coach`** (`.agents/skills/dev-coach/SKILL.md`) — deterministic coaching loop running
  `collect_signals.py` over `codeburn`, machine-local `~/.local/state/workflow-guard/friction.jsonl`
  (written by `scripts/workflow_guard.py`), git-tracked `.agents/memory/papercuts.md` and memory files,
  `git log` / `gh pr list` delivery signals, and `ctx` hits. Proposes
  deterministic checks first, skill edits second, and `AGENTS.md` rules last — always asking
  before writing.

## Shared runtime layer and headless verification

Stamped repositories split `.devcontainer/Dockerfile` into two stages:

1. **Layer 1 (`runtime`):** headless `python:<version>-slim-bookworm` + pinned `uv`, `just`,
   `gitleaks`, `opengrep`, `lychee`, `ocr`, and pre-baked `/opt/venv` (`uv sync --locked --no-install-project`).
   No host mounts, no IDE cockpit. Built, scanned with Trivy (`HIGH,CRITICAL`, `exit-code: 1`),
   attested with SLSA build provenance (`actions/attest-build-provenance`), and published from `main` by
   `.github/workflows/runtime-image.yaml` (`ghcr.io/<owner>/<package>-runtime:latest` and
   `sha-<commit>`) for reuse by CI and cloud/headless agent sandboxes.
2. **Layer 2 (`devcontainer`):** `mcr.microsoft.com/devcontainers/python:1-<version>-bookworm`
   copying pinned CLI tools from `runtime`, adding `vscode`, host mounts, and `post-create.sh`.

Both environments share the same task-runner contract:

- **Inner loop:** `just test-fast <paths>` (no whole-package coverage gate),
  `uv run ruff check <paths>` on changed files, and `just preflight` (`<1s` static + anti-slop gate).
- **Pre-handoff gate:** `just verify` (runs `just ci` plus the project's end-to-end checks from
  `OUTCOMES.md`), or `just ci-remote` to execute full `just ci` on cloud GitHub Actions runners.
- **Bounded parallelism:** `tests/conftest.py` caps BLAS/OpenMP thread pools to `1` at import time
  via `os.environ.setdefault` (`OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`,
  `NUMEXPR_NUM_THREADS`) and sizes `pytest-xdist` `-n auto` workers to the container's cgroup CPU
  ceiling (overridable via `PYTEST_XDIST_AUTO_NUM_WORKERS`, falling back to
  `PYTEST_XDIST_WORKER_COUNT`).
