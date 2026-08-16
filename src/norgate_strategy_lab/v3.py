from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
import json

import numpy as np
import pandas as pd

from .config import LabConfig, PortfolioConfig, RiskConfig, ValidationConfig
from .engine import BacktestEngine, performance_metrics
from .models import BacktestResult, MarketData
from .validation import ValidationFold, make_folds


V3_PROTOCOL_ID = "US_EQ_V3_20260816"
V3_FAMILY = "breadth_confirmed_absolute_trend"
V3_LOOKBACKS = (126, 200, 252)
V3_BREADTH_THRESHOLDS = (0.45, 0.55)
V3_BENCHMARK_SMA = 200
V3_CANDIDATE_COUNT = 6


@dataclass(frozen=True)
class V3Candidate:
    family: str
    asset_trend_lookback: int
    breadth_threshold: float
    benchmark_sma: int
    rebalance: str = "M"

    @property
    def candidate_id(self) -> str:
        breadth = int(round(self.breadth_threshold * 100))
        return (
            f"v3__{self.family}__lb{self.asset_trend_lookback}__"
            f"breadth{breadth}__sma{self.benchmark_sma}__{self.rebalance}"
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"candidate_id": self.candidate_id}


@dataclass
class V3Outcome:
    selected: V3Candidate
    selected_result: BacktestResult
    leaderboard: pd.DataFrame
    fold_metrics: pd.DataFrame
    development_start: pd.Timestamp
    development_end: pd.Timestamp
    development_metrics: dict[str, Any]
    benchmark_development_metrics: dict[str, Any]
    gate_checks: dict[str, bool]
    status: str
    protocol: dict[str, Any]


def load_v3_preregistration(path: str | Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("V3 preregistration must be a JSON object")
    return value


def _require_close(actual: float, expected: float, name: str) -> None:
    if not np.isclose(float(actual), float(expected), rtol=0.0, atol=1e-12):
        raise ValueError(f"V3 frozen setting mismatch: {name}")


def validate_v3_protocol(protocol: dict[str, Any], config: LabConfig) -> None:
    if protocol.get("protocol_id") != V3_PROTOCOL_ID:
        raise ValueError("V3 protocol_id mismatch")
    if protocol.get("status") != "PREREGISTERED_NOT_RUN":
        raise ValueError("V3 preregistration status is not frozen")
    grid = protocol.get("fixed_grid", {})
    if tuple(grid.get("asset_trend_lookback_sessions", ())) != V3_LOOKBACKS:
        raise ValueError("V3 frozen lookback grid mismatch")
    if tuple(float(value) for value in grid.get("breadth_thresholds", ())) != (
        V3_BREADTH_THRESHOLDS
    ):
        raise ValueError("V3 frozen breadth grid mismatch")
    if int(grid.get("benchmark_sma_sessions", 0)) != V3_BENCHMARK_SMA:
        raise ValueError("V3 frozen benchmark SMA mismatch")
    if int(grid.get("candidate_count", 0)) != V3_CANDIDATE_COUNT:
        raise ValueError("V3 frozen candidate count mismatch")

    boundary = protocol.get("data_boundary", {})
    if (
        config.data.start_date != boundary.get("development_data_start")
        or config.data.end_date != boundary.get("development_data_end")
        or config.data.end_date >= boundary.get("forbidden_for_selection_start", "")
    ):
        raise ValueError("V3 frozen data boundary mismatch")
    if config.data.max_symbols != 0:
        raise ValueError("V3 requires the full preregistered watchlist")

    rules = protocol.get("signal_and_portfolio", {})
    exact_portfolio = {
        "minimum_price": config.portfolio.min_price,
        "minimum_average_dollar_volume": config.portfolio.min_average_dollar_volume,
        "average_dollar_volume_window": config.portfolio.liquidity_window,
        "commission_bps_one_way": config.portfolio.commission_bps,
        "slippage_bps_one_way": config.portfolio.slippage_bps,
    }
    for name, actual in exact_portfolio.items():
        _require_close(actual, float(rules[name]), name)
    _require_close(
        config.portfolio.max_position_weight,
        0.02,
        "max_position_weight",
    )
    if (
        rules.get("rebalance") != "monthly"
        or int(rules.get("execution_lag_sessions", 0)) != 1
        or bool(rules.get("volatility_scaling")) is not False
        or bool(rules.get("short_sales")) is not False
    ):
        raise ValueError("V3 frozen execution rules mismatch")

    validation = protocol.get("validation", {})
    if (
        config.validation.holdout_years != 0
        or config.validation.warmup_years != int(validation["warmup_years"])
        or config.validation.test_years != int(validation["fold_years"])
        or config.validation.minimum_test_days
        != int(validation["minimum_fold_days"])
    ):
        raise ValueError("V3 frozen validation settings mismatch")
    authority = protocol.get("execution_authority", {})
    if (
        authority.get("simulation_only") is not True
        or authority.get("paper_orders_enabled") is not False
        or authority.get("live_orders_enabled") is not False
    ):
        raise ValueError("V3 execution authority mismatch")


def generate_v3_candidates(protocol: dict[str, Any]) -> list[V3Candidate]:
    grid = protocol["fixed_grid"]
    candidates = [
        V3Candidate(
            family=V3_FAMILY,
            asset_trend_lookback=int(lookback),
            breadth_threshold=float(threshold),
            benchmark_sma=int(grid["benchmark_sma_sessions"]),
        )
        for lookback in grid["asset_trend_lookback_sessions"]
        for threshold in grid["breadth_thresholds"]
    ]
    if len(candidates) != int(grid["candidate_count"]):
        raise ValueError("V3 candidate count changed after preregistration")
    if len({candidate.candidate_id for candidate in candidates}) != len(candidates):
        raise ValueError("V3 candidate ids are not unique")
    return candidates


class V3BacktestEngine(BacktestEngine):
    """Frozen long-or-cash V3 engine with monthly absolute-trend decisions."""

    def __init__(
        self,
        data: MarketData,
        portfolio: PortfolioConfig,
        risk: RiskConfig,
        protocol: dict[str, Any],
    ) -> None:
        super().__init__(data, portfolio, risk)
        self.protocol = protocol
        rules = protocol["signal_and_portfolio"]
        self.minimum_universe_count = int(rules["minimum_universe_count"])
        if self.minimum_universe_count != 100:
            raise ValueError("V3 minimum universe count mismatch")
        if not np.isclose(portfolio.max_position_weight, 0.02):
            raise ValueError("V3 maximum position weight mismatch")

    def _base_target_weights(self, candidate: V3Candidate) -> pd.DataFrame:
        if candidate.family != V3_FAMILY or candidate.rebalance != "M":
            raise ValueError("Unknown V3 candidate")
        own_return = (
            self.data.close / self.data.close.shift(candidate.asset_trend_lookback)
            - 1.0
        )
        eligible = (
            self.data.member
            & self.data.close.notna()
            & (self.data.raw_close >= self.portfolio.min_price)
            & (
                self.average_dollar_volume
                >= self.portfolio.min_average_dollar_volume
            )
            & own_return.notna()
        )
        positive = eligible & (own_return > 0.0)
        eligible_count = eligible.sum(axis=1)
        positive_count = positive.sum(axis=1)
        breadth = positive_count.div(eligible_count.replace(0, np.nan))

        benchmark_average = self.data.benchmark.rolling(
            candidate.benchmark_sma,
            min_periods=candidate.benchmark_sma,
        ).mean()
        active = (
            (eligible_count >= self.minimum_universe_count)
            & (breadth >= candidate.breadth_threshold)
            & (self.data.benchmark > benchmark_average)
        )
        selected = positive.mul(active, axis=0).astype(bool)
        counts = selected.sum(axis=1).replace(0, np.nan)
        weights = selected.astype(float).div(counts, axis=0)
        weights = weights.clip(upper=self.portfolio.max_position_weight)

        rebalance = self._rebalance_mask(self.data.close.index, "M")
        carried = weights.where(rebalance, np.nan).ffill().fillna(0.0)
        return carried.where(self.data.member & self.data.close.notna(), 0.0)

    def run(self, candidate: V3Candidate) -> BacktestResult:
        target_weights = self._base_target_weights(candidate)
        exposure = target_weights.sum(axis=1).clip(lower=0.0, upper=1.0)
        executed_weights = target_weights.shift(1).fillna(0.0)
        gross_returns = (
            executed_weights * self.asset_returns.fillna(0.0)
        ).sum(axis=1)
        turnover = target_weights.diff().abs().sum(axis=1).shift(1).fillna(0.0)
        cost_rate = (
            self.portfolio.commission_bps + self.portfolio.slippage_bps
        ) / 10_000.0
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
        [strategy.rename("strategy"), benchmark.rename("benchmark")],
        axis=1,
    ).dropna()
    if aligned.empty:
        return 0.0
    excess = aligned["strategy"] - aligned["benchmark"]
    deviation = float(excess.std(ddof=0))
    return (
        float(excess.mean() / deviation * np.sqrt(252.0))
        if deviation > 0.0
        else 0.0
    )


def _fold_row(
    result: BacktestResult,
    benchmark_returns: pd.Series,
    fold: ValidationFold,
) -> dict[str, Any]:
    dates = result.net_returns.index[
        (result.net_returns.index >= fold.start)
        & (result.net_returns.index <= fold.end)
    ]
    strategy_metrics = performance_metrics(
        result.net_returns.loc[dates],
        result.turnover.loc[dates],
        result.target_weights.loc[dates],
    )
    benchmark_metrics = performance_metrics(benchmark_returns.reindex(dates))
    return {
        "fold": fold.fold,
        "fold_start": fold.start.date().isoformat(),
        "fold_end": fold.end.date().isoformat(),
        "strategy_cagr": strategy_metrics["cagr"],
        "benchmark_cagr": benchmark_metrics["cagr"],
        "excess_cagr": strategy_metrics["cagr"] - benchmark_metrics["cagr"],
        "strategy_sharpe": strategy_metrics["sharpe"],
        "benchmark_sharpe": benchmark_metrics["sharpe"],
        "information_ratio": _information_ratio(
            result.net_returns.loc[dates],
            benchmark_returns.reindex(dates),
        ),
        "strategy_max_drawdown": strategy_metrics["max_drawdown"],
        "benchmark_max_drawdown": benchmark_metrics["max_drawdown"],
        "drawdown_improvement": (
            strategy_metrics["max_drawdown"]
            - benchmark_metrics["max_drawdown"]
        ),
        "annual_turnover": strategy_metrics["annual_turnover"],
        "entries": strategy_metrics["entries"],
    }


def run_v3_research(
    engine: V3BacktestEngine,
    validation: ValidationConfig,
    protocol: dict[str, Any],
) -> V3Outcome:
    boundary = protocol["data_boundary"]
    development_end = pd.Timestamp(boundary["development_data_end"])
    forbidden_start = pd.Timestamp(boundary["forbidden_for_selection_start"])
    if development_end >= forbidden_start:
        raise ValueError("Invalid V3 protocol boundary")
    if engine.data.close.index.max() > development_end:
        raise ValueError("V3 engine contains forbidden post-development data")

    candidates = generate_v3_candidates(protocol)
    folds = make_folds(engine.data.close.index, development_end, validation)
    development_start = folds[0].start
    benchmark_returns = engine.data.benchmark.pct_change(fill_method=None)
    candidate_by_id = {
        candidate.candidate_id: candidate for candidate in candidates
    }
    leaderboard_rows: list[dict[str, Any]] = []
    fold_rows: list[dict[str, Any]] = []

    for candidate in candidates:
        result = engine.run(candidate)
        rows: list[dict[str, Any]] = []
        for fold in folds:
            row = candidate.to_dict() | _fold_row(
                result,
                benchmark_returns,
                fold,
            )
            rows.append(row)
            fold_rows.append(row)
        information_ratios = np.array(
            [row["information_ratio"] for row in rows],
            dtype=float,
        )
        excess_cagrs = np.array(
            [row["excess_cagr"] for row in rows],
            dtype=float,
        )
        sharpes = np.array(
            [row["strategy_sharpe"] for row in rows],
            dtype=float,
        )
        turnovers = np.array(
            [row["annual_turnover"] for row in rows],
            dtype=float,
        )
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
                "median_information_ratio": float(
                    np.median(information_ratios)
                ),
                "worst_information_ratio": float(np.min(information_ratios)),
                "information_ratio_dispersion": float(
                    np.std(information_ratios)
                ),
                "median_excess_cagr": float(np.median(excess_cagrs)),
                "positive_excess_cagr_fold_rate": float(
                    np.mean(excess_cagrs > 0.0)
                ),
                "median_fold_sharpe": float(np.median(sharpes)),
                "median_annual_turnover": float(np.median(turnovers)),
                "validation_folds": len(folds),
            }
        )

    leaderboard = pd.DataFrame(leaderboard_rows).sort_values(
        ["selection_score", "median_information_ratio"],
        ascending=False,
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
    if len(leaderboard) != V3_CANDIDATE_COUNT:
        raise ValueError("V3 did not report every frozen candidate")
    status = (
        protocol["terminal_decision"]["pass"]
        if all(gate_checks.values())
        else protocol["terminal_decision"]["fail"]
    )
    return V3Outcome(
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
