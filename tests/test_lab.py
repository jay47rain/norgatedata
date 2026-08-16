from __future__ import annotations

from dataclasses import replace
import unittest

import pandas as pd

from norgate_strategy_lab.config import LabConfig, PortfolioConfig, RiskConfig, SearchConfig, ValidationConfig
from norgate_strategy_lab.data.synthetic import SyntheticProvider
from norgate_strategy_lab.engine import BacktestEngine
from norgate_strategy_lab.models import Candidate
from norgate_strategy_lab.validation import generate_candidates, make_folds


class StrategyLabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = SyntheticProvider(
            start_date="2010-01-01",
            end_date="2022-12-31",
            symbols=24,
            seed=7,
        ).load()

    def test_default_candidate_count_is_bounded_and_explicit(self):
        self.assertEqual(len(generate_candidates(SearchConfig())), 132)

    def test_execution_uses_prior_session_weights(self):
        engine = BacktestEngine(
            self.data,
            PortfolioConfig(
                min_price=0.0,
                min_average_dollar_volume=0.0,
                max_position_weight=0.2,
            ),
            RiskConfig(maximum_drawdown_stop=0.99),
        )
        candidate = Candidate(
            family="momentum",
            lookback=63,
            skip=5,
            top_n=5,
            trend_window=20,
            rebalance="W-FRI",
        )
        result = engine.run(candidate)
        expected = (
            result.target_weights.shift(1).fillna(0.0)
            * self.data.close.pct_change(fill_method=None).fillna(0.0)
        ).sum(axis=1)
        pd.testing.assert_series_equal(result.gross_returns, expected.rename("gross_return"))

    def test_holdout_is_not_in_validation_folds(self):
        selection_end = pd.Timestamp("2020-12-31")
        folds = make_folds(
            self.data.close.index,
            selection_end,
            ValidationConfig(holdout_years=2, warmup_years=3, test_years=2, minimum_test_days=200),
        )
        self.assertGreaterEqual(len(folds), 2)
        self.assertTrue(all(fold.end <= selection_end for fold in folds))


if __name__ == "__main__":
    unittest.main()
