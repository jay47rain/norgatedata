from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..models import MarketData


@dataclass
class SyntheticProvider:
    start_date: str = "2005-01-03"
    end_date: str = "2025-12-31"
    symbols: int = 80
    seed: int = 20260816

    def load(self) -> MarketData:
        rng = np.random.default_rng(self.seed)
        dates = pd.bdate_range(self.start_date, self.end_date)
        names = [f"S{i:03d}" for i in range(self.symbols)]
        n_dates, n_symbols = len(dates), len(names)

        market = rng.normal(0.00025, 0.009, n_dates)
        shocks = rng.normal(0.0, 0.014, (n_dates, n_symbols))
        persistent = np.zeros_like(shocks)
        for day in range(1, n_dates):
            persistent[day] = 0.94 * persistent[day - 1] + 0.06 * shocks[day - 1]
        quality = rng.normal(0.00005, 0.00012, n_symbols)
        returns = 0.45 * market[:, None] + 0.18 * persistent + shocks + quality
        returns = np.clip(returns, -0.85, 0.35)

        member = np.zeros((n_dates, n_symbols), dtype=bool)
        for idx in range(n_symbols):
            start_offset = int(rng.integers(0, min(750, max(1, n_dates // 4))))
            end_offset = n_dates
            if idx % 7 == 0:
                end_offset = int(rng.integers(max(start_offset + 500, n_dates // 2), n_dates))
                returns[end_offset - 1, idx] = -0.55
            member[start_offset:end_offset, idx] = True

        prices = 25.0 * np.exp(np.cumsum(np.log1p(returns), axis=0))
        prices[~member] = np.nan
        volumes = rng.lognormal(mean=14.8, sigma=0.55, size=(n_dates, n_symbols))
        volumes[~member] = np.nan

        close = pd.DataFrame(prices, index=dates, columns=names)
        volume = pd.DataFrame(volumes, index=dates, columns=names)
        member_frame = pd.DataFrame(member, index=dates, columns=names)
        benchmark = pd.Series(
            100.0 * np.exp(np.cumsum(np.log1p(market))),
            index=dates,
            name="SYNTHETIC_BENCHMARK",
        )
        data = MarketData(
            close=close,
            raw_close=close.copy(),
            volume=volume,
            member=member_frame,
            benchmark=benchmark,
            source="synthetic",
        )
        data.validate()
        return data
