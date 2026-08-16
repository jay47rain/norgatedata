from __future__ import annotations

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class V3PreregistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.protocol = json.loads(
            (ROOT / "research/v3_preregistration.json").read_text(encoding="utf-8")
        )
        cls.trials = json.loads(
            (ROOT / ".ai/research-trial-budget.json").read_text(encoding="utf-8")
        )

    def test_v3_is_preregistered_but_not_run(self):
        self.assertEqual(self.protocol["status"], "PREREGISTERED_NOT_RUN")
        self.assertFalse(
            self.protocol["terminal_decision"]["rerun_same_window_after_terminal"]
        )
        self.assertFalse(
            self.protocol["terminal_decision"]["parameter_change_after_first_evaluation"]
        )

    def test_grid_is_exactly_six_candidates(self):
        grid = self.protocol["fixed_grid"]
        actual = len(grid["asset_trend_lookback_sessions"]) * len(
            grid["breadth_thresholds"]
        )
        self.assertEqual(actual, 6)
        self.assertEqual(grid["candidate_count"], actual)

    def test_post_2024_selection_is_forbidden(self):
        boundary = self.protocol["data_boundary"]
        self.assertLess(
            boundary["development_data_end"],
            boundary["forbidden_for_selection_start"],
        )
        self.assertFalse(
            self.protocol["terminal_decision"]["post_2024_selection_access"]
        )
        self.assertTrue(
            any(
                "current-only fundamentals" in item
                for item in boundary["forbidden_fields"]
            )
        )

    def test_trials_are_complete_and_reconciled(self):
        completed = sum(
            item["candidate_count"] for item in self.trials["completed_protocols"]
        )
        admitted = sum(
            item["candidate_count"]
            for item in self.trials["admitted_not_evaluated"]
        )
        self.assertEqual(completed, 150)
        self.assertEqual(admitted, 0)
        self.assertEqual(completed, self.trials["completed_candidate_trials"])
        self.assertEqual(
            completed,
            self.trials["candidate_trials_if_v3_runs_once"],
        )
        v3 = next(
            item
            for item in self.trials["completed_protocols"]
            if item["protocol_id"] == "US_EQ_V3_20260816"
        )
        self.assertEqual(v3["status"], "NO_FORWARD_CANDIDATE_AND_RETIRE_V3")
        self.assertEqual(v3["attempts"], 1)
        self.assertIn("post-2024 not loaded", v3["holdout_status"])
        self.assertFalse(self.trials["policy"]["hidden_trials_allowed"])

    def test_signal_is_distinct_and_fail_closed(self):
        hypothesis = self.protocol["hypothesis"]
        self.assertIn(
            "no cross-sectional return ranking",
            hypothesis["distinct_from_v1_v2"],
        )
        self.assertTrue(hypothesis["supporting_evidence"])
        self.assertTrue(hypothesis["counter_evidence"])
        self.assertTrue(self.protocol["forward_gate"]["all_checks_required"])
        self.assertFalse(
            self.protocol["execution_authority"]["paper_orders_enabled"]
        )
        self.assertFalse(
            self.protocol["execution_authority"]["live_orders_enabled"]
        )


if __name__ == "__main__":
    unittest.main()
