# Layer 1: headless runtime/sandbox image (no host mounts, no IDE cockpit).
# Reused by CI, cloud agent sandboxes, and Layer 2 (.devcontainer).
FROM python:3.12-slim-bookworm AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.7.12 /uv /uvx /usr/local/bin/

ARG JUST_VERSION=1.56.0
ARG GITLEAKS_VERSION=8.21.2
ARG OPENGREP_VERSION=1.26.0
ARG LYCHEE_VERSION=0.24.2

RUN set -eux; \
    arch="$(uname -m)"; \
    case "$arch" in \
      x86_64) ga=x64; oa=opengrep_manylinux_x86; la=x86_64; ja=x86_64 ;; \
      aarch64|arm64) ga=arm64; oa=opengrep_manylinux_aarch64; la=aarch64; ja=aarch64 ;; \
      *) echo "unsupported arch: $arch" >&2; exit 1 ;; \
    esac; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/casey/just/releases/download/${JUST_VERSION}/just-${JUST_VERSION}-${ja}-unknown-linux-musl.tar.gz" \
      | tar -xz -C /usr/local/bin just; \
    curl -fsSL --retry 5 --retry-all-errors \
      "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_${ga}.tar.gz" \
      | tar -xz -C /usr/local/bin gitleaks; \
    curl -fsSL --retry 5 --retry-all-errors \
      "https://github.com/opengrep/opengrep/releases/download/v${OPENGREP_VERSION}/${oa}" \
      -o /usr/local/bin/opengrep && chmod 0755 /usr/local/bin/opengrep; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors \
      "https://github.com/lycheeverse/lychee/releases/download/lychee-v${LYCHEE_VERSION}/lychee-${la}-unknown-linux-gnu.tar.gz" \
      | tar -xz -C "$tmp"; \
    install -m 0755 "$(find "$tmp" -type f -name lychee | head -1)" /usr/local/bin/lychee; \
    rm -rf "$tmp"

WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN if [ -f uv.lock ]; then uv sync --locked --no-install-project; fi

# Layer 2: human devcontainer (vscode user, IDE features, host mounts, cockpit tools).
FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm AS devcontainer

# The base image bakes in Node/Yarn with a stale keyring at /etc/apt/sources.list.d/yarn.list.
# See .agents/memory/devcontainer-yarn-apt-key-drift.md.
RUN rm -f /etc/apt/sources.list.d/yarn.list

COPY --from=runtime /usr/local/bin/just /usr/local/bin/gitleaks /usr/local/bin/opengrep /usr/local/bin/lychee /usr/local/bin/
