# Upstream Attribution — `ub-mode`

- **Repository:** `https://github.com/unclebob/ub-mode`
- **License:** MIT (`LICENSE` sibling file)
- **Pinned commit SHA:** `3da62bf3fcfd2034de41f30d920d2739e566171f` (2026-11-02)
- **Archive URL:** `https://github.com/unclebob/ub-mode/archive/3da62bf3fcfd2034de41f30d920d2739e566171f.tar.gz`
- **Archive SHA-256:** `011ae1d0a346ac5b33614202f51b8b2134b3be7befc3afd7820a766e48d46521`

## Adaptations Applied

| Upstream rule | Chassis adaptation |
|---|---|
| Push to main line at end | Removed — feature branch PR + `ci-remote` only (`AGENTS.md` hard rule). |
| Unprompted worktree/branch deletion | Removed — requires explicit operator confirmation. |
| `crapper` / `dryer` / `mutator` (`tree-sitter-language-pack`) | Replaced with stdlib-only `scripts/check_crap.py`, `scripts/check_dry.py`, and `scripts/mutate_diff.py` wired into `just ci`. |
| Unbounded prose rules | Condensed to `<= 100` lines pointing to deterministic `just` recipes. |
