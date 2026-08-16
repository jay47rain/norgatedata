from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from norgate_strategy_lab.config import (
    LabConfig,
    PortfolioConfig,
    RiskConfig,
    SearchConfig,
    ValidationConfig,
)
from norgate_strategy_lab.data.synthetic import SyntheticProvider
from norgate_strategy_lab.forward import load_candidate_manifest, record_forward_snapshot
from norgate_strategy_lab.v2 import (
    V2BacktestEngine,
    V2Candidate,
    generate_v2_candidates,
    load_preregistration,
    run_v2_research,
)
from norgate_strategy_lab.v2_reporting import write_v2_report


class V2StrategyLabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = SyntheticProvider(
            start_date="2000-01-03",
            end_date="2024-12-31",
            symbols=40,
            seed=11,
        ).load()
        cls.portfolio = PortfolioConfig(
            min_price=0.0,
            min_average_dollar_volume=0.0,
            max_position_weight=0.05,
        )
        cls.risk = RiskConfig(
            target_volatility=0.15,
            maximum_gross_exposure=1.0,
            minimum_gross_exposure=0.5,
            volatility_window=63,
        )
        cls.search = SearchConfig(
            families=(
                "intermediate_momentum",
                "multi_horizon_momentum",
                "defensive_momentum",
            ),
            top_counts=(20, 40),
            trend_windows=(126, 200),
            rebalance_frequencies=("M",),
        )
        cls.validation = ValidationConfig(
            holdout_years=0,
            warmup_years=5,
            test_years=2,
            minimum_test_days=200,
        )
        cls.protocol = load_preregistration("research/v2_preregistration.json")
        cls.engine = V2BacktestEngine(cls.data, cls.portfolio, cls.risk)

    def test_v2_grid_is_exactly_preregistered(self):
        candidates = generate_v2_candidates(self.search)
        self.assertEqual(len(candidates), 12)
        self.assertTrue(all(candidate.rebalance == "M" for candidate in candidates))

    def test_exposure_changes_only_on_month_end(self):
        candidate = V2Candidate(
            family="multi_horizon_momentum",
            top_n=20,
            trend_window=126,
        )
        result = self.engine.run(candidate)
        changed = result.exposure.diff().abs().fillna(0.0) > 1e-12
        month_end = self.engine._rebalance_mask(self.data.close.index, "M")
        self.assertFalse(bool((changed & ~month_end).any()))

    def test_post_2024_data_is_rejected_for_selection(self):
        forbidden_data = SyntheticProvider(
            start_date="2000-01-03",
            end_date="2025-01-31",
            symbols=24,
            seed=12,
        ).load()
        forbidden_engine = V2BacktestEngine(forbidden_data, self.portfolio, self.risk)
        with self.assertRaisesRegex(ValueError, "forbidden post-development data"):
            run_v2_research(
                forbidden_engine,
                self.search,
                self.validation,
                self.protocol,
            )

    def test_manifest_hash_and_waiting_forward_snapshot(self):
        outcome = run_v2_research(
            self.engine,
            self.search,
            self.validation,
            self.protocol,
        )
        config = LabConfig(
            portfolio=self.portfolio,
            validation=self.validation,
            search=self.search,
            risk=self.risk,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            seal_path = root / "candidate.json"
            output_dir, manifest = write_v2_report(
                outcome,
                self.data,
                config,
                "research/v2_preregistration.json",
                seal_path,
                root,
            )
            self.assertTrue((output_dir / "report.md").exists())
            # Exercise the waiting path regardless of synthetic development gate outcome.
            manifest["sealed_for_forward"] = True
            seal_path.write_text(
                __import__("json").dumps(manifest, default=str), encoding="utf-8"
            )
            loaded = load_candidate_manifest(seal_path)
            ledger = root / "ledger.csv"
            row, appended = record_forward_snapshot(
                loaded, self.data, self.engine, ledger
            )
            self.assertTrue(appended)
            self.assertEqual(row["status"], "WAITING_FOR_FORWARD_DATA")
            self.assertFalse(row["order_authorized"])
            _, appended_again = record_forward_snapshot(
                loaded, self.data, self.engine, ledger
            )
            self.assertFalse(appended_again)


if __name__ == "__main__":
    unittest.main()
