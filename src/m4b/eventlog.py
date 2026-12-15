"""Atomic writes + per-episode structured event log (virtual timestamps) + resumable checkpoint convention.

Checkpoint convention (results/<run>/checkpoint.json, rewritten atomically):
  {"episodes": {<episode_id>: {"status": "started" | "complete", "result_sha256": ..., "task_id": ...}}}
An episode is marked "started" BEFORE the agent runs and "complete" only AFTER its verified result record has been
written atomically. A crash in between leaves "started" with no result file, which `resume_plan()` reports as
INCOMPLETE (never as a success).
"""
from __future__ import annotations

import hashlib, json, os
from pathlib import Path


def atomic_write_bytes(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()


def atomic_write_json(path: Path, obj) -> str:
    return atomic_write_bytes(path, (json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n").encode("utf-8"))


class EventLog:
    """Ordered events for one episode; every event carries the CURRENT VIRTUAL time and a sequence number."""

    def __init__(self, episode_id: str, task_id: str, clock):
        self.episode_id, self.task_id, self.clock = episode_id, task_id, clock
        self.events: list = []

    def __call__(self, event: str, payload: dict) -> None:
        self.events.append({"seq": len(self.events), "virtual_time": self.clock.now_iso(), "episode_id": self.episode_id,
                            "task_id": self.task_id, "event": event, "payload": payload})

    def to_jsonl(self) -> bytes:
        return "".join(json.dumps(e, sort_keys=True, ensure_ascii=False, default=str) + "\n" for e in self.events).encode("utf-8")


class Checkpoint:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"episodes": {}}

    def _save(self):
        atomic_write_json(self.path, self.data)

    def mark_started(self, episode_id: str, task_id: str) -> None:
        self.data["episodes"][episode_id] = {"status": "started", "task_id": task_id, "result_sha256": None}
        self._save()

    def mark_complete(self, episode_id: str, result_sha256: str) -> None:
        self.data["episodes"][episode_id].update(status="complete", result_sha256=result_sha256)
        self._save()

    def is_complete(self, episode_id: str) -> bool:
        return self.data["episodes"].get(episode_id, {}).get("status") == "complete"

    def resume_plan(self, result_dir: Path) -> dict:
        """complete: verified result present with matching hash; incomplete: started without a verified result."""
        complete, incomplete = [], []
        for eid, e in sorted(self.data["episodes"].items()):
            f = result_dir / f"{eid}.result.json"
            ok = (e["status"] == "complete" and f.exists()
                  and hashlib.sha256(f.read_bytes()).hexdigest() == e["result_sha256"])
            (complete if ok else incomplete).append(eid)
        return {"complete": complete, "incomplete": incomplete}
