# Vendored Python & FastAPI Taint Ruleset

- **Target engine:** `opengrep >= 1.26.0` (LGPL-2.1)
- **Tracked manifest:** `SHA256SUMS` (verified by `just ci-lint`)
- **Rule classes (`8` rules across `src/**` and `scripts/**`):**
  1. `vendor-python-taint-ssrf` (CWE-918, `ERROR`)
  2. `vendor-python-taint-path-traversal` (CWE-22, `ERROR`)
  3. `vendor-python-taint-command-injection` (CWE-78, `ERROR`)
  4. `vendor-python-taint-sql-injection` (CWE-89, `ERROR`)
  5. `vendor-python-jwt-verification-bypass` (CWE-347, `ERROR`)
  6. `vendor-python-jwt-unverified-header` (CWE-347, `WARNING`)
  7. `vendor-python-unsafe-deserialization` (CWE-502, `ERROR`)
  8. `vendor-python-timing-unsafe-secret-compare` (CWE-208, `ERROR`)

## Maintenance & Kill Signal

- Do not edit `python-web-taint.yaml` without regenerating `SHA256SUMS` (`sha256sum python-web-taint.yaml > SHA256SUMS`).
- Kill/prune any rule producing `>10%` false positives across active stamped repositories.
