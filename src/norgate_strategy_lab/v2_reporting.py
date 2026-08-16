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
from .v2 import V2Outcome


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
        json.dumps(_safe(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _canonical_hash(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def write_v2_report(
    outcome: V2Outcome,
    data: MarketData,
    config: LabConfig,
    preregistration_path: str | Path,
    seal_manifest_path: str | Path,
    output_root: str | Path = "artifacts",
) -> tuple[Path, dict]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(output_root) / f"v2_research_{stamp}"
    output_dir.mkdir(parents=True, exist_ok=False)

    outcome.leaderboard.to_csv(
        output_dir / "leaderboard.csv", index=False, encoding="utf-8-sig"
    )
    outcome.fold_metrics.to_csv(
        output_dir / "fold_metrics.csv", index=False, encoding="utf-8-sig"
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
    curve.to_csv(output_dir / "development_equity.csv", encoding="utf-8-sig")

    preregistration_bytes = Path(preregistration_path).read_bytes()
    protocol_hash = sha256(preregistration_bytes).hexdigest()
    candidate_core = {
        "protocol_hash": protocol_hash,
        "candidate": outcome.selected.to_dict(),
    }
    candidate_hash = _canonical_hash(candidate_core)
    sealed_for_forward = outcome.status == "FORWARD_OBSERVATION_CANDIDATE"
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
        "forbidden_for_selection_start": outcome.protocol["forbidden_for_selection_start"],
        "forward_observation_start": outcome.protocol["forward_observation_start"],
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
    _write_json(Path(seal_manifest_path), candidate_manifest)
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
    }
    _write_json(output_dir / "run_manifest.json", run_manifest)

    best = outcome.leaderboard.iloc[0]
    lines = [
        "# Norgate US Equities V2 Development Report",
        "",
        f"- Status: **{outcome.status}**",
        f"- Protocol: {outcome.protocol['protocol_id']}",
        f"- Data used for selection: {outcome.development_start.date()} through {outcome.development_end.date()}",
        "- Post-2024 data used for selection: no",
        f"- Symbols: {len(data.close.columns)}",
        f"- Preregistered candidates: {len(outcome.leaderboard)}",
        f"- Selected family: {outcome.selected.family}",
        f"- Top count / trend: {outcome.selected.top_n} / {outcome.selected.trend_window}",
        f"- Median information ratio: {float(best['median_information_ratio']):.3f}",
        f"- Worst information ratio: {float(best['worst_information_ratio']):.3f}",
        f"- Positive excess-CAGR fold rate: {float(best['positive_excess_cagr_fold_rate']):.1%}",
        f"- Median annual turnover: {float(best['median_annual_turnover']):.2f}x",
        "",
        "## Gate checks",
        "",
    ]
    lines.extend(f"- {name}: {passed}" for name, passed in outcome.gate_checks.items())
    lines.extend(
        [
            "",
            "This report is development-only. It does not authorize paper or live orders.",
            "The consumed 2025-2026 V1 holdout was not loaded for V2 selection.",
            "",
        ]
    )
    (output_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return output_dir, candidate_manifest
