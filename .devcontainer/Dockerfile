# Stage 0: build gitleaks from source on a patched Go toolchain to avoid Go stdlib CVEs.
FROM golang:1.27.5-bookworm AS gitleaks-build

ARG GITLEAKS_VERSION=8.30.1
ARG GITLEAKS_SRC_SHA256=e90fb266d75837e75894c778bf594ab8e2787f12dce5a62651f21b893eaf9abb

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# hadolint ignore=DL3003
RUN set -eux; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/gitleaks/gitleaks/archive/refs/tags/v${GITLEAKS_VERSION}.tar.gz" -o /tmp/gitleaks.tar.gz; \
    echo "${GITLEAKS_SRC_SHA256}  /tmp/gitleaks.tar.gz" | sha256sum -c -; \
    mkdir -p /src && tar -xzf /tmp/gitleaks.tar.gz -C /src --strip-components=1; \
    cd /src && GOTOOLCHAIN=local go get github.com/klauspost/compress@v1.20.2 golang.org/x/crypto@v0.55.0 golang.org/x/text@v0.41.0 && GOTOOLCHAIN=local go mod tidy && GOTOOLCHAIN=local CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /usr/local/bin/gitleaks .; \
    rm -rf /src /tmp/gitleaks.tar.gz

# Layer 1: headless runtime/sandbox image (no host mounts, no IDE cockpit).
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

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/
COPY --from=gitleaks-build /usr/local/bin/gitleaks /usr/local/bin/gitleaks

# manual-pin (update SHA256 below together with each *_VERSION)
ARG JUST_VERSION=1.56.0
ARG JUST_X86_SHA256=fa2a8ec1015d9df5330941ade12437488fc40d33f9c9f8cd4eb70a26de11b639
ARG JUST_ARM64_SHA256=c8c1d656e9f47569ec1ae2bf8779af2621cdeea6bbbba3b0cacd64f951d25e2b
ARG OPENGREP_VERSION=1.26.0
ARG OPENGREP_X86_SHA256=40c21299eeddabf743b856daa843d24f9d4a027130671cd45b3b21776fd9ab26
ARG OPENGREP_ARM64_SHA256=3042a3b1aa98fa93407b9d66a45ab1f179b5b367e76965f56afdbd2c038fb1fa
ARG LYCHEE_VERSION=0.24.2
ARG LYCHEE_X86_SHA256=1f4e0ef7f6554a6ed33dd7ac144fb2e1bbed98598e7af973042fc5cd43951c9a
ARG LYCHEE_ARM64_SHA256=91a7bd65685da41b90ccb9bc867a3d649a7818042dae04ff405e55a25bddee4c
ARG OCR_VERSION=1.14.17
ARG OCR_X86_SHA256=6004b50f365deda63ed80fd58989c1e903b8fd707b663673892d4c201754d23a
ARG OCR_ARM64_SHA256=bd8a0d82c20abfb1ef25ae76a79405dbcd597f04c33180902bce5dc70c5670b4

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# hadolint ignore=DL3003
RUN set -eux; \
    arch="$(uname -m)"; \
    case "$arch" in \
      x86_64) jsha="${JUST_X86_SHA256}"; oa=opengrep_manylinux_x86; osha="${OPENGREP_X86_SHA256}"; la=x86_64; lsha="${LYCHEE_X86_SHA256}"; ja=x86_64; ocr_arch=amd64; ocr_sha="${OCR_X86_SHA256}" ;; \
      aarch64|arm64) jsha="${JUST_ARM64_SHA256}"; oa=opengrep_manylinux_aarch64; osha="${OPENGREP_ARM64_SHA256}"; la=aarch64; lsha="${LYCHEE_ARM64_SHA256}"; ja=aarch64; ocr_arch=arm64; ocr_sha="${OCR_ARM64_SHA256}" ;; \
      *) echo "unsupported arch: $arch" >&2; exit 1 ;; \
    esac; \
    tmp="$(mktemp -d)"; \
    just_asset="just-${JUST_VERSION}-${ja}-unknown-linux-musl.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/casey/just/releases/download/${JUST_VERSION}/${just_asset}" -o "$tmp/just.tar.gz"; \
    echo "${jsha}  $tmp/just.tar.gz" | sha256sum -c -; \
    tar -xzf "$tmp/just.tar.gz" -C /usr/local/bin just; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/opengrep/opengrep/releases/download/v${OPENGREP_VERSION}/${oa}" -o /usr/local/bin/opengrep; \
    echo "${osha}  /usr/local/bin/opengrep" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/opengrep; \
    ly_asset="lychee-${la}-unknown-linux-gnu.tar.gz"; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/lycheeverse/lychee/releases/download/lychee-v${LYCHEE_VERSION}/${ly_asset}" -o "$tmp/lychee.tar.gz"; \
    echo "${lsha}  $tmp/lychee.tar.gz" | sha256sum -c -; \
    tar -xzf "$tmp/lychee.tar.gz" -C "$tmp"; \
    install -m 0755 "$(find "$tmp" -type f -name lychee | head -1)" /usr/local/bin/lychee; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors \
      "https://github.com/alibaba/open-code-review/releases/download/v${OCR_VERSION}/opencodereview-linux-${ocr_arch}" -o "$tmp/ocr"; \
    echo "${ocr_sha}  $tmp/ocr" | sha256sum -c -; \
    install -m 0755 "$tmp/ocr" /usr/local/bin/ocr; \
    rm -rf "$tmp"

WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN if [ -f uv.lock ]; then uv sync --locked --no-install-project; fi \
    && mkdir -p /opt/venv \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app /opt/venv

USER appuser

# Layer 2: secret-free, capability-dropped devcontainer (vscode user).
FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm AS devcontainer

ARG PRE_COMMIT_VERSION=4.7.0

RUN rm -f /etc/apt/sources.list.d/yarn.list \
    && rm -f /etc/sudoers.d/vscode

COPY --from=runtime /usr/local/bin/uv /usr/local/bin/uvx /usr/local/bin/just /usr/local/bin/gitleaks /usr/local/bin/opengrep /usr/local/bin/lychee /usr/local/bin/ocr /usr/local/bin/
COPY --from=docker:28.1.1-cli /usr/local/bin/docker /usr/local/bin/docker

RUN UV_TOOL_BIN_DIR=/usr/local/bin UV_TOOL_DIR=/opt/uv-tools uv tool install "pre-commit==${PRE_COMMIT_VERSION}" \
    && mkdir -p /home/vscode/.cache/uv /home/vscode/.cache/pre-commit \
    && chown -R vscode:vscode /home/vscode/.cache
