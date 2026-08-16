# Verification

Run from the repository root:

    .\scripts\verify-focused.ps1
    .\scripts\verify-required.ps1

The focused runner must:

- Run tests/test_anti_spin.py.
- Collect at least 17 tests with exit code 0.
- Validate the Program Goal authority hash.
- Exercise admission rules in focused tests and validate the ledger hash chain.

The required runner must:

- Compile src and tests.
- Run every project test and collect at least 24 tests.
- Revalidate authority and the ledger hash chain.
- Reject ignored exit codes, zero tests and stale reports.

READY_FOR_REVIEW requires a fresh non-zero required test result, successful CLI
authority/status checks and a terminal event. Verification never merges, pushes,
deploys or places orders.
