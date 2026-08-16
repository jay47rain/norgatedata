# V3 Preregistered Protocol

Status: `PREREGISTERED_NOT_RUN`

V3 is a six-candidate, price-only test of breadth-confirmed absolute trend. It
is deliberately different from V1/V2 cross-sectional ranking: every stock is
judged against its own lagged return, no stock receives a relative rank, and
the portfolio is either a diversified long basket or cash.

## Frozen research boundary

- Development data: 2000-01-01 through 2024-12-31.
- 2025-01-01 onward is forbidden for selection.
- Universe: point-in-time S&P 500 Current & Past, including delisted history.
- No current-only fundamental value may be projected backward.
- This preregistration performs no V3 market-data load or backtest.

## Frozen candidate grid

At each month end, compute each eligible member's own total return over 126,
200, or 252 sessions. A stock is positive-trend only when that return is
strictly positive. Breadth is the fraction of eligible point-in-time members
with positive trend. The portfolio is active only when SPY is above its
200-session moving average and breadth is at least 45% or 55%.

The Cartesian product is exactly 3 x 2 = 6 candidates. When active, positive-
trend members are equal weighted with a 2% cap; residual capital stays in
zero-return cash. Signals execute one session later and rebalance monthly.
One-way costs are 1 bp commission plus 4 bps slippage.

## Research debt and terminal rule

V1 evaluated 132 candidates and V2 evaluated 12. A single V3 run would bring
the disclosed cumulative count to 150. Every V3 candidate must be reported.
No failed V3 parameter may be changed and rerun on the same development
window. Passing every frozen gate creates only a forward-observation candidate,
not proof of a profitable strategy and not trading authorization.

The machine-readable source of truth is
`research/v3_preregistration.json`; cumulative trial accounting is in
`.ai/research-trial-budget.json`.
