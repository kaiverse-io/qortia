---
kind: how-to
status: active
audience: developer
last_reviewed: "2026-12-22"
---

# Host Credential Broker & OS Sandbox Guide

Keep long-lived credentials **out** of agent containers, `.env` files, and shell environments
(companion to `ADR-017`). This guide is vendor-neutral and applies across macOS and Linux hosts.

## 1. Git & SSH Authentication (Zero Keys on Disk)

- **macOS Secure Enclave / Hardware-backed SSH agent:** Use an OS-backed agent (e.g. `Secretive`,
  `1Password SSH Agent`, or `ssh-agent` with touch confirmation) and forward only the socket.
  Never bind-mount `~/.ssh/id_*` private keys into devcontainers.
- **Short-lived GitHub App tokens (`1h` TTL):** Issue repository-scoped installation tokens on
  demand (`contents: write`, `pull_requests: write` only; never `administration` or org-wide PATs).

## 2. Cloud Identity (STS / Workload Identity Federation)

- Use **loopback impersonation or OIDC/WIF** instead of static service-account JSON keys or
  long-lived IAM access keys.
- Bind cloud credentials to a single task role with explicit expiry (`<= 1h`) and read-only
  defaults outside approved deployment workflows.

## 3. Phantom-Token LLM Proxy (`CVE-2026-136998` Hardening)

- Give the agent sandbox an opaque, per-session **phantom token** that resolves to the real API key
  only inside a host-side reverse proxy.
- **Hardening checklist (addresses `CVE-2026-136998` class proxy bypasses):**
  - Strictly allowlist upstream destination hostnames and exact paths (reject arbitrary `Host`,
    `X-Forwarded-Host`, and absolute-URI redirect targets).
  - Never reflect real upstream secrets in error messages, debug headers, or echoed responses.
  - Enforce per-session token/cost caps and revoke the phantom token on session exit.

## 4. OS-Level Process Sandboxing (`Seatbelt` / `bubblewrap`)

- **macOS (`sandbox-exec` / Seatbelt):** Deny network egress except loopback/proxy, deny reads on
  `~/.ssh`, `~/.aws`, `~/.config/gcloud`, and `~/.gnupg`, and allow writes only to the workspace
  and session temp dir.
- **Linux (`bwrap` / bubblewrap):** Run agent subprocesses with `--unshare-all --die-with-parent`,
  read-only system mounts, writable workspace bind mount, and `--clearenv` with an explicit
  allowlist matching `agent_contract/sandbox.py`.
