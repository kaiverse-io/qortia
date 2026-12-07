#!/usr/bin/env bash
# post-create.sh — runs once after the devcontainer is created.
# Installs the full toolchain defined in the chassis spec (Layer 1).
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

# ── Fix root-owned named-volume mounts ────────────────────────────────────────
# Docker creates a brand-new named volume's mount point as root:root before this
# script's remoteUser (vscode) ever runs, which breaks every cache-writing step
# below (uv sync, pip install --user, pre-commit install) with PermissionError.
# ~/.cache is purely container-local (not one of the host bind mounts in
# devcontainer.json), so a full chown is safe.
sudo chown -R vscode:vscode "$HOME/.cache" 2>/dev/null || true

# ── Docker-outside-of-docker socket permission fix (no-op unless enabled) ─────
# If the project was stamped with enable_docker_outside_of_docker (default: true),
# devcontainer.json carries the docker-outside-of-docker feature + docker.sock
# mount, and the socket's host-side ownership/GID frequently does
# not match this container's pre-baked `docker` group (root:root inside a Docker
# Desktop/OrbStack VM, or behind a socket proxy, is common) — the feature adds
# vscode to a `docker` group at a GID that may not be the one the runtime-mounted
# socket actually has, since the mount only attaches after the feature installs.
# Group-matching across hosts is fragile; chmod is not. Guarded on the socket
# existing, so this is a safe no-op for every project that hasn't opted in.
if [ -S /var/run/docker.sock ]; then
  sudo chmod 666 /var/run/docker.sock 2>/dev/null \
    || echo "[warn] could not chmod /var/run/docker.sock — docker-outside-of-docker may not work this session"
fi

# ── uv (Python package/venv manager) ─────────────────────────────────────────
# Pinned to a specific release's prebuilt binary + per-asset SHA-256 verification,
# rather than piping the unpinned https://astral.sh/uv/install.sh through sh — this
# template runs unattended in other people's containers, so it fetches a known
# artifact and checks it, the same standard ctx and just already hold below.
# renovate: datasource=github-releases depName=astral-sh/uv extractVersion=^(?<version>.*)$
UV_VERSION="0.12.3"
if ! command -v uv >/dev/null 2>&1; then
  echo "→ Installing uv v${UV_VERSION} …"
  mkdir -p "$HOME/.local/bin"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)              UV_ASSET="uv-x86_64-unknown-linux-gnu.tar.gz" ;;
    Linux-aarch64|Linux-arm64) UV_ASSET="uv-aarch64-unknown-linux-gnu.tar.gz" ;;
    Darwin-arm64)              UV_ASSET="uv-aarch64-apple-darwin.tar.gz" ;;
    Darwin-x86_64)             UV_ASSET="uv-x86_64-apple-darwin.tar.gz" ;;
    *)                         UV_ASSET="" ;;
  esac
  if [ -n "$UV_ASSET" ]; then
    UV_TMP=$(mktemp -d)
    UV_BASE="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}"
    UV_OK=""
    if curl --proto '=https' --tlsv1.2 -fsSL "$UV_BASE/$UV_ASSET" -o "$UV_TMP/uv.tar.gz" \
       && curl --proto '=https' --tlsv1.2 -fsSL "$UV_BASE/$UV_ASSET.sha256" -o "$UV_TMP/uv.tar.gz.sha256"; then
      UV_WANT=$(awk '{print $1}' "$UV_TMP/uv.tar.gz.sha256")
      UV_GOT=$(sha256sum "$UV_TMP/uv.tar.gz" | awk '{print $1}')
      [ -n "$UV_WANT" ] && [ "$UV_WANT" = "$UV_GOT" ] && UV_OK=1
    fi
    if [ -n "$UV_OK" ]; then
      tar -xzf "$UV_TMP/uv.tar.gz" -C "$UV_TMP" \
        && find "$UV_TMP" -type f -name uv -exec mv {} "$HOME/.local/bin/uv" \; \
        && chmod +x "$HOME/.local/bin/uv"
    else
      echo "[warn] uv download/checksum failed — install manually from https://github.com/astral-sh/uv/releases"
    fi
    rm -rf "$UV_TMP"
  else
    echo "[warn] no prebuilt uv asset for $(uname -s)-$(uname -m) — install manually from https://github.com/astral-sh/uv/releases"
  fi
  export PATH="$HOME/.local/bin:$PATH"
fi

# ── just (task runner) ────────────────────────────────────────────────────────
# Pinned to a specific release's prebuilt binary + SHA256SUMS verification — mirrors
# chassis's own root CI (.github/workflows/ci.yml), which avoids the unpinned
# just.systems/install.sh for the same reason: that host has intermittently 403'd a
# container build, and a template installing unattended shouldn't run "latest" either.
# renovate: datasource=github-releases depName=casey/just extractVersion=^(?<version>.*)$
JUST_VERSION="1.56.0"
if ! command -v just >/dev/null 2>&1; then
  echo "→ Installing just v${JUST_VERSION} …"
  mkdir -p "$HOME/.local/bin"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)              JUST_ASSET="just-${JUST_VERSION}-x86_64-unknown-linux-musl.tar.gz" ;;
    Linux-aarch64|Linux-arm64) JUST_ASSET="just-${JUST_VERSION}-aarch64-unknown-linux-musl.tar.gz" ;;
    Darwin-arm64)              JUST_ASSET="just-${JUST_VERSION}-aarch64-apple-darwin.tar.gz" ;;
    Darwin-x86_64)             JUST_ASSET="just-${JUST_VERSION}-x86_64-apple-darwin.tar.gz" ;;
    *)                         JUST_ASSET="" ;;
  esac
  if [ -n "$JUST_ASSET" ]; then
    JUST_TMP=$(mktemp -d)
    JUST_BASE="https://github.com/casey/just/releases/download/${JUST_VERSION}"
    JUST_OK=""
    if curl --proto '=https' --tlsv1.2 -fsSL "$JUST_BASE/$JUST_ASSET" -o "$JUST_TMP/just.tar.gz" \
       && curl --proto '=https' --tlsv1.2 -fsSL "$JUST_BASE/SHA256SUMS" -o "$JUST_TMP/SHA256SUMS"; then
      JUST_WANT=$(grep " ${JUST_ASSET}\$" "$JUST_TMP/SHA256SUMS" | awk '{print $1}')
      JUST_GOT=$(sha256sum "$JUST_TMP/just.tar.gz" | awk '{print $1}')
      [ -n "$JUST_WANT" ] && [ "$JUST_WANT" = "$JUST_GOT" ] && JUST_OK=1
    fi
    if [ -n "$JUST_OK" ]; then
      tar -xzf "$JUST_TMP/just.tar.gz" -C "$HOME/.local/bin" just
    else
      echo "[warn] just download/checksum failed — install manually from https://github.com/casey/just/releases"
    fi
    rm -rf "$JUST_TMP"
  else
    echo "[warn] no prebuilt just asset for $(uname -s)-$(uname -m) — install manually from https://github.com/casey/just/releases"
  fi
fi

# ── pre-commit ────────────────────────────────────────────────────────────────
# renovate: datasource=pypi depName=pre-commit
PRE_COMMIT_VERSION="4.7.0"
if ! command -v pre-commit >/dev/null 2>&1; then
  echo "→ Installing pre-commit v${PRE_COMMIT_VERSION} …"
  pip install "pre-commit==${PRE_COMMIT_VERSION}" --quiet --user
fi

# ── gitleaks (secret scanning) ────────────────────────────────────────────────
if ! command -v gitleaks >/dev/null 2>&1; then
  echo "→ Installing gitleaks …"
  # renovate: datasource=github-releases depName=gitleaks/gitleaks extractVersion=^v(?<version>.*)$
  GITLEAKS_VERSION="8.21.2"
  ARCH=$(uname -m)
  case "$ARCH" in arm64|aarch64) GA="arm64" ;; x86_64) GA="x64" ;; *) GA="" ;; esac
  if [ -n "$GA" ]; then
    TMP=$(mktemp -d)
    GL_ASSET="gitleaks_${GITLEAKS_VERSION}_linux_${GA}.tar.gz"
    GL_BASE="https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}"
    if curl --proto '=https' --tlsv1.2 -fsSL "$GL_BASE/$GL_ASSET" -o "$TMP/gl.tar.gz" \
       && curl --proto '=https' --tlsv1.2 -fsSL "$GL_BASE/gitleaks_${GITLEAKS_VERSION}_checksums.txt" -o "$TMP/sums" \
       && [ "$(grep " ${GL_ASSET}\$" "$TMP/sums" | awk '{print $1}')" = "$(sha256sum "$TMP/gl.tar.gz" | awk '{print $1}')" ]; then
      tar -xzf "$TMP/gl.tar.gz" -C "$TMP" gitleaks && mv "$TMP/gitleaks" "$HOME/.local/bin/gitleaks"
    else
      echo "[warn] gitleaks download/checksum failed — install manually from https://github.com/gitleaks/gitleaks/releases"
    fi
    rm -rf "$TMP"
  else
    echo "[warn] no prebuilt gitleaks asset for $ARCH — install manually from https://github.com/gitleaks/gitleaks/releases"
  fi
fi

# ── opengrep (semantic lint / self-weakening rules) ───────────────────────────
if ! command -v opengrep >/dev/null 2>&1; then
  echo "→ Installing opengrep …"
  # renovate: datasource=github-releases depName=opengrep/opengrep extractVersion=^v(?<version>.*)$
  OPENGREP_VERSION="1.26.0"
  ARCH=$(uname -m)
  case "$ARCH" in
    arm64|aarch64) OG_ASSET="opengrep_manylinux_aarch64"; OG_SHA="3042a3b1aa98fa93407b9d66a45ab1f179b5b367e76965f56afdbd2c038fb1fa" ;;
    x86_64)        OG_ASSET="opengrep_manylinux_x86";     OG_SHA="40c21299eeddabf743b856daa843d24f9d4a027130671cd45b3b21776fd9ab26" ;;
    *)             OG_ASSET=""; OG_SHA="" ;;
  esac
  if [ -n "$OG_ASSET" ]; then
    OG_TMP=$(mktemp -d)
    if curl --proto '=https' --tlsv1.2 -fsSL \
         "https://github.com/opengrep/opengrep/releases/download/v${OPENGREP_VERSION}/${OG_ASSET}" \
         -o "$OG_TMP/opengrep" \
       && [ "$(sha256sum "$OG_TMP/opengrep" | awk '{print $1}')" = "$OG_SHA" ]; then
      chmod +x "$OG_TMP/opengrep" && mv "$OG_TMP/opengrep" "$HOME/.local/bin/opengrep"
    else
      echo "[warn] opengrep download/checksum failed — install manually from https://github.com/opengrep/opengrep/releases"
    fi
    rm -rf "$OG_TMP"
  else
    echo "[warn] no prebuilt opengrep asset for $ARCH — install manually from https://github.com/opengrep/opengrep/releases"
  fi
fi

# ── lychee (Markdown link check — `just ci-docs`) ─────────────────────────────
if ! command -v lychee >/dev/null 2>&1; then
  echo "→ Installing lychee …"
  # renovate: datasource=github-releases depName=lycheeverse/lychee extractVersion=^lychee-v(?<version>.*)$
  LYCHEE_VERSION="0.24.2"
  ARCH=$(uname -m)
  case "$ARCH" in arm64|aarch64) LA="aarch64" ;; x86_64) LA="x86_64" ;; *) LA="" ;; esac
  if [ -n "$LA" ]; then
    TMP=$(mktemp -d)
    LY_ASSET="lychee-${LA}-unknown-linux-gnu.tar.gz"
    LY_BASE="https://github.com/lycheeverse/lychee/releases/download/lychee-v${LYCHEE_VERSION}"
    if curl --proto '=https' --tlsv1.2 -fsSL "$LY_BASE/$LY_ASSET" -o "$TMP/lychee.tar.gz" \
       && curl --proto '=https' --tlsv1.2 -fsSL "$LY_BASE/$LY_ASSET.sha256" -o "$TMP/lychee.sha256" \
       && [ "$(awk '{print $1}' "$TMP/lychee.sha256")" = "$(sha256sum "$TMP/lychee.tar.gz" | awk '{print $1}')" ]; then
      tar -xzf "$TMP/lychee.tar.gz" -C "$TMP" \
        && mv "$(find "$TMP" -type f -name lychee | head -1)" "$HOME/.local/bin/lychee" \
        && chmod +x "$HOME/.local/bin/lychee"
    else
      echo "[warn] lychee download/checksum failed — install manually from https://github.com/lycheeverse/lychee/releases"
    fi
    rm -rf "$TMP"
  else
    echo "[warn] no prebuilt lychee asset for $ARCH — install manually from https://github.com/lycheeverse/lychee/releases"
  fi
fi

# ── Claude Code CLI ────────────────────────────────────────────────────────────
# renovate: datasource=npm depName=@anthropic-ai/claude-code
CLAUDE_CODE_VERSION="2.1.337"
if ! command -v claude >/dev/null 2>&1; then
  echo "→ Installing Claude Code CLI v${CLAUDE_CODE_VERSION} …"
  npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" --silent 2>/dev/null \
    || echo "[warn] claude-code install failed (needs npm) — install manually: npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"
fi

# ── codeburn (AI usage cost/burn cockpit — bucket C) ──────────────────────────
# Local-first: reads Claude Code's own session JSONL, no OTEL required.
# Pinned — a template installing unattended in other people's containers doesn't run "latest".
# renovate: datasource=npm depName=codeburn
CODEBURN_VERSION="0.9.15"
if ! command -v codeburn >/dev/null 2>&1; then
  echo "→ Installing codeburn v${CODEBURN_VERSION} …"
  npm install -g "codeburn@${CODEBURN_VERSION}" --silent 2>/dev/null \
    || echo "[warn] codeburn install failed (needs npm) — install manually: npm install -g codeburn@${CODEBURN_VERSION}"
fi

# ── abtop (live session monitor — bucket C) ───────────────────────────────────
# renovate: datasource=github-releases depName=graykode/abtop extractVersion=^v(?<version>.*)$
ABTOP_VERSION="0.5.3"
if ! command -v abtop >/dev/null 2>&1; then
  echo "→ Installing abtop v${ABTOP_VERSION} …"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)              AB_ASSET="abtop-x86_64-unknown-linux-gnu.tar.xz" ;;
    Linux-aarch64|Linux-arm64) AB_ASSET="abtop-aarch64-unknown-linux-gnu.tar.xz" ;;
    Darwin-arm64)              AB_ASSET="abtop-aarch64-apple-darwin.tar.xz" ;;
    Darwin-x86_64)             AB_ASSET="abtop-x86_64-apple-darwin.tar.xz" ;;
    *)                         AB_ASSET="" ;;
  esac
  if [ -n "$AB_ASSET" ]; then
    AB_TMP=$(mktemp -d)
    AB_BASE="https://github.com/graykode/abtop/releases/download/v${ABTOP_VERSION}"
    if curl --proto '=https' --tlsv1.2 -fsSL "$AB_BASE/$AB_ASSET" -o "$AB_TMP/abtop.tar.xz" \
       && curl --proto '=https' --tlsv1.2 -fsSL "$AB_BASE/$AB_ASSET.sha256" -o "$AB_TMP/abtop.sha256" \
       && [ "$(awk '{print $1}' "$AB_TMP/abtop.sha256")" = "$(sha256sum "$AB_TMP/abtop.tar.xz" | awk '{print $1}')" ]; then
      tar -xJf "$AB_TMP/abtop.tar.xz" -C "$AB_TMP" \
        && find "$AB_TMP" -type f -name abtop -exec mv {} "$HOME/.local/bin/abtop" \; \
        && chmod +x "$HOME/.local/bin/abtop"
    else
      echo "[warn] abtop download/checksum failed — install manually from https://github.com/graykode/abtop/releases"
    fi
    rm -rf "$AB_TMP"
  fi
fi

# ── AI Engineer Coach (VS Code dashboard — anti-patterns, practice score) ─────
# https://github.com/microsoft/ai-engineering-coach (MIT). Opt-in (install_ai_coach in
# copier.yml, default false) and off by default for two reasons: it publishes no release,
# so this is a git clone + `npm ci` + build of upstream source (a supply-chain surface a
# template shouldn't run unattended in strangers' containers), and its harness docs cover
# GitHub Copilot — Claude Code session-log support is unconfirmed. When enabled, the clone
# is pinned to a specific commit. Chassis's own repo has no .copier-answers.yml, so the
# grep is false here and the block stays off for chassis too.
AEC_COMMIT="81d8eb2d76ef7f538f9c23ef0d950c1985e3270e"
if grep -q '^install_ai_coach: true' .copier-answers.yml 2>/dev/null \
   && command -v code >/dev/null 2>&1 \
   && ! code --list-extensions 2>/dev/null | grep -qi "ai-engineer-coach"; then
  echo "→ Building AI Engineer Coach @ ${AEC_COMMIT:0:12} (clone + npm ci + package — this takes a minute) …"
  AEC_DIR="$HOME/.local/share/ai-engineering-coach"
  if [ ! -d "$AEC_DIR" ]; then
    git clone --filter=blob:none https://github.com/microsoft/ai-engineering-coach.git "$AEC_DIR" 2>/dev/null \
      && git -C "$AEC_DIR" checkout "$AEC_COMMIT" 2>/dev/null
  fi
  if [ -d "$AEC_DIR" ]; then
    (
      cd "$AEC_DIR"
      npm ci --silent && npm run package --silent
      VSIX=$(find . -maxdepth 1 -name "*.vsix" | head -n1)
      if [ -n "$VSIX" ]; then
        code --install-extension "$VSIX"
        echo "✓ AI Engineer Coach installed — open via Cmd/Ctrl+Shift+P → 'AI Engineer Coach: Open Dashboard'"
      else
        echo "[warn] AI Engineer Coach build produced no .vsix — install manually, see https://github.com/microsoft/ai-engineering-coach"
      fi
    ) || echo "[warn] AI Engineer Coach build failed — install manually, see https://github.com/microsoft/ai-engineering-coach"
  fi
fi

# ── graphify (AI-powered knowledge graph — bucket C) ──────────────────────────
# https://github.com/Graphify-Labs/graphify. Local-first tree-sitter parsing + assistant-
# driven semantic extraction into graph.json/graph.html/GRAPH_REPORT.md. Installs as a uv
# tool + multi-assistant skill (`/graphify` in Claude Code and 15+ other assistants).
# The PyPI distribution is `graphifyy` (double-y — the project's own name); the CLI it
# installs is `graphify`. Pinned.
# renovate: datasource=pypi depName=graphifyy
GRAPHIFY_VERSION="0.9.14"
if command -v uv >/dev/null 2>&1 && ! command -v graphify >/dev/null 2>&1; then
  echo "→ Installing graphify v${GRAPHIFY_VERSION} …"
  uv tool install "graphifyy==${GRAPHIFY_VERSION}" --quiet 2>/dev/null \
    && graphify install >/dev/null 2>&1 \
    || echo "[warn] graphify install failed — install manually: uv tool install graphifyy==${GRAPHIFY_VERSION} && graphify install"
fi

# ── ctx (cross-session agent history search — bucket C) ───────────────────────
# https://github.com/ctxrs/ctx. Indexes local coding-agent session history into SQLite;
# `ctx search "…"` retrieves prior decisions/failed attempts across sessions instead of
# repeating work. Pinned to a specific release's prebuilt binary + SHA-256 verification,
# rather than piping the unpinned https://ctx.rs/install script through sh — this template
# runs unattended in other people's containers, so it fetches a known artifact and checks
# it. ctx is young and releases fast (multiple a week); bump CTX_VERSION deliberately.
# renovate: datasource=github-releases depName=ctxrs/ctx extractVersion=^v(?<version>.*)$
CTX_VERSION="0.24.0"
if ! command -v ctx >/dev/null 2>&1; then
  echo "→ Installing ctx v${CTX_VERSION} …"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)             CTX_ASSET="ctx-linux-x64" ;;
    Linux-aarch64|Linux-arm64) CTX_ASSET="ctx-linux-aarch64" ;;
    Darwin-arm64)             CTX_ASSET="ctx-macos-arm64" ;;
    Darwin-x86_64)            CTX_ASSET="ctx-macos-x64" ;;
    *)                        CTX_ASSET="" ;;
  esac
  if [ -n "$CTX_ASSET" ]; then
    CTX_TMP=$(mktemp -d)
    CTX_BASE="https://github.com/ctxrs/ctx/releases/download/v${CTX_VERSION}"
    CTX_OK=""
    if curl --proto '=https' --tlsv1.2 -fsSL "$CTX_BASE/$CTX_ASSET" -o "$CTX_TMP/ctx" \
       && curl --proto '=https' --tlsv1.2 -fsSL "$CTX_BASE/SHA256SUMS" -o "$CTX_TMP/SHA256SUMS"; then
      CTX_WANT=$(grep " ${CTX_ASSET}\$" "$CTX_TMP/SHA256SUMS" | awk '{print $1}')
      CTX_GOT=$(sha256sum "$CTX_TMP/ctx" | awk '{print $1}')
      [ -n "$CTX_WANT" ] && [ "$CTX_WANT" = "$CTX_GOT" ] && CTX_OK=1
    fi
    if [ -n "$CTX_OK" ]; then
      chmod +x "$CTX_TMP/ctx" && mv "$CTX_TMP/ctx" "$HOME/.local/bin/ctx"
    else
      echo "[warn] ctx download/checksum failed — install manually from https://github.com/ctxrs/ctx/releases"
    fi
    rm -rf "$CTX_TMP"
  else
    echo "[warn] no prebuilt ctx asset for $(uname -s)-$(uname -m) — install manually from https://github.com/ctxrs/ctx/releases"
  fi
fi
if command -v ctx >/dev/null 2>&1; then
  ctx setup >/dev/null 2>&1 || true
fi

# ── Agent memory ──────────────────────────────────────────────────────────────
# Deliberately NOT linked into ~/.claude/projects/<slug>/memory. Claude Code writes
# personal context there (preferences, budgets, decisions about the operator's own work);
# linking it to the git-tracked .agents/memory/ would commit it, and in a public project
# publish it. .agents/memory/ is for project lessons an agent writes on purpose.
# See AGENTS.md "Agent-memory convention".
#
# Earlier versions of this template did link it. Remove that link (the symlink only, never the
# directory behind it) so a project stamped before this change stops committing private notes.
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

# ── Project setup ─────────────────────────────────────────────────────────────
if [ -f pyproject.toml ]; then
  echo "→ uv sync …"
  uv sync
fi

if [ -f .pre-commit-config.yaml ]; then
  echo "→ pre-commit install …"
  pre-commit install --install-hooks 2>/dev/null || pre-commit install
fi

echo ""
echo "✓ Devcontainer ready. Run 'just ci' to verify."
