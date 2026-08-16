# Development Loop

Every Outcome follows this sequence:

1. Read checkout identity, dirty state, AGENTS.md and CURRENT_STATE.md.
2. Run run_lab.cmd anti-spin authority to verify the Program Goal hash.
3. Create one bounded task contract that conforms to the repository schema.
4. Run run_lab.cmd anti-spin admit --contract <path>.
5. Admit one Atomic Step; the Executor may only modify allowed paths.
6. Run the focused verifier and then the required verifier.
7. Submit a structured evidence event to anti-spin record.
8. Retire the Outcome when completed, falsified, externally blocked or budget exhausted.
9. If no candidate beats STOP_OR_SCHEDULE, stop. Do not invent maintenance.

Hard stops:

- Second identical normalized error: FAILED_BUDGET / REPEATED_ERROR_STOP.
- Two accepted steps without goal-gap delta: SUCCESS_SPIN_DETECTED.
- Two Outcomes without original criterion delta: PROGRAM_SPIN_DETECTED.
- Work after terminal state: POST_COMPLETION_STEP.
- Same fingerprint without new evidence: REOPEN_WITHOUT_NEW_EVIDENCE.
- Time wait: SCHEDULED_EXTERNAL, no active Outcome, one-shot trigger, zero polling.
