from __future__ import annotations

from pathlib import Path
import csv
import json

import pandas as pd

from .engine import performance_metrics
from .models import MarketData
from .v2 import V2BacktestEngine, V2Candidate
from .v2_reporting import _canonical_hash


LEDGER_FIELDS = [
    "protocol_id",
    "candidate_hash",
    "as_of_date",
    "forward_start",
    "observation_days",
    "strategy_total_return",
    "benchmark_total_return",
    "strategy_sharpe",
    "benchmark_sharpe",
    "max_drawdown",
    "gross_exposure",
    "status",
    "mode",
    "order_authorized",
]


def load_candidate_manifest(path: str | Path) -> dict:
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    core = {
        "protocol_hash": manifest["protocol_hash"],
        "candidate": manifest["candidate"],
    }
    if _canonical_hash(core) != manifest["candidate_hash"]:
        raise ValueError("V2 candidate manifest hash mismatch")
    return manifest


def _append_unique(path: Path, row: dict) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("w", newline="", encoding="utf-8") as handle:
            csv.DictWriter(handle, fieldnames=LEDGER_FIELDS).writeheader()
    with path.open("r", newline="", encoding="utf-8") as handle:
        existing = list(csv.DictReader(handle))
    duplicate = any(
        item["candidate_hash"] == row["candidate_hash"]
        and item["as_of_date"] == row["as_of_date"]
        for item in existing
    )
    if duplicate:
        return False
    with path.open("a", newline="", encoding="utf-8") as handle:
        csv.DictWriter(handle, fieldnames=LEDGER_FIELDS).writerow(row)
    return True


def record_forward_snapshot(
    manifest: dict,
    data: MarketData,
    engine: V2BacktestEngine,
    ledger_path: str | Path,
) -> tuple[dict, bool]:
    if not manifest.get("sealed_for_forward", False):
        return {
            "status": "NO_SEALED_FORWARD_CANDIDATE",
            "order_authorized": False,
        }, False
    candidate_payload = manifest["candidate"]
    candidate = V2Candidate(
        family=candidate_payload["family"],
        top_n=int(candidate_payload["top_n"]),
        trend_window=int(candidate_payload["trend_window"]),
        rebalance=candidate_payload["rebalance"],
    )
    result = engine.run(candidate)
    forward_start = pd.Timestamp(manifest["forward_observation_start"])
    as_of = data.close.index.max()
    dates = result.net_returns.index[
        (result.net_returns.index >= forward_start) & (result.net_returns.index <= as_of)
    ]
    if len(dates) == 0:
        row = {
            "protocol_id": manifest["protocol_id"],
            "candidate_hash": manifest["candidate_hash"],
            "as_of_date": as_of.date().isoformat(),
            "forward_start": forward_start.date().isoformat(),
            "observation_days": 0,
            "strategy_total_return": 0.0,
            "benchmark_total_return": 0.0,
            "strategy_sharpe": 0.0,
            "benchmark_sharpe": 0.0,
            "max_drawdown": 0.0,
            "gross_exposure": float(result.exposure.loc[as_of]),
            "status": "WAITING_FOR_FORWARD_DATA",
            "mode": "FORWARD_OBSERVATION_ONLY",
            "order_authorized": False,
        }
    else:
        strategy_metrics = performance_metrics(result.net_returns.reindex(dates))
        benchmark_returns = data.benchmark.pct_change(fill_method=None).reindex(dates)
        benchmark_metrics = performance_metrics(benchmark_returns)
        row = {
            "protocol_id": manifest["protocol_id"],
            "candidate_hash": manifest["candidate_hash"],
            "as_of_date": as_of.date().isoformat(),
            "forward_start": forward_start.date().isoformat(),
            "observation_days": len(dates),
            "strategy_total_return": strategy_metrics["total_return"],
            "benchmark_total_return": benchmark_metrics["total_return"],
            "strategy_sharpe": strategy_metrics["sharpe"],
            "benchmark_sharpe": benchmark_metrics["sharpe"],
            "max_drawdown": strategy_metrics["max_drawdown"],
            "gross_exposure": float(result.exposure.loc[as_of]),
            "status": "FORWARD_OBSERVATION_ACTIVE",
            "mode": "FORWARD_OBSERVATION_ONLY",
            "order_authorized": False,
        }
    appended = _append_unique(Path(ledger_path), row)
    return row, appended
