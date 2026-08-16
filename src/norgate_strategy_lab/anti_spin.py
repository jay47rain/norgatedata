from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
from typing import Any, Iterable


PROGRAM_HASH_FIELDS = (
    "id",
    "outcome",
    "acceptance_criteria",
    "non_goals",
    "priority_or_backlog_reference",
)
FINGERPRINT_FIELDS = (
    "user_behavior",
    "primary_artifact",
    "input_or_data_window",
    "downstream_consumer",
    "decision_enabled",
)
TERMINAL_OUTCOME_STATES = {
    "RETIRED_SUCCESS",
    "RETIRED_FALSIFIED",
    "BLOCKED_EXTERNAL",
    "FAILED_BUDGET",
    "SUCCESS_SPIN_DETECTED",
    "PROGRAM_SPIN_DETECTED",
}


class AntiSpinError(ValueError):
    """Base exception for deterministic anti-spin failures."""


class LedgerIntegrityError(AntiSpinError):
    """Raised when an append-only ledger hash chain is invalid."""


@dataclass(frozen=True)
class Decision:
    state: str
    reason: str
    details: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state, "reason": self.reason, **self.details}


def canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def evidence_text_hash(path: str | Path) -> str:
    text = Path(path).read_text(encoding="utf-8")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def program_goal_hash(program_goal: dict[str, Any]) -> str:
    try:
        payload = {field: program_goal[field] for field in PROGRAM_HASH_FIELDS}
    except KeyError as exc:
        raise AntiSpinError(f"missing Program Goal hash field: {exc.args[0]}") from exc
    return canonical_hash(payload)


def outcome_fingerprint(outcome: dict[str, Any]) -> str:
    fingerprint = outcome.get("goal_fingerprint", {})
    missing = [field for field in FINGERPRINT_FIELDS if not fingerprint.get(field)]
    if missing:
        raise AntiSpinError(
            "missing Goal Fingerprint fields: " + ", ".join(sorted(missing))
        )
    return canonical_hash({field: fingerprint[field] for field in FINGERPRINT_FIELDS})


def load_json(path: str | Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise AntiSpinError(f"expected a JSON object: {path}")
    return value


def validate_authority(authority_document: dict[str, Any]) -> dict[str, Any]:
    if authority_document.get("schema_version") != 1:
        raise AntiSpinError("unsupported authority schema_version")
    program_goal = authority_document.get("program_goal")
    if not isinstance(program_goal, dict):
        raise AntiSpinError("authority document has no program_goal object")
    authority = program_goal.get("authority", {})
    for field in ("source_type", "source_ref", "version", "approved_at"):
        if not authority.get(field):
            raise AntiSpinError(f"missing Program Goal authority field: {field}")
    evidence_path = authority.get("evidence_path")
    evidence_hash = authority.get("evidence_sha256")
    if bool(evidence_path) != bool(evidence_hash):
        raise AntiSpinError("incomplete authority evidence reference")
    if evidence_path:
        candidate = Path(evidence_path)
        if candidate.is_absolute() or ".." in candidate.parts or not candidate.is_file():
            raise AntiSpinError("authority evidence path is invalid")
        actual_evidence_hash = evidence_text_hash(candidate)
        if actual_evidence_hash != evidence_hash:
            raise AntiSpinError("PROGRAM_GOAL_AUTHORITY_EVIDENCE_MISMATCH")
    if program_goal.get("immutable_hash") != program_goal_hash(program_goal):
        raise AntiSpinError("PROGRAM_GOAL_AUTHORITY_MISMATCH")
    criteria = program_goal.get("acceptance_criteria", [])
    criterion_ids = [item.get("id") for item in criteria if isinstance(item, dict)]
    if not criterion_ids or len(criterion_ids) != len(set(criterion_ids)):
        raise AntiSpinError("Program Goal criteria must have unique non-empty ids")
    return program_goal


def normalize_error_signature(value: str) -> str:
    normalized = value.lower()
    normalized = re.sub(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
        "<guid>",
        normalized,
    )
    normalized = re.sub(r"\b0x[0-9a-f]+\b", "<address>", normalized)
    normalized = re.sub(
        r"\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?z?\b",
        "<timestamp>",
        normalized,
    )
    normalized = re.sub(r"[a-z]:[/\\][^\r\n:]+", "<path>", normalized)
    return canonical_hash(" ".join(normalized.split()))


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _path_is_allowed(path: str, allowed: Iterable[str]) -> bool:
    normalized = path.replace("\\", "/")
    candidate = PurePosixPath(normalized)
    if candidate.is_absolute() or ".." in candidate.parts:
        return False
    for raw_prefix in allowed:
        prefix = raw_prefix.replace("\\", "/").rstrip("/")
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return True
    return False


class AntiSpinController:
    """Deterministic authority, admission, progress and stopping controller."""

    def __init__(
        self,
        authority_document: dict[str, Any],
        contract: dict[str, Any] | None = None,
        ledger_path: str | Path | None = None,
        now: datetime | None = None,
    ) -> None:
        self.authority_document = authority_document
        self.program_goal = validate_authority(authority_document)
        self.contract = contract
        self.ledger_path = Path(ledger_path) if ledger_path else None
        current = now or datetime.now(timezone.utc)
        self.now = current.astimezone(timezone.utc)

    @classmethod
    def from_paths(
        cls,
        authority_path: str | Path,
        contract_path: str | Path | None = None,
        ledger_path: str | Path | None = None,
        now: datetime | None = None,
    ) -> "AntiSpinController":
        contract = load_json(contract_path) if contract_path else None
        return cls(load_json(authority_path), contract, ledger_path, now)

    @property
    def criterion_ids(self) -> set[str]:
        return {item["id"] for item in self.program_goal["acceptance_criteria"]}

    def _authority_ref_matches(self) -> bool:
        if self.contract is None:
            return False
        reference = self.contract.get("program_goal_ref", {})
        authority = self.program_goal["authority"]
        expected = {
            "id": self.program_goal["id"],
            "authority_source_type": authority["source_type"],
            "authority_source_ref": authority["source_ref"],
            "authority_version": authority["version"],
            "immutable_hash": self.program_goal["immutable_hash"],
        }
        return all(reference.get(key) == value for key, value in expected.items())

    def admit(self) -> Decision:
        if self.contract is None:
            return Decision("REJECTED", "MISSING_TASK_CONTRACT", {})
        if "program_goal" in self.contract:
            return Decision("REJECTED", "PARENT_GOAL_LAUNDERING", {})
        if not self._authority_ref_matches():
            return Decision("REJECTED", "PROGRAM_GOAL_AUTHORITY_MISMATCH", {})

        time_dependency = self.contract.get("time_dependency", {})
        not_before = time_dependency.get("not_before")
        active_outcome = self.contract.get("active_outcome")
        if not_before and self.now < _parse_time(not_before):
            if active_outcome is not None:
                reason = (
                    "REJECTED_OPPORTUNISTIC_MAINTENANCE"
                    if active_outcome.get("work_class") == "maintenance"
                    else "SCHEDULED_ACTIVE_OUTCOME"
                )
                return Decision("REJECTED", reason, {"not_before": not_before})
            if time_dependency.get("trigger_mode") != "one_shot":
                return Decision("REJECTED", "SCHEDULE_REQUIRES_ONE_SHOT", {})
            if time_dependency.get("max_poll_attempts") != 0:
                return Decision("REJECTED", "SCHEDULE_POLLING_FORBIDDEN", {})
            return Decision(
                "SCHEDULED_EXTERNAL",
                "NOT_BEFORE_WINDOW",
                {"not_before": not_before, "active_outcome_id": None},
            )

        if not isinstance(active_outcome, dict):
            return Decision(
                "STOPPED_NO_ADMISSIBLE_OUTCOME",
                "STOP_OR_SCHEDULE",
                {"active_outcome_id": None},
            )
        outcome_id = active_outcome.get("id")
        if not outcome_id:
            return Decision("REJECTED", "MISSING_ACTIVE_OUTCOME_ID", {})
        prior = self.load_ledger()
        if any(
            row.get("active_outcome_id") == outcome_id
            and row.get("outcome_state") in TERMINAL_OUTCOME_STATES
            for row in prior
        ):
            return Decision("REJECTED", "POST_COMPLETION_STEP", {})

        criterion_id = active_outcome.get("contributes_to")
        states = self.contract.get("criterion_states", {})
        if criterion_id not in self.criterion_ids or states.get(criterion_id) != "unsatisfied":
            return Decision("REJECTED", "NO_PROGRAM_CONTRIBUTION", {})

        required = (
            "capability_delta",
            "why_now",
            "critical_path_delta",
            "named_consumer",
            "decision_enabled",
            "opportunity_cost",
            "done_when",
            "retire_when",
        )
        missing = [field for field in required if not active_outcome.get(field)]
        if missing:
            return Decision(
                "REJECTED",
                "INCOMPLETE_OUTCOME_CONTRACT",
                {"missing": sorted(missing)},
            )

        null_action = active_outcome.get("null_action_comparison", {})
        if null_action.get("selected") != "EXECUTE":
            return Decision(
                "STOPPED_NO_ADMISSIBLE_OUTCOME",
                "STOP_OR_SCHEDULE",
                {"active_outcome_id": None},
            )
        if not null_action.get("reason") or not null_action.get("evidence_ref"):
            return Decision("REJECTED", "NULL_ACTION_EVIDENCE_MISSING", {})

        acquisition = self.contract.get("acquisition", {})
        if acquisition.get("enabled"):
            valid = (
                acquisition.get("named_consumer")
                and acquisition.get("decision_after_capture")
                and int(acquisition.get("max_capture_attempts", 0)) > 0
                and acquisition.get("retire_after_capture") is True
                and acquisition.get("repeat_campaign_allowed") is False
            )
            if not valid:
                return Decision("REJECTED", "REJECTED_ORPHAN_DATA", {})

        try:
            fingerprint = outcome_fingerprint(active_outcome)
        except AntiSpinError as exc:
            return Decision(
                "REJECTED", "INCOMPLETE_GOAL_FINGERPRINT", {"error": str(exc)}
            )
        retired_same_lane = any(
            row.get("outcome_fingerprint") == fingerprint
            and row.get("outcome_state") in TERMINAL_OUTCOME_STATES
            for row in prior
        )
        if retired_same_lane and not active_outcome.get("reopen_evidence"):
            return Decision("REJECTED", "REOPEN_WITHOUT_NEW_EVIDENCE", {})

        return Decision(
            "ADMITTED",
            "OUTCOME_BEATS_STOP_OR_SCHEDULE",
            {"active_outcome_id": outcome_id, "outcome_fingerprint": fingerprint},
        )

    def evaluate_event(self, event: dict[str, Any]) -> Decision:
        admission = self.admit()
        if admission.state != "ADMITTED":
            return admission
        assert self.contract is not None
        outcome = self.contract["active_outcome"]
        outcome_id = outcome["id"]
        if event.get("active_outcome_id") != outcome_id:
            return Decision("REJECTED", "OUTCOME_ID_MISMATCH", {})
        if event.get("criterion_id") != outcome.get("contributes_to"):
            return Decision("REJECTED", "NO_PROGRAM_CONTRIBUTION", {})
        if not event.get("step_id"):
            return Decision("REJECTED", "MISSING_STEP_ID", {})

        allowed = outcome.get("scope", {}).get("allowed_paths", [])
        outside = [
            path
            for path in event.get("changed_files", [])
            if not _path_is_allowed(path, allowed)
        ]
        if outside:
            return Decision("REJECTED", "SCOPE_VIOLATION", {"paths": outside})
        if event.get("tests_weakened"):
            return Decision("REJECTED", "TEST_WEAKENING", {})

        verification = event.get("verification", {})
        exit_code = verification.get("exit_code")
        if (
            exit_code == 0
            and verification.get("tests_required", True)
            and int(verification.get("tests_collected", 0)) <= 0
        ):
            return Decision("REJECTED", "ZERO_TESTS", {})
        if exit_code != 0:
            signature = normalize_error_signature(str(verification.get("error", "")))
            same_failures = [
                row
                for row in self.load_ledger()
                if row.get("active_outcome_id") == outcome_id
                and row.get("error_signature") == signature
                and row.get("verification", {}).get("exit_code") != 0
            ]
            if same_failures:
                return Decision(
                    "FAILED_BUDGET",
                    "REPEATED_ERROR_STOP",
                    {"error_signature": signature},
                )
            return Decision(
                "STEP_REJECTED",
                "VERIFICATION_FAILED",
                {"error_signature": signature},
            )

        if not event.get("step_progress", []):
            return Decision("NO_PROGRESS", "NO_STEP_PROGRESS", {})
        if outcome.get("work_class") == "maintenance" and not event.get(
            "required_flow_defect", False
        ):
            return Decision(
                "MAINTENANCE_VERIFIED",
                "MAINTENANCE_IS_STEP_PROGRESS_ONLY",
                {},
            )

        requested_terminal = event.get("requested_outcome_state")
        program_delta = int(event.get("program_criterion_delta", 0))
        if requested_terminal == "RETIRED_FALSIFIED":
            if self._would_program_spin(outcome_id, program_delta):
                return Decision(
                    "PROGRAM_SPIN_DETECTED",
                    "TWO_OUTCOMES_WITHOUT_CRITERION_DELTA",
                    {},
                )
            return Decision("RETIRED_FALSIFIED", "HYPOTHESIS_FALSIFIED", {})
        if requested_terminal == "RETIRED_SUCCESS":
            satisfied = set(event.get("criteria_satisfied", []))
            if (
                program_delta <= 0
                or not self.criterion_ids.issubset(satisfied)
                or not verification.get("real_runner_evidence", False)
            ):
                return Decision("REJECTED", "OUTCOME_EVIDENCE_INCOMPLETE", {})
            return Decision(
                "READY_FOR_REVIEW",
                "AUTHORITY_LOCKED_CRITERIA_VERIFIED",
                {"outcome_state": "RETIRED_SUCCESS"},
            )

        goal_gap_delta = float(event.get("goal_gap_delta", 0))
        accepted_without_gap = sum(
            1
            for row in self.load_ledger()
            if row.get("active_outcome_id") == outcome_id
            and row.get("controller_state") == "STEP_ACCEPTED"
            and float(row.get("goal_gap_delta", 0)) <= 0
        )
        if goal_gap_delta <= 0 and accepted_without_gap >= 1:
            return Decision(
                "SUCCESS_SPIN_DETECTED",
                "TWO_ACCEPTED_STEPS_WITHOUT_GOAL_GAP_DELTA",
                {"outcome_state": "SUCCESS_SPIN_DETECTED"},
            )
        return Decision("STEP_ACCEPTED", "VERIFICATION_ACCEPTED", {})

    def _would_program_spin(self, outcome_id: str, program_delta: int) -> bool:
        if program_delta > 0:
            return False
        prior_outcomes = {
            row.get("active_outcome_id")
            for row in self.load_ledger()
            if row.get("active_outcome_id") != outcome_id
            and row.get("outcome_state") in TERMINAL_OUTCOME_STATES
            and int(row.get("program_criterion_delta", 0)) <= 0
        }
        return len(prior_outcomes) >= 1

    def record_event(self, event: dict[str, Any]) -> dict[str, Any]:
        if self.ledger_path is None:
            raise AntiSpinError("ledger_path is required to record an event")
        decision = self.evaluate_event(event)
        prior = self.load_ledger()
        outcome = (self.contract or {}).get("active_outcome") or {}
        record = {
            **event,
            "program_goal_id": self.program_goal["id"],
            "program_goal_immutable_hash": self.program_goal["immutable_hash"],
            "outcome_fingerprint": outcome_fingerprint(outcome) if outcome else None,
            "controller_state": decision.state,
            "controller_reason": decision.reason,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "sequence": len(prior) + 1,
            "previous_record_hash": prior[-1]["record_hash"] if prior else None,
        }
        if decision.details.get("error_signature"):
            record["error_signature"] = decision.details["error_signature"]
        if decision.details.get("outcome_state"):
            record["outcome_state"] = decision.details["outcome_state"]
        elif decision.state in TERMINAL_OUTCOME_STATES:
            record["outcome_state"] = decision.state
        record["record_hash"] = canonical_hash(record)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return record

    def load_ledger(self) -> list[dict[str, Any]]:
        if self.ledger_path is None or not self.ledger_path.exists():
            return []
        raw = self.ledger_path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        records: list[dict[str, Any]] = []
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                partial_tail = index == len(lines) - 1 and not raw.endswith("\n")
                if partial_tail:
                    break
                raise LedgerIntegrityError(
                    f"invalid ledger JSON at line {index + 1}"
                ) from exc
            expected_previous = records[-1]["record_hash"] if records else None
            if record.get("previous_record_hash") != expected_previous:
                raise LedgerIntegrityError(f"broken ledger chain at line {index + 1}")
            claimed_hash = record.get("record_hash")
            payload = {
                key: value for key, value in record.items() if key != "record_hash"
            }
            if claimed_hash != canonical_hash(payload):
                raise LedgerIntegrityError(f"invalid ledger hash at line {index + 1}")
            records.append(record)
        return records

    def status(self) -> dict[str, Any]:
        records = self.load_ledger()
        terminal = [
            row
            for row in records
            if row.get("outcome_state") in TERMINAL_OUTCOME_STATES
        ]
        last = records[-1] if records else None
        active_outcome_id = (last or {}).get("active_outcome_id")
        if active_outcome_id and any(
            row.get("active_outcome_id") == active_outcome_id
            and row.get("outcome_state") in TERMINAL_OUTCOME_STATES
            for row in records
        ):
            active_outcome_id = None
        return {
            "program_goal_id": self.program_goal["id"],
            "program_goal_immutable_hash": self.program_goal["immutable_hash"],
            "ledger_records": len(records),
            "retired_outcomes": len(
                {row.get("active_outcome_id") for row in terminal}
            ),
            "last_controller_state": (
                last.get("controller_state") if last else None
            ),
            "active_outcome_id": active_outcome_id,
            "ledger_integrity": "VALID",
        }
