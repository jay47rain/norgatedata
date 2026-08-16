from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import pandas as pd


@dataclass
class MarketData:
    close: pd.DataFrame
    raw_close: pd.DataFrame
    volume: pd.DataFrame
    member: pd.DataFrame
    benchmark: pd.Series
    source: str

    def validate(self) -> None:
        if self.close.empty:
            raise ValueError("No price data was loaded")
        if not self.close.index.is_monotonic_increasing:
            raise ValueError("Price index must be sorted")
        if self.close.columns.duplicated().any():
            raise ValueError("Duplicate symbols in price panel")
        for frame in (self.raw_close, self.volume, self.member):
            if not frame.index.equals(self.close.index) or not frame.columns.equals(self.close.columns):
                raise ValueError("All market-data matrices must be aligned")


@dataclass(frozen=True)
class Candidate:
    family: str
    lookback: int
    skip: int
    top_n: int
    trend_window: int
    rebalance: str

    @property
    def candidate_id(self) -> str:
        return (
            f"{self.family}__lb{self.lookback}__skip{self.skip}__"
            f"top{self.top_n}__trend{self.trend_window}__{self.rebalance}"
        ).replace("/", "-")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"candidate_id": self.candidate_id}


@dataclass
class BacktestResult:
    candidate: Candidate
    net_returns: pd.Series
    gross_returns: pd.Series
    turnover: pd.Series
    target_weights: pd.DataFrame
    exposure: pd.Series
