from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from .config import PortfolioConfig, RiskConfig
from .models import BacktestResult, Candidate, MarketData


class BacktestEngine:
    """Daily close-to-close portfolio simulator with next-session execution."""

    def __init__(
        self,
        data: MarketData,
        portfolio: PortfolioConfig,
        risk: RiskConfig,
    ) -> None:
        data.validate()
        self.data = data
        self.portfolio = portfolio
        self.risk = risk
        self.asset_returns = data.close.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan)
        dollar_volume = data.raw_close * data.volume
        self.average_dollar_volume = dollar_volume.rolling(
            portfolio.liquidity_window,
            min_periods=portfolio.liquidity_window,
        ).mean()

    @lru_cache(maxsize=1)
    def _score(self, family: str, lookback: int, skip: int) -> pd.DataFrame:
        if family == "momentum":
            return self.data.close.shift(skip) / self.data.close.shift(lookback + skip) - 1.0
        if family == "low_volatility":
            return -self.asset_returns.rolling(lookback, min_periods=lookback).std(ddof=0)
        if family == "short_term_reversal":
            return -(self.data.close / self.data.close.shift(lookback) - 1.0)
        raise ValueError(f"Unknown strategy family: {family}")

    @lru_cache(maxsize=2)
    def _trend(self, window: int) -> pd.DataFrame:
        if window <= 0:
            return pd.DataFrame(True, index=self.data.close.index, columns=self.data.close.columns)
        average = self.data.close.rolling(window, min_periods=window).mean()
        return self.data.close > average

    @staticmethod
    def _rebalance_mask(index: pd.DatetimeIndex, frequency: str) -> pd.Series:
        period = index.to_period(frequency)
        dates = pd.Series(index, index=index)
        last_date = dates.groupby(period).transform("max")
        return pd.Series(index == pd.DatetimeIndex(last_date), index=index)

    def _base_target_weights(self, candidate: Candidate) -> pd.DataFrame:
        score = self._score(candidate.family, candidate.lookback, candidate.skip)
        eligible = (
            self.data.member
            & self.data.close.notna()
            & (self.data.raw_close >= self.portfolio.min_price)
            & (self.average_dollar_volume >= self.portfolio.min_average_dollar_volume)
            & self._trend(candidate.trend_window)
        )
        ranked = score.where(eligible).rank(axis=1, ascending=False, method="first")
        selected = ranked.le(candidate.top_n)
        counts = selected.sum(axis=1).replace(0, np.nan)
        weights = selected.astype(float).div(counts, axis=0)
        weights = weights.clip(upper=self.portfolio.max_position_weight)

        rebalance = self._rebalance_mask(self.data.close.index, candidate.rebalance)
        sparse = weights.where(rebalance, np.nan)
        carried = sparse.ffill().fillna(0.0)
        # Index removals and missing prices force a position to cash immediately.
        return carried.where(self.data.member & self.data.close.notna(), 0.0)

    def _risk_adjust(self, base_weights: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
        provisional_return = (base_weights.shift(1).fillna(0.0) * self.asset_returns.fillna(0.0)).sum(axis=1)
        realized_vol = provisional_return.rolling(
            self.risk.volatility_window,
            min_periods=self.risk.volatility_window,
        ).std(ddof=0) * np.sqrt(252.0)
        exposure = (self.risk.target_volatility / realized_vol.replace(0.0, np.nan)).clip(
            lower=self.risk.minimum_gross_exposure,
            upper=self.risk.maximum_gross_exposure,
        )
        exposure = exposure.fillna(self.risk.maximum_gross_exposure)

        first_pass_weights = base_weights.mul(exposure, axis=0)
        first_pass_returns = (
            first_pass_weights.shift(1).fillna(0.0) * self.asset_returns.fillna(0.0)
        ).sum(axis=1)
        equity = (1.0 + first_pass_returns).cumprod()
        drawdown = equity / equity.cummax() - 1.0
        drawdown_guard = pd.Series(1.0, index=drawdown.index)
        drawdown_guard.loc[drawdown <= -self.risk.maximum_drawdown_stop] = (
            self.risk.minimum_gross_exposure / self.risk.maximum_gross_exposure
        )
        exposure = (exposure * drawdown_guard).clip(
            lower=self.risk.minimum_gross_exposure,
            upper=self.risk.maximum_gross_exposure,
        )
        return base_weights.mul(exposure, axis=0), exposure

    def run(self, candidate: Candidate) -> BacktestResult:
        base_weights = self._base_target_weights(candidate)
        target_weights, exposure = self._risk_adjust(base_weights)
        executed_weights = target_weights.shift(1).fillna(0.0)
        gross_returns = (executed_weights * self.asset_returns.fillna(0.0)).sum(axis=1)
        turnover = target_weights.diff().abs().sum(axis=1).shift(1).fillna(0.0)
        cost_rate = (self.portfolio.commission_bps + self.portfolio.slippage_bps) / 10_000.0
        net_returns = gross_returns - turnover * cost_rate
        return BacktestResult(
            candidate=candidate,
            net_returns=net_returns.rename("net_return"),
            gross_returns=gross_returns.rename("gross_return"),
            turnover=turnover.rename("turnover"),
            target_weights=target_weights,
            exposure=exposure.rename("exposure"),
        )


def performance_metrics(
    returns: pd.Series,
    turnover: pd.Series | None = None,
    weights: pd.DataFrame | None = None,
) -> dict[str, float | int]:
    clean = returns.replace([np.inf, -np.inf], np.nan).dropna()
    if clean.empty:
        return {
            "days": 0,
            "total_return": 0.0,
            "cagr": 0.0,
            "annual_volatility": 0.0,
            "sharpe": 0.0,
            "sortino": 0.0,
            "max_drawdown": 0.0,
            "calmar": 0.0,
            "annual_turnover": 0.0,
            "entries": 0,
        }
    equity = (1.0 + clean).cumprod()
    years = len(clean) / 252.0
    total_return = float(equity.iloc[-1] - 1.0)
    cagr = float(equity.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 and equity.iloc[-1] > 0 else -1.0
    annual_volatility = float(clean.std(ddof=0) * np.sqrt(252.0))
    sharpe = float(clean.mean() / clean.std(ddof=0) * np.sqrt(252.0)) if clean.std(ddof=0) > 0 else 0.0
    downside = clean.where(clean < 0.0, 0.0)
    downside_deviation = float(np.sqrt((downside.pow(2)).mean()) * np.sqrt(252.0))
    sortino = float(clean.mean() * 252.0 / downside_deviation) if downside_deviation > 0 else 0.0
    drawdown = equity / equity.cummax() - 1.0
    max_drawdown = float(drawdown.min())
    calmar = float(cagr / abs(max_drawdown)) if max_drawdown < 0 else 0.0
    annual_turnover = 0.0
    if turnover is not None:
        annual_turnover = float(turnover.reindex(clean.index).fillna(0.0).mean() * 252.0)
    entries = 0
    if weights is not None and not weights.empty:
        aligned = weights.reindex(clean.index).fillna(0.0)
        entries = int(((aligned > 0.0) & (aligned.shift(1).fillna(0.0) <= 0.0)).sum().sum())
    return {
        "days": int(len(clean)),
        "total_return": total_return,
        "cagr": cagr,
        "annual_volatility": annual_volatility,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": max_drawdown,
        "calmar": calmar,
        "annual_turnover": annual_turnover,
        "entries": entries,
    }
