from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json
import math

import numpy as np
import pandas as pd

from .config import LabConfig
from .models import MarketData
from .v3 import V3Outcome
from .v3_one_shot import file_sha256


def _safe(value):
    if isinstance(value, dict):
        return {str(key): _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_safe(payload), ensure_ascii=False, indent=2) + chr(10),
        encoding="utf-8",
    )


def _canonical_hash(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def write_v3_report(
    outcome: V3Outcome,
    data: MarketData,
    config: LabConfig,
    preregistration_path: str | Path,
    result_manifest_path: str | Path,
    output_root: str | Path = "artifacts",
) -> tuple[Path, dict]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(output_root) / f"v3_research_{stamp}"
    output_dir.mkdir(parents=True, exist_ok=False)

    outcome.leaderboard.to_csv(
        output_dir / "leaderboard.csv",
        index=False,
        encoding="utf-8-sig",
    )
    outcome.fold_metrics.to_csv(
        output_dir / "fold_metrics.csv",
        index=False,
        encoding="utf-8-sig",
    )
    result = outcome.selected_result
    dates = result.net_returns.index[
        (result.net_returns.index >= outcome.development_start)
        & (result.net_returns.index <= outcome.development_end)
    ]
    benchmark_returns = data.benchmark.pct_change(fill_method=None).reindex(dates)
    curve = pd.DataFrame(
        {
            "net_return": result.net_returns.reindex(dates),
            "turnover": result.turnover.reindex(dates),
            "exposure": result.exposure.reindex(dates),
            "strategy_equity": config.portfolio.initial_capital
            * (1.0 + result.net_returns.reindex(dates).fillna(0.0)).cumprod(),
            "benchmark_equity": config.portfolio.initial_capital
            * (1.0 + benchmark_returns.fillna(0.0)).cumprod(),
        }
    )
    curve.index.name = "date"
    curve.to_csv(
        output_dir / "development_equity.csv",
        encoding="utf-8-sig",
    )

    protocol_hash = file_sha256(preregistration_path)
    candidate_core = {
        "protocol_hash": protocol_hash,
        "candidate": outcome.selected.to_dict(),
    }
    candidate_hash = _canonical_hash(candidate_core)
    pass_status = outcome.protocol["terminal_decision"]["pass"]
    sealed_for_forward = outcome.status == pass_status
    boundary = outcome.protocol["data_boundary"]
    candidate_manifest = {
        "schema_version": 1,
        "protocol_id": outcome.protocol["protocol_id"],
        "protocol_hash": protocol_hash,
        "candidate_hash": candidate_hash,
        "sealed_at": datetime.now(),
        "sealed_for_forward": sealed_for_forward,
        "status": outcome.status,
        "candidate": outcome.selected.to_dict(),
        "development_data_start": outcome.development_start,
        "development_data_end": outcome.development_end,
        "forbidden_for_selection_start": boundary[
            "forbidden_for_selection_start"
        ],
        "earliest_forward_observation_start": boundary[
            "earliest_forward_observation_start"
        ],
        "candidate_count_reported": len(outcome.leaderboard),
        "development_metrics": outcome.development_metrics,
        "benchmark_development_metrics": outcome.benchmark_development_metrics,
        "gate_checks": outcome.gate_checks,
        "execution_authority": {
            "mode": "FORWARD_OBSERVATION_ONLY",
            "paper_orders_enabled": False,
            "live_orders_enabled": False,
            "order_authorized": False,
        },
    }
    candidate_manifest = _safe(candidate_manifest)
    _write_json(Path(result_manifest_path), candidate_manifest)
    _write_json(output_dir / "candidate_manifest.json", candidate_manifest)

    run_manifest = {
        "created_at": datetime.now(),
        "source": data.source,
        "actual_data_start": data.close.index.min(),
        "actual_data_end": data.close.index.max(),
        "development_boundary": outcome.development_end,
        "post_2024_data_read_for_selection": False,
        "symbol_count": len(data.close.columns),
        "candidate_count": len(outcome.leaderboard),
        "config": asdict(config),
        "protocol_hash": protocol_hash,
        "order_authorized": False,
    }
    _write_json(output_dir / "run_manifest.json", run_manifest)

    best = outcome.leaderboard.iloc[0]
    lines = [
        "# Norgate US Equities V3 Development Report",
        "",
        f"- Status: **{outcome.status}**",
        f"- Protocol: {outcome.protocol['protocol_id']}",
        (
            "- Data used for selection: "
            f"{outcome.development_start.date()} through "
            f"{outcome.development_end.date()}"
        ),
        "- Post-2024 data used for selection: no",
        f"- Symbols: {len(data.close.columns)}",
        f"- Preregistered candidates reported: {len(outcome.leaderboard)}",
        f"- Selected candidate: {outcome.selected.candidate_id}",
        (
            "- Median information ratio: "
            f"{float(best['median_information_ratio']):.3f}"
        ),
        (
            "- Worst information ratio: "
            f"{float(best['worst_information_ratio']):.3f}"
        ),
        (
            "- Positive excess-CAGR fold rate: "
            f"{float(best['positive_excess_cagr_fold_rate']):.1%}"
        ),
        (
            "- Median annual turnover: "
            f"{float(best['median_annual_turnover']):.2f}x"
        ),
        "",
        "## Gate checks",
        "",
    ]
    lines.extend(
        f"- {name}: {passed}" for name, passed in outcome.gate_checks.items()
    )
    lines.extend(
        [
            "",
            (
                "This is a one-shot development result. It does not authorize "
                "paper or live orders."
            ),
            "Post-2024 data was not loaded for V3 selection.",
            "",
        ]
    )
    (output_dir / "report.md").write_text(
        chr(10).join(lines),
        encoding="utf-8",
    )
    return output_dir, candidate_manifest