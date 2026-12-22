#!/usr/bin/env bash
# Minimal idempotent devcontainer setup. Toolchain binaries are baked into Dockerfile.
set -euo pipefail

# legacy-memory-link:start
(
  MEM_LINK="$HOME/.claude/projects/${PWD//\//-}/memory"
  if [ -d "$PWD/.agents/memory" ] && [ -L "$MEM_LINK" ] \
    && [ "$(readlink -f "$MEM_LINK")" = "$(readlink -f "$PWD/.agents/memory")" ]; then
    rm -f "$MEM_LINK"
    echo "→ removed the legacy memory symlink $MEM_LINK"
    echo "[warn] review .agents/memory/ for personal notes Claude wrote through that link before you push — it is git-tracked."
  fi
) || echo "[warn] could not check for the legacy agent-memory symlink; look at ~/.claude/projects/ for a memory link into .agents/memory/ and remove it."
# legacy-memory-link:end

if [ -f pyproject.toml ]; then
  uv sync
fi

if [ -f .pre-commit-config.yaml ]; then
  pre-commit install --install-hooks 2>/dev/null || pre-commit install
fi

echo "✓ Devcontainer ready. Run 'just ci' to verify."
