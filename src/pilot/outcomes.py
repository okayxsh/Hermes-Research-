"""Pilot outcome classes, pure termination classification, and the validated checkpoint (no Hermes import).

termination_reason classes:
  task outcomes (outcome_valid):   env_success | action_limit | env_failure | agent_ended_incomplete | max_iterations_exhausted
  infrastructure (not task outcomes): environment_start_error | environment_error | model_transport_error |
                                      agent_runtime_error | success_unobservable
  protocol violation (M5R; neither):  protocol_violation_skill_mutation  -- dominates every other class
Only env_success can be a success, and only when the environment itself reports success is True.
"""
from __future__ import annotations

import hashlib, json
from pathlib import Path

from m4b.eventlog import Checkpoint

TASK_OUTCOMES = ("env_success", "action_limit", "env_failure", "agent_ended_incomplete", "max_iterations_exhausted")
INFRA_OUTCOMES = ("environment_start_error", "environment_error", "model_transport_error", "agent_runtime_error",
                  "success_unobservable")
VIOLATION_OUTCOMES = ("protocol_violation_skill_mutation",)


class CheckpointInvalid(RuntimeError):
    """Unreadable checkpoint, or an episode marked complete whose result record is missing/altered (fail closed)."""


def classify_termination(*, started: bool, final, ended_done: bool, env_infra: bool, last_call_error: bool,
                         session_error: bool, n_main: int, max_iterations: int, violation: bool) -> str:
    if violation:
        return "protocol_violation_skill_mutation"
    if not started:
        return "environment_start_error"
    if ended_done:
        if env_infra:
            return "environment_error"
        if final["success"] is True:
            return "env_success"
        if final["success"] is None:
            return "success_unobservable"
        return "action_limit" if final["action_count"] >= final["action_limit"] else "env_failure"
    if env_infra:
        return "environment_error"
    if last_call_error:
        return "model_transport_error"
    if session_error:
        return "agent_runtime_error"
    return "max_iterations_exhausted" if n_main >= max_iterations else "agent_ended_incomplete"


class PilotCheckpoint(Checkpoint):
    """M4B checkpoint convention + attempt counter (a killed attempt is never reused) + M5R validation."""

    def __init__(self, path: Path):
        path = Path(path)
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise CheckpointInvalid(f"unreadable checkpoint {path.name}: {e}") from e
            if not isinstance(data, dict) or not isinstance(data.get("episodes"), dict) or any(
                    not isinstance(v, dict) or v.get("status") not in ("started", "complete")
                    for v in data["episodes"].values()):
                raise CheckpointInvalid(f"checkpoint {path.name} has an invalid structure")
        super().__init__(path)

    def verified_complete(self, episode_id: str, result_dir: Path) -> bool:
        e = self.data["episodes"].get(episode_id)
        if not e or e.get("status") != "complete":
            return False
        f = Path(result_dir) / f"{episode_id}.result.json"
        if not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest() != e.get("result_sha256"):
            raise CheckpointInvalid(f"{episode_id} is marked complete but its result record is missing or altered")
        return True

    def mark_started(self, episode_id: str, task_id: str) -> None:
        prev = self.data["episodes"].get(episode_id, {})
        self.data["episodes"][episode_id] = {"status": "started", "task_id": task_id, "result_sha256": None,
                                             "attempts": prev.get("attempts", 0) + 1,
                                             "task_ids": prev.get("task_ids", []) + [task_id]}
        self._save()

    def next_attempt(self, episode_id: str) -> int:
        return self.data["episodes"].get(episode_id, {}).get("attempts", 0) + 1
