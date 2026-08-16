from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import re

import pandas as pd

from ..config import DataConfig
from ..models import MarketData


class NorgateUnavailableError(RuntimeError):
    """Raised when the local Norgate Data service cannot be used."""


def _import_norgate():
    try:
        import norgatedata
    except ImportError as exc:
        raise NorgateUnavailableError(
            "The norgatedata package is not installed. Run setup first."
        ) from exc
    return norgatedata


def _column_key(name: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _find_column(frame: pd.DataFrame, *keys: str) -> object | None:
    normalized = {_column_key(column): column for column in frame.columns}
    for key in keys:
        if key in normalized:
            return normalized[key]
    for normalized_name, original in normalized.items():
        if any(key in normalized_name for key in keys):
            return original
    return None


def _normalize_index(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    date_column = _find_column(result, "date")
    if date_column is not None:
        result = result.set_index(date_column)
    result.index = pd.to_datetime(result.index).tz_localize(None)
    result = result[~result.index.duplicated(keep="last")].sort_index()
    return result


@dataclass
class NorgateProvider:
    config: DataConfig
    workers: int = 8

    def doctor(self) -> dict:
        nd = _import_norgate()
        running = bool(nd.status())
        result = {
            "package_version": getattr(nd, "__version__", "unknown"),
            "updater_running": running,
            "databases": [],
            "watchlist_available": False,
            "watchlist_symbol_count": 0,
        }
        if not running:
            return result
        result["databases"] = list(nd.databases())
        watchlists = list(nd.watchlists())
        result["watchlist_available"] = self.config.watchlist in watchlists
        if result["watchlist_available"]:
            result["watchlist_symbol_count"] = len(nd.watchlist_symbols(self.config.watchlist))
        return result

    def _cache_path(self, symbol: str) -> Path:
        digest = sha256(symbol.encode("utf-8")).hexdigest()[:16]
        start = self.config.start_date.replace("-", "")
        end = (self.config.end_date or "latest").replace("-", "")
        index_digest = sha256(self.config.index_name.encode("utf-8")).hexdigest()[:8]
        return Path(self.config.cache_dir) / f"{digest}_{start}_{end}_{index_digest}.pkl"

    def _call_args(self) -> dict[str, str]:
        args = {"start_date": self.config.start_date}
        if self.config.end_date:
            args["end_date"] = self.config.end_date
        return args

    def _fetch_symbol(self, symbol: str) -> pd.DataFrame | None:
        cache_path = self._cache_path(symbol)
        if cache_path.exists():
            return pd.read_pickle(cache_path)

        nd = _import_norgate()
        args = self._call_args()
        price = nd.price_timeseries(
            symbol,
            stock_price_adjustment_setting=nd.StockPriceAdjustmentType.TOTALRETURN,
            padding_setting=nd.PaddingType.NONE,
            timeseriesformat="pandas-dataframe",
            **args,
        )
        if price is None or len(price) == 0:
            return None
        price = _normalize_index(price)

        membership = nd.index_constituent_timeseries(
            symbol,
            self.config.index_name,
            padding_setting=nd.PaddingType.NONE,
            timeseriesformat="pandas-dataframe",
            **args,
        )
        membership = _normalize_index(membership) if membership is not None else pd.DataFrame()

        close_col = _find_column(price, "close")
        raw_close_col = _find_column(price, "unadjustedclose") or close_col
        volume_col = _find_column(price, "volume")
        if close_col is None:
            raise ValueError(f"Norgate returned no Close column for {symbol}")

        if membership.empty:
            member = pd.Series(False, index=price.index)
        else:
            membership_col = _find_column(membership, "indexconstituent", "constituent")
            if membership_col is None and len(membership.columns) == 1:
                membership_col = membership.columns[0]
            if membership_col is None:
                raise ValueError(f"Cannot identify index-membership column for {symbol}")
            member = membership[membership_col].reindex(price.index).fillna(0).astype(bool)

        frame = pd.DataFrame(
            {
                "close": pd.to_numeric(price[close_col], errors="coerce"),
                "raw_close": pd.to_numeric(price[raw_close_col], errors="coerce"),
                "volume": (
                    pd.to_numeric(price[volume_col], errors="coerce")
                    if volume_col is not None
                    else 0.0
                ),
                "member": member,
            },
            index=price.index,
        )
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_pickle(cache_path)
        return frame

    def _fetch_benchmark(self) -> pd.Series:
        nd = _import_norgate()
        price = nd.price_timeseries(
            self.config.benchmark_symbol,
            stock_price_adjustment_setting=nd.StockPriceAdjustmentType.TOTALRETURN,
            padding_setting=nd.PaddingType.NONE,
            timeseriesformat="pandas-dataframe",
            **self._call_args(),
        )
        if price is None or len(price) == 0:
            return pd.Series(dtype=float, name=self.config.benchmark_symbol)
        price = _normalize_index(price)
        close_col = _find_column(price, "close")
        if close_col is None:
            return pd.Series(dtype=float, name=self.config.benchmark_symbol)
        return pd.to_numeric(price[close_col], errors="coerce").rename(self.config.benchmark_symbol)

    def load(self) -> MarketData:
        nd = _import_norgate()
        if not nd.status():
            raise NorgateUnavailableError(
                "Norgate Data Updater is not running. Open it, finish Update, then retry."
            )
        try:
            symbols = sorted(set(nd.watchlist_symbols(self.config.watchlist)))
        except ValueError as exc:
            raise NorgateUnavailableError(
                f"Watchlist '{self.config.watchlist}' is unavailable. Check NDU Watchlist Library."
            ) from exc
        if self.config.max_symbols > 0:
            symbols = symbols[: self.config.max_symbols]
        if not symbols:
            raise NorgateUnavailableError(f"Watchlist '{self.config.watchlist}' is empty")

        frames: dict[str, pd.DataFrame] = {}
        failures: dict[str, str] = {}
        empty_symbols: list[str] = []
        with ThreadPoolExecutor(max_workers=max(1, self.workers)) as executor:
            futures = {executor.submit(self._fetch_symbol, symbol): symbol for symbol in symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    frame = future.result()
                    if frame is not None:
                        frames[symbol] = frame
                    else:
                        empty_symbols.append(symbol)
                except Exception as exc:  # keep batch progress; expose failures in manifest
                    failures[symbol] = f"{type(exc).__name__}: {exc}"
        if not frames:
            details = next(iter(failures.values()), "no usable series")
            raise NorgateUnavailableError(f"No Norgate symbols loaded: {details}")

        cache_root = Path(self.config.cache_dir)
        cache_root.mkdir(parents=True, exist_ok=True)
        (cache_root / "last_load_manifest.json").write_text(
            json.dumps(
                {
                    "requested": len(symbols),
                    "loaded": len(frames),
                    "failed_count": len(failures),
                    "empty_count": len(empty_symbols),
                    "empty_symbols": sorted(empty_symbols),
                    "failures": failures,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        close = pd.concat({symbol: frame["close"] for symbol, frame in frames.items()}, axis=1)
        index = close.index.sort_values()
        columns = close.columns.sort_values()
        close = close.reindex(index=index, columns=columns).astype(float)

        def matrix(field: str, fill_value: float | bool | None = None) -> pd.DataFrame:
            result = pd.concat(
                {symbol: frame[field] for symbol, frame in frames.items()}, axis=1
            ).reindex(index=index, columns=columns)
            return result.fillna(fill_value) if fill_value is not None else result

        data = MarketData(
            close=close,
            raw_close=matrix("raw_close").astype(float),
            volume=matrix("volume", 0.0).astype(float),
            member=matrix("member", False).astype(bool),
            benchmark=self._fetch_benchmark().reindex(index),
            source="norgate",
        )
        data.validate()
        return data
