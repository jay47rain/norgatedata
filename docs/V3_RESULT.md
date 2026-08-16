# US Equities V3 One-Shot Result

## Terminal decision

- Protocol: `US_EQ_V3_20260816`
- Decision: `NO_FORWARD_CANDIDATE_AND_RETIRE_V3`
- One-shot state: `COMPLETED`
- Attempts consumed: 1 of 1
- Forward observation admitted: no
- Paper or live orders authorized: no

The six preregistered candidates were evaluated exactly once. The selected development candidate failed two required gates, so V3 is retired without rerun, parameter change, forward observation, or order authority.

## Frozen evaluation boundary

- Source: local Norgate Data, `S&P 500 Current & Past`, point-in-time membership
- Actual source range read: 2000-01-03 through 2024-12-31
- Scored development range after the five-year warm-up: 2005-01-01 through 2024-12-31
- Post-2024 data read for selection: no
- Symbols: 1,131
- Candidates: 6
- Validation folds per candidate: 10
- Costs: 1 bp commission plus 4 bps slippage per one-way trade

## Selected development candidate

`v3__breadth_confirmed_absolute_trend__lb252__breadth55__sma200__M`

- Own-return trend lookback: 252 sessions
- Breadth threshold: 55%
- SPY regime filter: 200-session SMA
- Rebalance: monthly, with one-session execution lag
- Maximum position weight: 2%; unused allocation stays in cash

Development metrics:

- CAGR: 11.21% (SPY: 10.28%)
- Sharpe: 0.641 (SPY: 0.610)
- Maximum drawdown: -50.28% (SPY: -55.19%)
- Annual turnover: 1.91x

## Frozen forward gates

| Gate | Required | Observed | Result |
|---|---:|---:|---|
| Median information ratio | >= 0.00 | 0.632 | Pass |
| Worst information ratio | >= -0.75 | -1.621 | **Fail** |
| Positive excess-CAGR fold rate | >= 60% | 60.0% | Pass |
| Median fold Sharpe | >= 0.60 | 0.720 | Pass |
| Median annual turnover | <= 6.0x | 2.03x | Pass |
| Development maximum drawdown | >= -30% | -50.28% | **Fail** |

All gates were required. Failure of worst-fold information ratio and development drawdown therefore produces the terminal no-candidate decision even though the full-period CAGR exceeded SPY.

## Reproducibility and safety

- Protocol hash: `ab31319e3820318ae8af19bf916398b27c171a3e53be80e4367eeab745ad1ccc`
- Candidate manifest hash: `77758a964a6350b012c9ce985243390cb388adcd7ecb28e123a7d325f1487aaa`
- Pre-evaluation implementation commit: `a90ca78e5d8e6732e15b207dc5b22ecf8bf7272a`
- A second `research-v3` invocation was rejected with `V3_EVALUATION_ALREADY_ATTEMPTED` before Norgate initialization, and the one-shot state file hash did not change.
- Cumulative disclosed research budget is now 150 completed candidate trials (132 V1 + 12 V2 + 6 V3).

This document records a research failure, not a recommendation to trade.
