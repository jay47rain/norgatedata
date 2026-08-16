# AI Development Contract

Read these files before editing:

1. `docs/ai/PROJECT_CONTEXT.md`
2. `docs/ai/CURRENT_STATE.md`
3. `docs/ai/DEVELOPMENT_LOOP.md`
4. `docs/ai/VERIFICATION.md`

Rules:

- Preserve unrelated user changes and report the exact checkout identity.
- Bind every finite Program Goal to `.ai/program-goal.json`; verify its source, version and immutable hash before execution.
- Agents may not create, replace, rename or relax an active Program Goal.
- Every Atomic Step must map to an unsatisfied authority-locked criterion.
- Keep `STOP_OR_SCHEDULE` in the candidate set and prove why work is better than stopping.
- Execute one Atomic Step at a time and do not expand scope without replanning.
- Track Step Progress separately from Goal Progress in the append-only ledger.
- Stop after two accepted steps without goal-gap delta (`SUCCESS_SPIN_DETECTED`).
- Stop after two Outcomes without an original Program criterion delta (`PROGRAM_SPIN_DETECTED`).
- Retire an Outcome immediately when completed, falsified, externally blocked or budget-exhausted.
- Never add post-completion steps. Reopening requires a new defect, data window, consumer or explicit user request.
- Time-dependent work must use `SCHEDULED_EXTERNAL`, no active Outcome, one-shot trigger and zero polling.
- Maintenance is Step Progress by default; waiting-time maintenance is forbidden.
- Acquisition requires a named consumer, terminal decision, attempt limit and retire-after-capture rule.
- Never weaken tests, research gates, order controls or acceptance criteria to obtain a pass.
- V1/V2 holdout boundaries and the rejected V2 result are immutable research evidence.
- Completion requires observable runner evidence, not an agent statement.
- Do not merge, push, deploy, delete, place orders or expose secrets without explicit authorization.
