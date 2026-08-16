from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Any

from .anti_spin import canonical_hash, normalize_error_signature


class V3OneShotError(RuntimeError):
    """Raised when the frozen V3 evaluation cannot legally transition state."""


def file_sha256(path: str | Path) -> str:
    return sha256(Path(path).read_bytes()).hexdigest()


def initial_v3_state(protocol_id: str, protocol_hash: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "protocol_id": protocol_id,
        "protocol_hash": protocol_hash,
        "status": "NOT_STARTED",
        "attempts": 0,
        "started_at": None,
        "finished_at": None,
        "terminal_decision": None,
        "candidate_manifest_hash": None,
        "error_signature": None,
        "order_authorized": False,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class V3OneShotGuard:
    def __init__(
        self,
        state_path: str | Path,
        protocol_path: str | Path,
    ) -> None:
        self.state_path = Path(state_path)
        self.protocol_path = Path(protocol_path)

    def _load(self) -> dict[str, Any]:
        if self.state_path.is_symlink():
            raise V3OneShotError("V3_STATE_REPARSE_POINT_FORBIDDEN")
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise V3OneShotError("V3_STATE_INVALID") from exc
        protocol = json.loads(self.protocol_path.read_text(encoding="utf-8"))
        expected_hash = file_sha256(self.protocol_path)
        if (
            state.get("schema_version") != 1
            or state.get("protocol_id") != protocol.get("protocol_id")
            or state.get("protocol_hash") != expected_hash
            or state.get("order_authorized") is not False
        ):
            raise V3OneShotError("V3_STATE_PROTOCOL_MISMATCH")
        return state

    def _write(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        if temporary.exists() or temporary.is_symlink():
            raise V3OneShotError("V3_STATE_TEMP_ALREADY_EXISTS")
        encoded = json.dumps(state, ensure_ascii=False, indent=2) + chr(10)
        try:
            with temporary.open("x", encoding="utf-8", newline=chr(10)) as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.state_path)
        finally:
            if temporary.exists() and not temporary.is_symlink():
                temporary.unlink()

    def status(self) -> dict[str, Any]:
        return self._load()

    def begin(self) -> dict[str, Any]:
        state = self._load()
        if state.get("status") != "NOT_STARTED" or int(state.get("attempts", -1)) != 0:
            raise V3OneShotError("V3_EVALUATION_ALREADY_ATTEMPTED")
        state = {
            **state,
            "status": "RUNNING",
            "attempts": 1,
            "started_at": _now(),
            "finished_at": None,
            "terminal_decision": None,
            "candidate_manifest_hash": None,
            "error_signature": None,
            "order_authorized": False,
        }
        self._write(state)
        return state

    def complete(
        self,
        terminal_decision: str,
        candidate_manifest: dict[str, Any],
    ) -> dict[str, Any]:
        state = self._load()
        if state.get("status") != "RUNNING" or int(state.get("attempts", -1)) != 1:
            raise V3OneShotError("V3_EVALUATION_NOT_RUNNING")
        if terminal_decision not in {
            "FORWARD_OBSERVATION_CANDIDATE_ONLY",
            "NO_FORWARD_CANDIDATE_AND_RETIRE_V3",
        }:
            raise V3OneShotError("V3_TERMINAL_DECISION_INVALID")
        state = {
            **state,
            "status": "COMPLETED",
            "finished_at": _now(),
            "terminal_decision": terminal_decision,
            "candidate_manifest_hash": canonical_hash(candidate_manifest),
            "error_signature": None,
            "order_authorized": False,
        }
        self._write(state)
        return state

    def fail(self, error: BaseException) -> dict[str, Any]:
        state = self._load()
        if state.get("status") != "RUNNING" or int(state.get("attempts", -1)) != 1:
            return state
        state = {
            **state,
            "status": "FAILED_BUDGET",
            "finished_at": _now(),
            "terminal_decision": "FAILED_BUDGET_AND_RETIRE_V3",
            "candidate_manifest_hash": None,
            "error_signature": normalize_error_signature(
                f"{type(error).__name__}: {error}"
            ),
            "order_authorized": False,
        }
        self._write(state)
        return state