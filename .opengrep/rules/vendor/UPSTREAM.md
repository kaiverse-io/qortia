# Vendored Python & FastAPI Taint Ruleset

- **Target engine:** `opengrep >= 1.26.0` (LGPL-2.1)
- **Tracked manifest:** `SHA256SUMS` (verified by `tests/checks/opengrep-taint-rules.sh`)
- **Rule classes (`src/**` at `ERROR` severity):**
  1. `vendor-python-taint-ssrf` (CWE-918)
  2. `vendor-python-taint-path-traversal` (CWE-22)
  3. `vendor-python-taint-command-injection` (CWE-78)
  4. `vendor-python-taint-sql-injection` (CWE-89)
  5. `vendor-python-jwt-verification-bypass` (CWE-347)
  6. `vendor-python-unsafe-deserialization` (CWE-502)
  7. `vendor-python-timing-unsafe-secret-compare` (CWE-208)

## Maintenance & Kill Signal

- Do not edit `python-web-taint.yaml` without regenerating `SHA256SUMS` (`sha256sum python-web-taint.yaml > SHA256SUMS`).
- Kill/prune any rule producing `>10%` false positives across active stamped repositories.
