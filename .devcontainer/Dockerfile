# Layer 1: headless runtime/sandbox image (no host mounts, no IDE cockpit).
# Reused by CI, cloud agent sandboxes, and Layer 2 (.devcontainer).
FROM python:3.12-slim-bookworm AS runtime

ARG BUILD_GIT_SHA=""
ENV DEBIAN_FRONTEND=noninteractive \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:${PATH}" \
    BUILD_GIT_SHA="${BUILD_GIT_SHA}"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.7.12 /uv /uvx /usr/local/bin/

ARG JUST_VERSION=1.56.0
ARG GITLEAKS_VERSION=8.21.2
ARG OPENGREP_VERSION=1.26.0
ARG OPENGREP_X86_SHA256=40c21299eeddabf743b856daa843d24f9d4a027130671cd45b3b21776fd9ab26
ARG OPENGREP_ARM64_SHA256=3042a3b1aa98fa93407b9d66a45ab1f179b5b367e76965f56afdbd2c038fb1fa
ARG LYCHEE_VERSION=0.24.2

RUN set -eux; \
    arch="$(uname -m)"; \
    case "$arch" in \
      x86_64) ga=x64; oa=opengrep_manylinux_x86; osha="${OPENGREP_X86_SHA256}"; la=x86_64; ja=x86_64 ;; \
      aarch64|arm64) ga=arm64; oa=opengrep_manylinux_aarch64; osha="${OPENGREP_ARM64_SHA256}"; la=aarch64; ja=aarch64 ;; \
      *) echo "unsupported arch: $arch" >&2; exit 1 ;; \
    esac; \
    tmp="$(mktemp -d)"; \
    just_asset="just-${JUST_VERSION}-${ja}-unknown-linux-musl.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/casey/just/releases/download/${JUST_VERSION}/${just_asset}" -o "$tmp/just.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/casey/just/releases/download/${JUST_VERSION}/SHA256SUMS" -o "$tmp/just.sums"; \
    test "$(grep " ${just_asset}\$" "$tmp/just.sums" | awk '{print $1}')" = "$(sha256sum "$tmp/just.tar.gz" | awk '{print $1}')"; \
    tar -xzf "$tmp/just.tar.gz" -C /usr/local/bin just; \
    gl_asset="gitleaks_${GITLEAKS_VERSION}_linux_${ga}.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/${gl_asset}" -o "$tmp/gl.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_checksums.txt" -o "$tmp/gl.sums"; \
    test "$(grep " ${gl_asset}\$" "$tmp/gl.sums" | awk '{print $1}')" = "$(sha256sum "$tmp/gl.tar.gz" | awk '{print $1}')"; \
    tar -xzf "$tmp/gl.tar.gz" -C /usr/local/bin gitleaks; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/opengrep/opengrep/releases/download/v${OPENGREP_VERSION}/${oa}" -o /usr/local/bin/opengrep; \
    echo "${osha}  /usr/local/bin/opengrep" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/opengrep; \
    ly_asset="lychee-${la}-unknown-linux-gnu.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/lycheeverse/lychee/releases/download/lychee-v${LYCHEE_VERSION}/${ly_asset}" -o "$tmp/lychee.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/lycheeverse/lychee/releases/download/lychee-v${LYCHEE_VERSION}/${ly_asset}.sha256" -o "$tmp/lychee.sha256"; \
    test "$(awk '{print $1}' "$tmp/lychee.sha256")" = "$(sha256sum "$tmp/lychee.tar.gz" | awk '{print $1}')"; \
    tar -xzf "$tmp/lychee.tar.gz" -C "$tmp"; \
    install -m 0755 "$(find "$tmp" -type f -name lychee | head -1)" /usr/local/bin/lychee; \
    rm -rf "$tmp"

WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN if [ -f uv.lock ]; then uv sync --locked --no-install-project; fi \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app /opt/venv

USER appuser

# Layer 2: human devcontainer (vscode user, IDE features, host mounts, cockpit tools).
FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm AS devcontainer

RUN rm -f /etc/apt/sources.list.d/yarn.list

COPY --from=runtime /usr/local/bin/uv /usr/local/bin/uvx /usr/local/bin/just /usr/local/bin/gitleaks /usr/local/bin/opengrep /usr/local/bin/lychee /usr/local/bin/
