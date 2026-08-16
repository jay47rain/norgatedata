from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from norgate_strategy_lab.anti_spin import (
    AntiSpinController,
    AntiSpinError,
    LedgerIntegrityError,
    evidence_text_hash,
    program_goal_hash,
    validate_authority,
)


NOW = datetime(2026, 8, 16, 12, 0, tzinfo=timezone.utc)


def authority_fixture() -> dict:
    goal = {
        "id": "PG-TEST-001",
        "authority": {
            "source_type": "user_request",
            "source_ref": "test:user-request",
            "version": 1,
            "approved_at": "2026-08-16T00:00:00Z",
        },
        "outcome": "A deterministic anti-spin decision is observable.",
        "acceptance_criteria": [
            {
                "id": "AC-1",
                "condition": "Required runner proves the controller behavior.",
                "evidence": "focused test suite",
            }
        ],
        "non_goals": ["automatic merge"],
        "priority_or_backlog_reference": "test priority",
    }
    goal["immutable_hash"] = program_goal_hash(goal)
    return {"schema_version": 1, "program_goal": goal}


def contract_fixture(authority: dict) -> dict:
    goal = authority["program_goal"]
    auth = goal["authority"]
    return {
        "schema_version": 1,
        "task_id": "TASK-001",
        "program_goal_ref": {
            "id": goal["id"],
            "authority_source_type": auth["source_type"],
            "authority_source_ref": auth["source_ref"],
            "authority_version": auth["version"],
            "immutable_hash": goal["immutable_hash"],
        },
        "criterion_states": {"AC-1": "unsatisfied"},
        "active_outcome": {
            "id": "AO-001",
            "work_class": "delivery",
            "capability_delta": "Controller emits deterministic decisions.",
            "contributes_to": "AC-1",
            "why_now": "The project has no anti-spin control plane.",
            "critical_path_delta": "Closes AC-1.",
            "named_consumer": "repository development workflow",
            "decision_enabled": "accept, reject, stop or schedule work",
            "opportunity_cost": "A bounded implementation and test run.",
            "done_when": ["focused tests pass", "runner evidence is recorded"],
            "retire_when": ["done_when accepted", "hypothesis falsified"],
            "null_action_comparison": {
                "selected": "EXECUTE",
                "reason": "No existing controller can enforce AC-1.",
                "evidence_ref": "baseline:no-controller",
            },
            "goal_fingerprint": {
                "user_behavior": "invalid development work is stopped",
                "primary_artifact": "anti-spin controller",
                "input_or_data_window": "structured task contracts",
                "downstream_consumer": "repository development workflow",
                "decision_enabled": "deterministic work admission",
            },
            "scope": {
                "allowed_paths": ["src/", "tests/", ".ai/", "docs/", "scripts/"]
            },
        },
        "time_dependency": {
            "not_before": None,
            "trigger_mode": "none",
            "active_wait_allowed": False,
            "max_poll_attempts": 0,
        },
        "acquisition": {
            "enabled": False,
            "named_consumer": None,
            "decision_after_capture": [],
            "max_capture_attempts": 0,
            "retire_after_capture": True,
            "repeat_campaign_allowed": False,
        },
    }


def success_event(outcome_id: str = "AO-001", step_id: str = "S1") -> dict:
    return {
        "active_outcome_id": outcome_id,
        "criterion_id": "AC-1",
        "step_id": step_id,
        "changed_files": ["src/anti_spin.py"],
        "tests_weakened": False,
        "step_progress": ["artifact_delta", "evidence_delta"],
        "goal_progress": [],
        "goal_gap_delta": 0,
        "program_criterion_delta": 0,
        "verification": {
            "exit_code": 0,
            "tests_required": True,
            "tests_collected": 1,
            "real_runner_evidence": False,
        },
    }


class AntiSpinControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name) / "progress.jsonl"
        self.authority = authority_fixture()
        self.contract = contract_fixture(self.authority)

    def controller(self, contract: dict | None = None) -> AntiSpinController:
        return AntiSpinController(
            self.authority,
            contract if contract is not None else self.contract,
            self.ledger,
            NOW,
        )

    def test_authority_hash_is_required(self):
        validate_authority(self.authority)
        lf_path = Path(self.temp.name) / "authority-lf.md"
        crlf_path = Path(self.temp.name) / "authority-crlf.md"
        lf_path.write_bytes(b"line one\nline two\n")
        crlf_path.write_bytes(b"line one\r\nline two\r\n")
        self.assertEqual(evidence_text_hash(lf_path), evidence_text_hash(crlf_path))
        tampered = deepcopy(self.authority)
        tampered["program_goal"]["outcome"] = "Agent changed the parent goal."
        with self.assertRaisesRegex(
            AntiSpinError, "PROGRAM_GOAL_AUTHORITY_MISMATCH"
        ):
            validate_authority(tampered)

    def test_valid_outcome_is_admitted(self):
        self.assertEqual(self.controller().admit().state, "ADMITTED")

    def test_parent_goal_laundering_is_rejected(self):
        contract = deepcopy(self.contract)
        contract["program_goal"] = {"id": "invented"}
        self.assertEqual(
            self.controller(contract).admit().reason,
            "PARENT_GOAL_LAUNDERING",
        )

    def test_authority_reference_mismatch_is_rejected(self):
        contract = deepcopy(self.contract)
        contract["program_goal_ref"]["authority_version"] = 2
        self.assertEqual(
            self.controller(contract).admit().reason,
            "PROGRAM_GOAL_AUTHORITY_MISMATCH",
        )

    def test_step_without_unsatisfied_criterion_is_rejected(self):
        contract = deepcopy(self.contract)
        contract["criterion_states"]["AC-1"] = "satisfied"
        self.assertEqual(
            self.controller(contract).admit().reason,
            "NO_PROGRAM_CONTRIBUTION",
        )

    def test_stop_or_schedule_remains_a_real_candidate(self):
        contract = deepcopy(self.contract)
        contract["active_outcome"]["null_action_comparison"][
            "selected"
        ] = "STOP_OR_SCHEDULE"
        self.assertEqual(
            self.controller(contract).admit().state,
            "STOPPED_NO_ADMISSIBLE_OUTCOME",
        )

    def test_future_window_has_no_active_work_and_zero_polling(self):
        contract = deepcopy(self.contract)
        contract["active_outcome"] = None
        contract["time_dependency"] = {
            "not_before": "2026-08-17T00:00:00Z",
            "trigger_mode": "one_shot",
            "active_wait_allowed": False,
            "max_poll_attempts": 0,
        }
        decision = self.controller(contract).admit()
        self.assertEqual(decision.state, "SCHEDULED_EXTERNAL")
        self.assertIsNone(decision.details["active_outcome_id"])

    def test_waiting_maintenance_is_rejected(self):
        contract = deepcopy(self.contract)
        contract["active_outcome"]["work_class"] = "maintenance"
        contract["time_dependency"]["not_before"] = "2026-08-17T00:00:00Z"
        self.assertEqual(
            self.controller(contract).admit().reason,
            "REJECTED_OPPORTUNISTIC_MAINTENANCE",
        )

    def test_orphan_acquisition_is_rejected(self):
        contract = deepcopy(self.contract)
        contract["acquisition"]["enabled"] = True
        self.assertEqual(
            self.controller(contract).admit().reason,
            "REJECTED_ORPHAN_DATA",
        )

    def test_scope_violation_zero_tests_and_test_weakening_are_rejected(self):
        outside = success_event()
        outside["changed_files"] = ["secrets/account.txt"]
        self.assertEqual(
            self.controller().evaluate_event(outside).reason,
            "SCOPE_VIOLATION",
        )
        zero = success_event()
        zero["verification"]["tests_collected"] = 0
        self.assertEqual(self.controller().evaluate_event(zero).reason, "ZERO_TESTS")
        weakened = success_event()
        weakened["tests_weakened"] = True
        self.assertEqual(
            self.controller().evaluate_event(weakened).reason,
            "TEST_WEAKENING",
        )

    def test_repeated_error_signature_stops_second_attempt(self):
        first = success_event(step_id="S1")
        first["verification"] = {
            "exit_code": 1,
            "tests_required": True,
            "tests_collected": 2,
            "error": "2026-08-16T12:00:00Z ValueError at C:\\Temp\\a.py",
        }
        first_record = self.controller().record_event(first)
        self.assertEqual(first_record["controller_state"], "STEP_REJECTED")
        second = deepcopy(first)
        second["step_id"] = "S2"
        second["verification"][
            "error"
        ] = "2026-08-16T12:00:01Z ValueError at C:\\Temp\\b.py"
        second_record = self.controller().record_event(second)
        self.assertEqual(second_record["controller_state"], "FAILED_BUDGET")
        self.assertEqual(
            second_record["controller_reason"],
            "REPEATED_ERROR_STOP",
        )

    def test_two_accepted_steps_without_gap_stop_success_spin(self):
        first = self.controller().record_event(success_event(step_id="S1"))
        self.assertEqual(first["controller_state"], "STEP_ACCEPTED")
        second = self.controller().record_event(success_event(step_id="S2"))
        self.assertEqual(second["controller_state"], "SUCCESS_SPIN_DETECTED")

    def test_post_completion_step_is_rejected(self):
        event = success_event()
        event.update(
            {
                "requested_outcome_state": "RETIRED_SUCCESS",
                "goal_progress": ["criterion_satisfied"],
                "goal_gap_delta": 1,
                "program_criterion_delta": 1,
                "criteria_satisfied": ["AC-1"],
            }
        )
        event["verification"]["real_runner_evidence"] = True
        record = self.controller().record_event(event)
        self.assertEqual(record["controller_state"], "READY_FOR_REVIEW")
        rejected = self.controller().record_event(success_event(step_id="S2"))
        self.assertEqual(rejected["controller_reason"], "POST_COMPLETION_STEP")
        self.assertIsNone(self.controller().status()["active_outcome_id"])

    def test_maintenance_cannot_claim_ready_for_review(self):
        contract = deepcopy(self.contract)
        contract["active_outcome"]["work_class"] = "maintenance"
        event = success_event()
        event["requested_outcome_state"] = "RETIRED_SUCCESS"
        event["criteria_satisfied"] = ["AC-1"]
        event["program_criterion_delta"] = 1
        event["verification"]["real_runner_evidence"] = True
        self.assertEqual(
            self.controller(contract).evaluate_event(event).state,
            "MAINTENANCE_VERIFIED",
        )

    def test_program_spin_detected_across_different_outcomes(self):
        first = success_event()
        first["requested_outcome_state"] = "RETIRED_FALSIFIED"
        self.controller().record_event(first)
        contract = deepcopy(self.contract)
        contract["active_outcome"]["id"] = "AO-002"
        contract["active_outcome"]["goal_fingerprint"][
            "primary_artifact"
        ] = "different artifact"
        second = success_event(outcome_id="AO-002")
        second["requested_outcome_state"] = "RETIRED_FALSIFIED"
        record = self.controller(contract).record_event(second)
        self.assertEqual(record["controller_state"], "PROGRAM_SPIN_DETECTED")

    def test_same_fingerprint_reopen_requires_new_evidence(self):
        first = success_event()
        first["requested_outcome_state"] = "RETIRED_FALSIFIED"
        self.controller().record_event(first)
        contract = deepcopy(self.contract)
        contract["active_outcome"]["id"] = "AO-REOPEN"
        self.assertEqual(
            self.controller(contract).admit().reason,
            "REOPEN_WITHOUT_NEW_EVIDENCE",
        )

    def test_incomplete_tail_is_ignored_but_hash_tampering_fails(self):
        self.controller().record_event(success_event())
        with self.ledger.open("a", encoding="utf-8") as stream:
            stream.write('{"partial":')
        self.assertEqual(len(self.controller().load_ledger()), 1)
        lines = self.ledger.read_text(encoding="utf-8").splitlines()
        record = json.loads(lines[0])
        record["step_id"] = "tampered"
        self.ledger.write_text(json.dumps(record) + "\n", encoding="utf-8")
        with self.assertRaises(LedgerIntegrityError):
            self.controller().load_ledger()


if __name__ == "__main__":
    unittest.main()
