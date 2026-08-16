from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib


@dataclass(frozen=True)
class DataConfig:
    provider: str = "norgate"
    watchlist: str = "S&P 500 Current & Past"
    index_name: str = "S&P 500"
    benchmark_symbol: str = "SPY"
    start_date: str = "2000-01-01"
    end_date: str = ""
    max_symbols: int = 0
    cache_dir: str = "data/cache"


@dataclass(frozen=True)
class PortfolioConfig:
    initial_capital: float = 100_000.0
    min_price: float = 5.0
    min_average_dollar_volume: float = 20_000_000.0
    liquidity_window: int = 20
    max_position_weight: float = 0.10
    commission_bps: float = 1.0
    slippage_bps: float = 4.0


@dataclass(frozen=True)
class ValidationConfig:
    holdout_years: int = 2
    warmup_years: int = 5
    test_years: int = 2
    minimum_test_days: int = 200


@dataclass(frozen=True)
class SearchConfig:
    families: tuple[str, ...] = (
        "momentum",
        "low_volatility",
        "short_term_reversal",
    )
    top_counts: tuple[int, ...] = (10, 20, 40)
    trend_windows: tuple[int, ...] = (100, 200)
    rebalance_frequencies: tuple[str, ...] = ("W-FRI", "M")
    momentum_lookbacks: tuple[int, ...] = (63, 126, 252)
    momentum_skips: tuple[int, ...] = (0, 21)
    low_volatility_lookbacks: tuple[int, ...] = (63, 126)
    reversal_lookbacks: tuple[int, ...] = (5, 10, 20)


@dataclass(frozen=True)
class RiskConfig:
    target_volatility: float = 0.15
    maximum_gross_exposure: float = 1.0
    minimum_gross_exposure: float = 0.25
    volatility_window: int = 20
    maximum_drawdown_stop: float = 0.25


@dataclass(frozen=True)
class LabConfig:
    data: DataConfig = field(default_factory=DataConfig)
    portfolio: PortfolioConfig = field(default_factory=PortfolioConfig)
    validation: ValidationConfig = field(default_factory=ValidationConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)


def _coerce_tuples(values: dict) -> dict:
    return {key: tuple(value) if isinstance(value, list) else value for key, value in values.items()}


def load_config(path: str | Path) -> LabConfig:
    config_path = Path(path)
    with config_path.open("rb") as handle:
        raw = tomllib.load(handle)
    return LabConfig(
        data=DataConfig(**raw.get("data", {})),
        portfolio=PortfolioConfig(**raw.get("portfolio", {})),
        validation=ValidationConfig(**raw.get("validation", {})),
        search=SearchConfig(**_coerce_tuples(raw.get("search", {}))),
        risk=RiskConfig(**raw.get("risk", {})),
    )
