from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from norgate_strategy_lab.config import load_config
from norgate_strategy_lab.models import MarketData
from norgate_strategy_lab.v3 import (
    V3BacktestEngine,
    V3Outcome,
    generate_v3_candidates,
    load_v3_preregistration,
    run_v3_research,
    validate_v3_protocol,
)
from norgate_strategy_lab.v3_one_shot import (
    V3OneShotError,
    V3OneShotGuard,
    file_sha256,
    initial_v3_state,
)
from norgate_strategy_lab.v3_reporting import write_v3_report


ROOT = Path(__file__).resolve().parents[1]


def deterministic_market_data(
    end_date: str = "2024-12-31",
    symbols: int = 100,
) -> MarketData:
    dates = pd.bdate_range("2020-01-02", end_date)
    names = [f"V3S{index:03d}" for index in range(symbols)]
    growth = np.full(symbols, -0.0002)
    growth[:45] = 0.0008
    returns = np.broadcast_to(growth, (len(dates), symbols))
    prices = 20.0 * np.exp(np.cumsum(returns, axis=0))
    close = pd.DataFrame(prices, index=dates, columns=names)
    volume = pd.DataFrame(
        2_000_000.0,
        index=dates,
        columns=names,
    )
    member = pd.DataFrame(True, index=dates, columns=names)
    benchmark = pd.Series(
        100.0 * np.exp(np.cumsum(np.full(len(dates), 0.0004))),
        index=dates,
        name="SPY",
    )
    data = MarketData(
        close=close,
        raw_close=close.copy(),
        volume=volume,
        member=member,
        benchmark=benchmark,
        source="deterministic-test",
    )
    data.validate()
    return data


class V3ImplementationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.protocol_path = ROOT / "research/v3_preregistration.json"
        cls.protocol = load_v3_preregistration(cls.protocol_path)
        cls.config = load_config(ROOT / "config/v3.toml")

    def test_frozen_protocol_and_six_candidates(self):
        validate_v3_protocol(self.protocol, self.config)
        candidates = generate_v3_candidates(self.protocol)
        self.assertEqual(len(candidates), 6)
        self.assertEqual(len({candidate.candidate_id for candidate in candidates}), 6)
        self.assertEqual(
            [candidate.asset_trend_lookback for candidate in candidates],
            [126, 126, 200, 200, 252, 252],
        )

    def test_protocol_parameter_change_is_rejected(self):
        tampered = deepcopy(self.protocol)
        tampered["fixed_grid"]["breadth_thresholds"] = [0.40, 0.55]
        with self.assertRaisesRegex(ValueError, "breadth grid mismatch"):
            validate_v3_protocol(tampered, self.config)

    def test_engine_is_long_cash_capped_monthly_and_lagged(self):
        data = deterministic_market_data()
        engine = V3BacktestEngine(
            data,
            self.config.portfolio,
            self.config.risk,
            self.protocol,
        )
        candidate = generate_v3_candidates(self.protocol)[0]
        result = engine.run(candidate)
        self.assertGreater(float(result.target_weights.to_numpy().max()), 0.0)
        self.assertLessEqual(
            float(result.target_weights.to_numpy().max()),
            0.02 + 1e-12,
        )
        self.assertGreaterEqual(float(result.target_weights.to_numpy().min()), 0.0)
        self.assertLessEqual(float(result.exposure.max()), 1.0)
        self.assertTrue(bool((result.exposure < 1.0).any()))

        expected_gross = (
            result.target_weights.shift(1).fillna(0.0)
            * engine.asset_returns.fillna(0.0)
        ).sum(axis=1)
        pd.testing.assert_series_equal(
            result.gross_returns,
            expected_gross.rename("gross_return"),
        )
        changed = result.target_weights.diff().abs().sum(axis=1) > 1e-12
        month_end = engine._rebalance_mask(data.close.index, "M")
        self.assertFalse(bool((changed & ~month_end).any()))

    def test_post_2024_data_is_rejected_before_candidate_run(self):
        data = deterministic_market_data(end_date="2025-01-31")
        engine = V3BacktestEngine(
            data,
            self.config.portfolio,
            self.config.risk,
            self.protocol,
        )
        with patch.object(engine, "run") as run:
            with self.assertRaisesRegex(
                ValueError,
                "forbidden post-development data",
            ):
                run_v3_research(
                    engine,
                    self.config.validation,
                    self.protocol,
                )
            run.assert_not_called()

    def test_one_shot_guard_is_persistent_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            protocol_path = root / "protocol.json"
            protocol_path.write_bytes(self.protocol_path.read_bytes())
            state_path = root / "state.json"
            state_path.write_text(
                json.dumps(
                    initial_v3_state(
                        self.protocol["protocol_id"],
                        file_sha256(protocol_path),
                    )
                ),
                encoding="utf-8",
            )
            guard = V3OneShotGuard(state_path, protocol_path)
            running = guard.begin()
            self.assertEqual(running["status"], "RUNNING")
            self.assertEqual(running["attempts"], 1)
            with self.assertRaisesRegex(
                V3OneShotError,
                "ALREADY_ATTEMPTED",
            ):
                guard.begin()
            failed = guard.fail(RuntimeError("bounded test failure"))
            self.assertEqual(failed["status"], "FAILED_BUDGET")
            self.assertEqual(
                failed["terminal_decision"],
                "FAILED_BUDGET_AND_RETIRE_V3",
            )
            self.assertFalse(failed["order_authorized"])
            with self.assertRaisesRegex(
                V3OneShotError,
                "ALREADY_ATTEMPTED",
            ):
                guard.begin()

    def test_report_manifest_is_hash_bound_and_never_authorizes_orders(self):
        data = deterministic_market_data()
        engine = V3BacktestEngine(
            data,
            self.config.portfolio,
            self.config.risk,
            self.protocol,
        )
        candidates = generate_v3_candidates(self.protocol)
        selected = candidates[0]
        result = engine.run(selected)
        rows = [
            candidate.to_dict()
            | {
                "rank": rank,
                "selection_score": 0.1 / rank,
                "median_information_ratio": 0.1,
                "worst_information_ratio": -0.2,
                "information_ratio_dispersion": 0.1,
                "median_excess_cagr": 0.01,
                "positive_excess_cagr_fold_rate": 0.7,
                "median_fold_sharpe": 0.8,
                "median_annual_turnover": 2.0,
                "validation_folds": 2,
            }
            for rank, candidate in enumerate(candidates, start=1)
        ]
        outcome = V3Outcome(
            selected=selected,
            selected_result=result,
            leaderboard=pd.DataFrame(rows),
            fold_metrics=pd.DataFrame(),
            development_start=pd.Timestamp("2021-01-01"),
            development_end=pd.Timestamp("2024-12-31"),
            development_metrics={
                "cagr": 0.08,
                "sharpe": 0.8,
                "max_drawdown": -0.2,
            },
            benchmark_development_metrics={
                "cagr": 0.07,
                "sharpe": 0.7,
                "max_drawdown": -0.3,
            },
            gate_checks={"all_test_gates": True},
            status="FORWARD_OBSERVATION_CANDIDATE_ONLY",
            protocol=self.protocol,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            manifest_path = root / "manifest.json"
            output_dir, manifest = write_v3_report(
                outcome,
                data,
                self.config,
                self.protocol_path,
                manifest_path,
                root,
            )
            self.assertTrue((output_dir / "report.md").is_file())
            self.assertEqual(manifest["candidate_count_reported"], 6)
            self.assertEqual(
                manifest["protocol_hash"],
                file_sha256(self.protocol_path),
            )
            self.assertFalse(
                manifest["execution_authority"]["order_authorized"]
            )
            self.assertFalse(
                manifest["execution_authority"]["paper_orders_enabled"]
            )
            self.assertFalse(
                manifest["execution_authority"]["live_orders_enabled"]
            )

            loaded_manifest = json.loads(
                manifest_path.read_text(encoding="utf-8")
            )
            self.assertEqual(loaded_manifest, manifest)
            state_path = root / "state.json"
            state_path.write_text(
                json.dumps(
                    initial_v3_state(
                        self.protocol["protocol_id"],
                        file_sha256(self.protocol_path),
                    )
                ),
                encoding="utf-8",
            )
            guard = V3OneShotGuard(state_path, self.protocol_path)
            guard.begin()
            completed = guard.complete(outcome.status, manifest)
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(completed["attempts"], 1)
            self.assertFalse(completed["order_authorized"])
            with self.assertRaisesRegex(
                V3OneShotError,
                "ALREADY_ATTEMPTED",
            ):
                guard.begin()

if __name__ == "__main__":
    unittest.main()
