from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
import json

import numpy as np
import pandas as pd

from .config import PortfolioConfig, RiskConfig, SearchConfig, ValidationConfig
from .engine import BacktestEngine, performance_metrics
from .models import BacktestResult, MarketData
from .validation import ValidationFold, make_folds


@dataclass(frozen=True)
class V2Candidate:
    family: str
    top_n: int
    trend_window: int
    rebalance: str = "M"

    @property
    def candidate_id(self) -> str:
        return (
            f"v2__{self.family}__top{self.top_n}__"
            f"trend{self.trend_window}__{self.rebalance}"
        ).replace("/", "-")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"candidate_id": self.candidate_id}


@dataclass
class V2Outcome:
    selected: V2Candidate
    selected_result: BacktestResult
    leaderboard: pd.DataFrame
    fold_metrics: pd.DataFrame
    development_start: pd.Timestamp
    development_end: pd.Timestamp
    development_metrics: dict
    benchmark_development_metrics: dict
    gate_checks: dict[str, bool]
    status: str
    protocol: dict


def load_preregistration(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def generate_v2_candidates(config: SearchConfig) -> list[V2Candidate]:
    supported = {
        "intermediate_momentum",
        "multi_horizon_momentum",
        "defensive_momentum",
    }
    unknown = set(config.families) - supported
    if unknown:
        raise ValueError(f"Unsupported V2 families: {sorted(unknown)}")
    candidates = [
        V2Candidate(
            family=family,
            top_n=top_n,
            trend_window=trend_window,
            rebalance=rebalance,
        )
        for family in config.families
        for top_n in config.top_counts
        for trend_window in config.trend_windows
        for rebalance in config.rebalance_frequencies
    ]
    if any(candidate.rebalance != "M" for candidate in candidates):
        raise ValueError("V2 is preregistered for monthly rebalancing only")
    return candidates


class V2BacktestEngine(BacktestEngine):
    """Preregistered monthly V2 simulator with monthly-only volatility scaling."""

    def __init__(
        self,
        data: MarketData,
        portfolio: PortfolioConfig,
        risk: RiskConfig,
    ) -> None:
        super().__init__(data, portfolio, risk)
        if risk.volatility_window != 63:
            raise ValueError("V2 volatility_window must remain preregistered at 63 days")

    @staticmethod
    def _cross_sectional_rank(values: pd.DataFrame) -> pd.DataFrame:
        return values.rank(axis=1, pct=True, method="average")

    @lru_cache(maxsize=1)
    def _v2_score(self, family: str) -> pd.DataFrame:
        close = self.data.close
        if family == "intermediate_momentum":
            # Approximate months 12 through 7: price at t-126 versus t-252.
            return close.shift(126) / close.shift(252) - 1.0
        if family == "multi_horizon_momentum":
            ranks = []
            for horizon in (63, 126, 252):
                returns = close.shift(21) / close.shift(horizon + 21) - 1.0
                ranks.append(self._cross_sectional_rank(returns))
            return sum(ranks) / len(ranks)
        if family == "defensive_momentum":
            momentum = close.shift(21) / close.shift(273) - 1.0
            momentum_rank = self._cross_sectional_rank(momentum)
            volatility = self.asset_returns.rolling(63, min_periods=63).std(ddof=0)
            inverse_volatility_rank = self._cross_sectional_rank(-volatility)
            return 0.70 * momentum_rank + 0.30 * inverse_volatility_rank
        raise ValueError(f"Unknown V2 strategy family: {family}")

    def _base_target_weights(self, candidate: V2Candidate) -> pd.DataFrame:
        score = self._v2_score(candidate.family)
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
        carried = weights.where(rebalance, np.nan).ffill().fillna(0.0)
        return carried.where(self.data.member & self.data.close.notna(), 0.0)

    def _risk_adjust(self, base_weights: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
        provisional_return = (
            base_weights.shift(1).fillna(0.0) * self.asset_returns.fillna(0.0)
        ).sum(axis=1)
        realized_volatility = provisional_return.rolling(
            self.risk.volatility_window,
            min_periods=self.risk.volatility_window,
        ).std(ddof=0) * np.sqrt(252.0)
        desired_exposure = (
            self.risk.target_volatility / realized_volatility.replace(0.0, np.nan)
        ).clip(
            lower=self.risk.minimum_gross_exposure,
            upper=self.risk.maximum_gross_exposure,
        )
        rebalance = self._rebalance_mask(self.data.close.index, "M")
        exposure = desired_exposure.where(rebalance, np.nan).ffill()
        exposure = exposure.fillna(self.risk.maximum_gross_exposure)
        return base_weights.mul(exposure, axis=0), exposure

    def run(self, candidate: V2Candidate) -> BacktestResult:
        base_weights = self._base_target_weights(candidate)
        target_weights, exposure = self._risk_adjust(base_weights)
        executed_weights = target_weights.shift(1).fillna(0.0)
        gross_returns = (executed_weights * self.asset_returns.fillna(0.0)).sum(axis=1)
        turnover = target_weights.diff().abs().sum(axis=1).shift(1).fillna(0.0)
        cost_rate = (self.portfolio.commission_bps + self.portfolio.slippage_bps) / 10_000.0
        net_returns = gross_returns - turnover * cost_rate
        return BacktestResult(
            candidate=candidate,  # type: ignore[arg-type]
            net_returns=net_returns.rename("net_return"),
            gross_returns=gross_returns.rename("gross_return"),
            turnover=turnover.rename("turnover"),
            target_weights=target_weights,
            exposure=exposure.rename("exposure"),
        )


def _information_ratio(strategy: pd.Series, benchmark: pd.Series) -> float:
    aligned = pd.concat(
        [strategy.rename("strategy"), benchmark.rename("benchmark")], axis=1
    ).dropna()
    if aligned.empty:
        return 0.0
    excess = aligned["strategy"] - aligned["benchmark"]
    deviation = float(excess.std(ddof=0))
    return float(excess.mean() / deviation * np.sqrt(252.0)) if deviation > 0 else 0.0


def _fold_row(
    result: BacktestResult,
    benchmark_returns: pd.Series,
    fold: ValidationFold,
) -> dict:
    dates = result.net_returns.index[
        (result.net_returns.index >= fold.start) & (result.net_returns.index <= fold.end)
    ]
    strategy_metrics = performance_metrics(
        result.net_returns.loc[dates],
        result.turnover.loc[dates],
        result.target_weights.loc[dates],
    )
    benchmark_metrics = performance_metrics(benchmark_returns.reindex(dates))
    information_ratio = _information_ratio(
        result.net_returns.loc[dates], benchmark_returns.reindex(dates)
    )
    return {
        "fold": fold.fold,
        "fold_start": fold.start.date().isoformat(),
        "fold_end": fold.end.date().isoformat(),
        "strategy_cagr": strategy_metrics["cagr"],
        "benchmark_cagr": benchmark_metrics["cagr"],
        "excess_cagr": strategy_metrics["cagr"] - benchmark_metrics["cagr"],
        "strategy_sharpe": strategy_metrics["sharpe"],
        "benchmark_sharpe": benchmark_metrics["sharpe"],
        "information_ratio": information_ratio,
        "strategy_max_drawdown": strategy_metrics["max_drawdown"],
        "benchmark_max_drawdown": benchmark_metrics["max_drawdown"],
        "drawdown_improvement": (
            strategy_metrics["max_drawdown"] - benchmark_metrics["max_drawdown"]
        ),
        "annual_turnover": strategy_metrics["annual_turnover"],
        "entries": strategy_metrics["entries"],
    }


def run_v2_research(
    engine: V2BacktestEngine,
    search: SearchConfig,
    validation: ValidationConfig,
    protocol: dict,
) -> V2Outcome:
    development_end = pd.Timestamp(protocol["development_data_end"])
    forbidden_start = pd.Timestamp(protocol["forbidden_for_selection_start"])
    if development_end >= forbidden_start:
        raise ValueError("Invalid V2 protocol boundary")
    if engine.data.close.index.max() > development_end:
        raise ValueError("V2 engine contains forbidden post-development data")
    candidates = generate_v2_candidates(search)
    expected_count = int(protocol["fixed_grid"]["candidate_count"])
    if len(candidates) != expected_count:
        raise ValueError(
            f"V2 candidate count changed: expected {expected_count}, got {len(candidates)}"
        )

    folds = make_folds(engine.data.close.index, development_end, validation)
    development_start = folds[0].start
    benchmark_returns = engine.data.benchmark.pct_change(fill_method=None)
    candidate_by_id = {candidate.candidate_id: candidate for candidate in candidates}
    leaderboard_rows: list[dict] = []
    fold_rows: list[dict] = []

    for candidate in candidates:
        result = engine.run(candidate)
        rows = []
        for fold in folds:
            row = candidate.to_dict() | _fold_row(result, benchmark_returns, fold)
            rows.append(row)
            fold_rows.append(row)
        information_ratios = np.array([row["information_ratio"] for row in rows], dtype=float)
        excess_cagrs = np.array([row["excess_cagr"] for row in rows], dtype=float)
        sharpes = np.array([row["strategy_sharpe"] for row in rows], dtype=float)
        turnovers = np.array([row["annual_turnover"] for row in rows], dtype=float)
        score = (
            float(np.median(information_ratios))
            + 0.25 * float(np.min(information_ratios))
            - 0.25 * float(np.std(information_ratios))
            + 2.0 * float(np.median(excess_cagrs))
            + 0.10 * float(np.median(sharpes))
            - 0.01 * float(np.median(turnovers))
        )
        leaderboard_rows.append(
            candidate.to_dict()
            | {
                "selection_score": score,
                "median_information_ratio": float(np.median(information_ratios)),
                "worst_information_ratio": float(np.min(information_ratios)),
                "information_ratio_dispersion": float(np.std(information_ratios)),
                "median_excess_cagr": float(np.median(excess_cagrs)),
                "positive_excess_cagr_fold_rate": float(np.mean(excess_cagrs > 0.0)),
                "median_fold_sharpe": float(np.median(sharpes)),
                "median_annual_turnover": float(np.median(turnovers)),
                "validation_folds": len(folds),
            }
        )

    leaderboard = pd.DataFrame(leaderboard_rows).sort_values(
        ["selection_score", "median_information_ratio"], ascending=False
    ).reset_index(drop=True)
    leaderboard.insert(0, "rank", np.arange(1, len(leaderboard) + 1))
    selected_id = str(leaderboard.iloc[0]["candidate_id"])
    selected = candidate_by_id[selected_id]
    selected_result = engine.run(selected)
    development_dates = selected_result.net_returns.index[
        (selected_result.net_returns.index >= development_start)
        & (selected_result.net_returns.index <= development_end)
    ]
    development_metrics = performance_metrics(
        selected_result.net_returns.loc[development_dates],
        selected_result.turnover.loc[development_dates],
        selected_result.target_weights.loc[development_dates],
    )
    benchmark_development_metrics = performance_metrics(
        benchmark_returns.reindex(development_dates)
    )
    best = leaderboard.iloc[0]
    gate = protocol["forward_gate"]
    gate_checks = {
        "median_information_ratio": (
            float(best["median_information_ratio"])
            >= float(gate["median_information_ratio_min"])
        ),
        "worst_information_ratio": (
            float(best["worst_information_ratio"])
            >= float(gate["worst_information_ratio_min"])
        ),
        "positive_excess_cagr_fold_rate": (
            float(best["positive_excess_cagr_fold_rate"])
            >= float(gate["positive_excess_cagr_fold_rate_min"])
        ),
        "median_fold_sharpe": (
            float(best["median_fold_sharpe"])
            >= float(gate["median_fold_sharpe_min"])
        ),
        "median_annual_turnover": (
            float(best["median_annual_turnover"])
            <= float(gate["median_annual_turnover_max"])
        ),
        "development_max_drawdown": (
            float(development_metrics["max_drawdown"])
            >= float(gate["development_max_drawdown_min"])
        ),
    }
    status = (
        "FORWARD_OBSERVATION_CANDIDATE"
        if all(gate_checks.values())
        else "NO_FORWARD_CANDIDATE"
    )
    return V2Outcome(
        selected=selected,
        selected_result=selected_result,
        leaderboard=leaderboard,
        fold_metrics=pd.DataFrame(fold_rows),
        development_start=development_start,
        development_end=development_end,
        development_metrics=development_metrics,
        benchmark_development_metrics=benchmark_development_metrics,
        gate_checks=gate_checks,
        status=status,
        protocol=protocol,
    )
