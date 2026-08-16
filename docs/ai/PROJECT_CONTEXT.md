# Project Context

This project uses Norgate Data US equity daily data and historical index
constituents for survivorship-bias-aware strategy research.

Immutable research boundaries:

- The V1 2025-2026 holdout has been consumed.
- V2 selection data ends on 2024-12-31.
- V2 is a retired negative result: NO_FORWARD_CANDIDATE.
- Do not lower V2 gates, rename the same hypothesis or reuse the consumed window.
- Paper orders, live orders and broker execution are not authorized.
- Licensed Norgate cache and generated artifacts must never be committed.

Development control plane:

- Authority lock: .ai/program-goal.json
- Task schema: .ai/task-contract.schema.json
- Current state: docs/ai/CURRENT_STATE.md
- Append-only evidence: .ai/runs/progress.jsonl
- Focused verifier: scripts/verify-focused.ps1
- Required verifier: scripts/verify-required.ps1
