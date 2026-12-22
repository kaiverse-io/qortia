# Upstream Attribution — `open-code-review-delegate`

- **Repository:** https://github.com/alibaba/open-code-review
- **License:** Apache-2.0
- **Pinned Release:** `v1.14.17` (published `2026-12-21T11:23:48Z`)
- **Commit:** `b3d51d1260798705a67a6e771b5d2c1b35d1bc79`
- **Go toolchain in upstream `go.mod`:** `1.26.10`
- **Binary checksums:** See sibling `SHA256SUMS` (verified directly against upstream release `sha256sum.txt`).

## Chassis Adaptations

1. **Lean skill budget (`_ci-skills`):** Slimmed upstream `SKILL.md` (`223` lines) into `<= 100` lines while preserving the full delegation workflow (`preview`, `rule`, plain `git --no-pager diff`, `(path, status)` coverage accounting, behavior-impact reporting, and oversized `--background-file` recovery).
2. **Binary pinning (`ADR-004`):** Removed unpinned `npm install -g @alibaba-group/open-code-review` instructions. `ocr` is installed with verified SHA-256 digests in `.devcontainer/Dockerfile` (and the Copier template), CI, and `scripts/bootstrap-global-harness.sh --with-cockpit`.
3. **Empirical verification (`T1` / Blind Witness):** Added an explicit requirement to verify every candidate finding against source, callers, or tests before reporting or modifying code, discarding false positives silently.
4. **Frontmatter normalization:** Converted YAML description to a single-line double-quoted scalar and added chassis `audience` / `metadata` keys to satisfy `_ci-skills`.
