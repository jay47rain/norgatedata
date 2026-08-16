from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import json
import math

import numpy as np
import pandas as pd

from .config import LabConfig
from .models import MarketData
from .validation import ResearchOutcome


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(_json_safe(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _fmt_pct(value: float) -> str:
    return f"{value:.2%}"


def _fmt_num(value: float) -> str:
    return f"{value:.2f}"


def _latest_targets(outcome: ResearchOutcome) -> pd.DataFrame:
    weights = outcome.selected_result.target_weights
    if weights.empty:
        return pd.DataFrame()
    current = weights.iloc[-1].fillna(0.0)
    previous = weights.iloc[-2].fillna(0.0) if len(weights) > 1 else current * 0.0
    symbols = current.index[(current.abs() > 1e-12) | (previous.abs() > 1e-12)]
    rows = []
    for symbol in symbols:
        old = float(previous[symbol])
        new = float(current[symbol])
        if old <= 1e-12 and new > 1e-12:
            action = "BUY"
        elif old > 1e-12 and new <= 1e-12:
            action = "SELL"
        elif new > old + 1e-6:
            action = "INCREASE"
        elif new < old - 1e-6:
            action = "DECREASE"
        else:
            action = "HOLD"
        rows.append(
            {
                "strategy_status": outcome.status,
                "mode": "SIMULATION_ONLY",
                "order_authorized": False,
                "signal_date": weights.index[-1].date().isoformat(),
                "execution_timing": "next_market_session_if_simulating",
                "symbol": symbol,
                "action": action,
                "previous_target_weight": old,
                "target_weight": new,
                "weight_change": new - old,
            }
        )
    return pd.DataFrame(rows).sort_values(["action", "target_weight"], ascending=[True, False])


def write_report(
    outcome: ResearchOutcome,
    data: MarketData,
    config: LabConfig,
    output_root: str | Path = "artifacts",
) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(output_root) / f"research_{stamp}"
    output_dir.mkdir(parents=True, exist_ok=False)

    outcome.leaderboard.to_csv(output_dir / "leaderboard.csv", index=False, encoding="utf-8-sig")
    outcome.fold_metrics.to_csv(output_dir / "fold_metrics.csv", index=False, encoding="utf-8-sig")

    result = outcome.selected_result
    benchmark_returns = data.benchmark.pct_change(fill_method=None).reindex(result.net_returns.index)
    equity_curve = pd.DataFrame(
        {
            "net_return": result.net_returns,
            "gross_return": result.gross_returns,
            "turnover": result.turnover,
            "exposure": result.exposure,
            "strategy_equity": config.portfolio.initial_capital * (1.0 + result.net_returns).cumprod(),
            "benchmark_equity": config.portfolio.initial_capital
            * (1.0 + benchmark_returns.fillna(0.0)).cumprod(),
        }
    )
    equity_curve.index.name = "date"
    equity_curve.to_csv(output_dir / "equity_curve.csv", encoding="utf-8-sig")

    targets = _latest_targets(outcome)
    targets.to_csv(output_dir / "latest_targets.csv", index=False, encoding="utf-8-sig")

    selected_payload = {
        "status": outcome.status,
        "strategy": outcome.selected.to_dict(),
        "selection_period_end": outcome.selection_end,
        "sealed_holdout_start": outcome.holdout_start,
        "selection_metrics": outcome.selection_metrics,
        "holdout_metrics": outcome.holdout_metrics,
        "holdout_benchmark_metrics": outcome.holdout_benchmark_metrics,
        "execution": {
            "mode": "RESEARCH_AND_SIMULATION_TARGETS_ONLY",
            "signal_observed_at": "market_close",
            "assumed_execution": "next_market_session",
            "paper_orders_enabled": False,
            "live_broker_orders_enabled": False,
        },
    }
    _write_json(output_dir / "selected_strategy.json", selected_payload)

    manifest = {
        "created_at": datetime.now(),
        "source": data.source,
        "date_start": data.close.index.min(),
        "date_end": data.close.index.max(),
        "symbol_count": len(data.close.columns),
        "candidate_count": len(outcome.leaderboard),
        "config": asdict(config),
        "lookahead_guards": [
            "historical_index_membership",
            "delisted_symbols_in_watchlist",
            "next_session_weight_lag",
            "current_fundamentals_excluded",
            "final_two_calendar_year_holdout",
        ],
    }
    _write_json(output_dir / "run_manifest.json", manifest)

    best = outcome.leaderboard.iloc[0]
    benchmark_metrics = outcome.holdout_benchmark_metrics
    lines = [
        "# Norgate 美股策略研究報告",
        "",
        f"- 結論狀態：**{outcome.status}**",
        f"- 資料來源：{data.source}",
        f"- 範圍：{data.close.index.min().date()} 至 {data.close.index.max().date()}",
        f"- 股票數：{len(data.close.columns)}",
        f"- 候選策略數：{len(outcome.leaderboard)}",
        f"- 選擇期截止：{outcome.selection_end.date()}",
        f"- 未參與選擇的 holdout：{outcome.holdout_start.date()} 起",
        "",
        "## 入選策略",
        "",
        f"- 家族：{outcome.selected.family}",
        f"- lookback / skip：{outcome.selected.lookback} / {outcome.selected.skip} 個交易日",
        f"- 持股數：{outcome.selected.top_n}",
        f"- 趨勢濾網：{outcome.selected.trend_window} 日",
        f"- 再平衡：{outcome.selected.rebalance}",
        f"- 穩健分數：{_fmt_num(float(best['robustness_score']))}",
        f"- 驗證窗 Sharpe 中位數 / 最差值：{_fmt_num(float(best['median_fold_sharpe']))} / {_fmt_num(float(best['worst_fold_sharpe']))}",
        "",
        "## Holdout 結果（已扣設定的佣金與滑價）",
        "",
        f"- CAGR：{_fmt_pct(float(outcome.holdout_metrics['cagr']))}",
        f"- Sharpe：{_fmt_num(float(outcome.holdout_metrics['sharpe']))}",
        f"- 最大回撤：{_fmt_pct(float(outcome.holdout_metrics['max_drawdown']))}",
        f"- 年化週轉率：{_fmt_pct(float(outcome.holdout_metrics['annual_turnover']))}",
        f"- Benchmark CAGR / Sharpe：{_fmt_pct(float(benchmark_metrics['cagr']))} / {_fmt_num(float(benchmark_metrics['sharpe']))}",
        "",
        "## 判讀",
        "",
        "- PROMISING_RESEARCH_ONLY 只表示通過本專案的初步穩健門檻，不代表未來獲利。",
        "- REJECTED 表示證據不足，不應據此交易，也不會授權 paper 或真實訂單。",
        "- latest_targets.csv 只保留診斷用模擬目標；每列均標示 order_authorized=false。",
        "- 合成資料執行只驗證軟體流程，不能視為策略證據。",
        "",
    ]
    (output_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return output_dir
