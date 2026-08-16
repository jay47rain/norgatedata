# Authority Evidence: Implement and Evaluate V3 Once

- Source type: user request
- Source reference: `request:2026-08-16:explicit-authority-v3-approval`
- Approved at: `2026-08-16T21:22:51+08:00`
- User instruction: explicitly approve switching to authority v3, implementing
  the frozen US_EQ_V3_20260816 protocol, and running exactly one Norgate
  evaluation.

## Authorized finite interpretation

Implement the already frozen `US_EQ_V3_20260816` protocol, verify the
implementation, freeze it in a local pre-evaluation commit, and perform exactly
one full Norgate development-data evaluation through 2024-12-31.

The terminal decision must be either
`FORWARD_OBSERVATION_CANDIDATE_ONLY`,
`NO_FORWARD_CANDIDATE_AND_RETIRE_V3`, or
`FAILED_BUDGET_AND_RETIRE_V3`. A terminal result forbids parameter changes,
same-window reruns, post-2024 selection access, order authorization, push,
merge, and deployment.