from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import SearchConfig, ValidationConfig
from .engine import BacktestEngine, performance_metrics
from .models import BacktestResult, Candidate


@dataclass(frozen=True)
class ValidationFold:
    fold: int
    start: pd.Timestamp
    end: pd.Timestamp


@dataclass
class ResearchOutcome:
    selected: Candidate
    selected_result: BacktestResult
    leaderboard: pd.DataFrame
    fold_metrics: pd.DataFrame
    selection_end: pd.Timestamp
    holdout_start: pd.Timestamp
    selection_metrics: dict
    holdout_metrics: dict
    holdout_benchmark_metrics: dict
    status: str


def generate_candidates(config: SearchConfig) -> list[Candidate]:
    candidates: list[Candidate] = []
    for family in config.families:
        if family == "momentum":
            parameter_pairs = [
                (lookback, skip)
                for lookback in config.momentum_lookbacks
                for skip in config.momentum_skips
                if lookback > skip
            ]
        elif family == "low_volatility":
            parameter_pairs = [(lookback, 0) for lookback in config.low_volatility_lookbacks]
        elif family == "short_term_reversal":
            parameter_pairs = [(lookback, 0) for lookback in config.reversal_lookbacks]
        else:
            raise ValueError(f"Unsupported family in config: {family}")
        for lookback, skip in parameter_pairs:
            for top_n in config.top_counts:
                for trend_window in config.trend_windows:
                    for rebalance in config.rebalance_frequencies:
                        candidates.append(
                            Candidate(
                                family=family,
                                lookback=lookback,
                                skip=skip,
                                top_n=top_n,
                                trend_window=trend_window,
                                rebalance=rebalance,
                            )
                        )
    return candidates


def _holdout_boundary(index: pd.DatetimeIndex, holdout_years: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    final_year = int(index.max().year)
    holdout_start = pd.Timestamp(year=final_year - holdout_years + 1, month=1, day=1)
    selection_dates = index[index < holdout_start]
    if len(selection_dates) == 0:
        raise ValueError("Not enough history before the requested holdout")
    return selection_dates.max(), holdout_start


def make_folds(
    index: pd.DatetimeIndex,
    selection_end: pd.Timestamp,
    config: ValidationConfig,
) -> list[ValidationFold]:
    usable = index[index <= selection_end]
    first_test_year = int(usable.min().year) + config.warmup_years
    final_year = int(selection_end.year)
    folds: list[ValidationFold] = []
    fold_number = 1
    for start_year in range(first_test_year, final_year + 1, config.test_years):
        start = pd.Timestamp(year=start_year, month=1, day=1)
        end = min(
            pd.Timestamp(year=start_year + config.test_years - 1, month=12, day=31),
            selection_end,
        )
        count = int(((usable >= start) & (usable <= end)).sum())
        if count >= config.minimum_test_days:
            folds.append(ValidationFold(fold=fold_number, start=start, end=end))
            fold_number += 1
    if len(folds) < 2:
        raise ValueError("Need at least two validation folds; increase history or shorten fold settings")
    return folds


def _slice_result_metrics(result: BacktestResult, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    mask = (result.net_returns.index >= start) & (result.net_returns.index <= end)
    dates = result.net_returns.index[mask]
    return performance_metrics(
        result.net_returns.loc[dates],
        result.turnover.loc[dates],
        result.target_weights.loc[dates],
    )


def run_research(
    engine: BacktestEngine,
    search: SearchConfig,
    validation: ValidationConfig,
) -> ResearchOutcome:
    candidates = generate_candidates(search)
    selection_end, holdout_start = _holdout_boundary(engine.data.close.index, validation.holdout_years)
    folds = make_folds(engine.data.close.index, selection_end, validation)
    leaderboard_rows: list[dict] = []
    fold_rows: list[dict] = []
    candidate_by_id = {candidate.candidate_id: candidate for candidate in candidates}

    for candidate in candidates:
        result = engine.run(candidate)
        candidate_fold_rows = []
        for fold in folds:
            metrics = _slice_result_metrics(result, fold.start, fold.end)
            row = candidate.to_dict() | {
                "fold": fold.fold,
                "fold_start": fold.start.date().isoformat(),
                "fold_end": fold.end.date().isoformat(),
            } | metrics
            fold_rows.append(row)
            candidate_fold_rows.append(row)

        sharpes = np.array([row["sharpe"] for row in candidate_fold_rows], dtype=float)
        calmars = np.array([row["calmar"] for row in candidate_fold_rows], dtype=float)
        drawdowns = np.array([row["max_drawdown"] for row in candidate_fold_rows], dtype=float)
        score = (
            float(np.median(sharpes))
            - 0.35 * float(np.std(sharpes))
            + 0.15 * float(np.min(sharpes))
            + 0.05 * float(np.median(calmars))
        )
        leaderboard_rows.append(
            candidate.to_dict()
            | {
                "robustness_score": score,
                "median_fold_sharpe": float(np.median(sharpes)),
                "worst_fold_sharpe": float(np.min(sharpes)),
                "sharpe_dispersion": float(np.std(sharpes)),
                "median_fold_calmar": float(np.median(calmars)),
                "worst_fold_drawdown": float(np.min(drawdowns)),
                "validation_folds": len(folds),
            }
        )

    leaderboard = pd.DataFrame(leaderboard_rows).sort_values(
        ["robustness_score", "median_fold_sharpe"], ascending=False
    ).reset_index(drop=True)
    leaderboard.insert(0, "rank", np.arange(1, len(leaderboard) + 1))
    fold_metrics = pd.DataFrame(fold_rows)
    selected_id = str(leaderboard.iloc[0]["candidate_id"])
    selected = candidate_by_id[selected_id]
    # Re-run only the winner so large weight matrices from losing candidates are not retained.
    selected_result = engine.run(selected)

    selection_mask = selected_result.net_returns.index <= selection_end
    holdout_mask = selected_result.net_returns.index >= holdout_start
    selection_metrics = performance_metrics(
        selected_result.net_returns.loc[selection_mask],
        selected_result.turnover.loc[selection_mask],
        selected_result.target_weights.loc[selection_mask],
    )
    holdout_metrics = performance_metrics(
        selected_result.net_returns.loc[holdout_mask],
        selected_result.turnover.loc[holdout_mask],
        selected_result.target_weights.loc[holdout_mask],
    )
    benchmark_returns = engine.data.benchmark.pct_change(fill_method=None)
    holdout_benchmark_metrics = performance_metrics(
        benchmark_returns.loc[benchmark_returns.index >= holdout_start]
    )
    best = leaderboard.iloc[0]
    status = "REJECTED"
    if (
        best["median_fold_sharpe"] > 0.5
        and best["worst_fold_sharpe"] > -0.25
        and holdout_metrics["sharpe"] >= holdout_benchmark_metrics["sharpe"]
        and holdout_metrics["max_drawdown"] > -0.35
    ):
        status = "PROMISING_RESEARCH_ONLY"

    return ResearchOutcome(
        selected=selected,
        selected_result=selected_result,
        leaderboard=leaderboard,
        fold_metrics=fold_metrics,
        selection_end=selection_end,
        holdout_start=holdout_start,
        selection_metrics=selection_metrics,
        holdout_metrics=holdout_metrics,
        holdout_benchmark_metrics=holdout_benchmark_metrics,
        status=status,
    )
