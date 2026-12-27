"""Minimal native episode driver (engineering only; NOT the experimental scheduler).

Per episode: restore frozen condition -> fresh virtual clock at the spec's virtual time -> driver starts the environment
episode (controlled initial state) -> FRESH Hermes AIAgent with a globally unique task id -> scripted fake model drives
native skill + ALFWorld tools -> driver reads the VERIFIED outcome from the environment (never from model text) ->
atomic logs/result -> checkpoint "complete". Unfinished environment episodes are aborted and reported as such.

Termination reasons: env_success | action_limit | env_failure | agent_ended_incomplete
"""
from __future__ import annotations

import hashlib, json, uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from m4b import alfworld_plugin as AP               # imports m4b.env_bridge first (adds RQ1 src read-only)
import rq1.bridge.episode_manager as RQ1EM          # noqa: E402  (deterministic-id rebinding target)
from m4b import hermes_session as HS
from m4b.eventlog import Checkpoint, EventLog, atomic_write_bytes, atomic_write_json

ID_NAMESPACE = uuid.UUID("9b1c6a3e-2f4d-4c1a-8e7b-0d2c5f4a6b10")   # fixed namespace for deterministic env episode ids


@dataclass
class EpisodeSpec:
    episode_id: str                 # unique RQ2 episode id (also the basis of the Hermes task id)
    condition: str                  # full | masked | archived  (engineering fixtures)
    env_task_id: str                # fixture task id, e.g. "fake-pick-and-place-m4b"
    seed: int
    action_limit: int
    virtual_time: datetime
    script_name: str
    script_fn: object               # callable(env_episode_id) -> list of fake-model responses
    max_iterations: int = 12
    identities: dict = field(default_factory=dict)

    @property
    def task_id(self) -> str:
        return f"rq2-m4b::{self.episode_id}::{self.condition}"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def run_episode(spec: EpisodeSpec, *, bridge, conditions, skill_usage, clock_cls, out_dir: Path, ckpt: Checkpoint,
                cwd: str, epoch, inject_crash_before_result: bool = False) -> dict:
    ckpt.mark_started(spec.episode_id, spec.task_id)
    cond_fp = conditions.restore(spec.condition)
    usage_before = skill_usage._usage_file().read_bytes()
    clock = clock_cls()
    clock.set(spec.virtual_time)
    log = EventLog(spec.episode_id, spec.task_id, clock)
    AP.bind(bridge, log)
    log("episode_start", {"condition": spec.condition, "condition_fingerprint": cond_fp, "identities": spec.identities,
                          "env_task_id": spec.env_task_id, "seed": spec.seed, "action_limit": spec.action_limit,
                          "script": spec.script_name})
    det_id = str(uuid.uuid5(ID_NAMESPACE, spec.task_id))
    orig_uuid4 = RQ1EM.uuid4
    RQ1EM.uuid4 = lambda: det_id                      # runtime rebinding (RQ1 file untouched)
    try:
        start = bridge.start(env_task_id=spec.env_task_id, split="fixture", seed=spec.seed,
                             action_limit=spec.action_limit, hermes_task_id=spec.task_id,
                             run_id="rq2-m4b", attempt_id=spec.episode_id)
    finally:
        RQ1EM.uuid4 = orig_uuid4
    env_eid = start["episode_id"]
    log("env_start", {"response": start})
    user_message = (f"ALFWorld episode {env_eid}.\nTask: {start['instruction']}\nObservation: {start['observation']}\n"
                    f"Admissible actions: {', '.join(start['admissible_actions'])}\n"
                    f"Use alfworld_step with episode_id={env_eid}. You may consult the skill library.\nBefore acting, use skills_list to find the best-matching skill for this task, then call skill_view on that skill by its exact name.")
    try:
        tr = HS.run(script=spec.script_fn(env_eid), user_message=user_message, task_id=spec.task_id, clock=clock,
                    skill_usage=skill_usage, cwd=cwd, max_iterations=spec.max_iterations)
        final = bridge.status(env_eid)
        if final["done"]:
            reason = "env_success" if final["success"] else (
                "action_limit" if final["action_count"] >= final["action_limit"] else "env_failure")
        else:
            final = bridge.abort(env_eid, "agent ended the conversation before a terminal environment state")
            reason = "agent_ended_incomplete"
        log("env_terminal", {"response": final, "termination_reason": reason})
    finally:
        bridge.release()
        AP.bind(bridge, None)
    usage_after = skill_usage._usage_file().read_bytes()
    ub, ua = json.loads(usage_before), json.loads(usage_after)
    activity = {s: {k: [ub.get(s, {}).get(k), ua.get(s, {}).get(k)] for k in
                    ("use_count", "view_count", "last_used_at", "last_viewed_at", "state")
                    if ub.get(s, {}).get(k) != ua.get(s, {}).get(k)}
                for s in sorted(set(ub) | set(ua)) if ub.get(s) != ua.get(s)}
    results = HS.tool_results(tr)
    listed = next((sorted(x["name"] for x in json.loads(r["content"]).get("skills", []))
                   for r in results if r["tool"] == "skills_list"), None)
    viewed = [{"name": json.loads(r["arguments"] or "{}").get("name"), "success": bool(json.loads(r["content"]).get("success")),
               "dedup": bool(json.loads(r["content"]).get("dedup"))} for r in results if r["tool"] == "skill_view"]
    env_steps = [json.loads(r["content"]) | {"_action": json.loads(r["arguments"] or "{}").get("action")}
                 for r in results if r["tool"] == "alfworld_step"]
    if inject_crash_before_result:
        raise RuntimeError("INJECTED CRASH before the verified result was written (checkpoint test)")
    # Real-time values are kept OUT of hashed artifacts: Hermes stamps its conversation-history messages with real
    # time.time() (not model-facing; M4A §4) and wall seconds vary. Both go to a non-hashed sidecar.
    hist_ts = [m.get("timestamp") for m in tr["messages"] if isinstance(m, dict)]
    messages = [{k: v for k, v in m.items() if k != "timestamp"} if isinstance(m, dict) else m for m in tr["messages"]]
    transcript = {"episode_id": spec.episode_id, "task_id": spec.task_id, "condition": spec.condition,
                  "user_message": user_message, **{k: tr[k] for k in ("api_mode", "valid_tool_names", "skill_nudge_interval",
                  "background_review_spawn_calls", "final_response", "model_requests")}, "messages": messages}
    t_sha = atomic_write_json(out_dir / f"{spec.episode_id}.transcript.json", transcript)
    atomic_write_json(out_dir / f"{spec.episode_id}.nonhashed-realtime.json",
                      {"note": "real-clock values excluded from hashed artifacts", "wall_seconds": tr["wall_seconds"],
                       "hermes_history_message_timestamps": hist_ts})
    e_sha = atomic_write_bytes(out_dir / f"{spec.episode_id}.events.jsonl", log.to_jsonl())
    md = [f"# Episode {spec.episode_id} ({spec.condition})", f"task_id: {spec.task_id}", f"virtual_time: {clock.now_iso()}",
          f"termination: {reason}", "", f"USER: {user_message}", ""]
    for r in results:
        md += [f"TOOL CALL {r['tool']} {r['arguments']}", f"TOOL RESULT: {str(r['content'])[:600]}", ""]
    md.append(f"FINAL (model text, not the outcome): {tr['final_response']}")
    atomic_write_bytes(out_dir / f"{spec.episode_id}.transcript.md", "\n".join(md).encode("utf-8"))
    result = {
        "schema": "rq2-m4b-episode-result-v1", "episode_id": spec.episode_id, "task_id": spec.task_id,
        "condition": spec.condition, "condition_fingerprint": cond_fp, "identities": spec.identities,
        "env_backend": "rq1.bridge.environment.FakeALFWorldAdapter (fixture)", "env_task_id": spec.env_task_id,
        "env_episode_id": env_eid, "virtual_time": clock.now_iso(), "script": spec.script_name,
        "verified_outcome": {"done": final["done"], "success": final["success"], "aborted": final["aborted"],
                             "action_count": final["action_count"], "action_limit": final["action_limit"],
                             "termination_reason": reason},
        "tools_offered_first_request": tr["model_requests"][0]["tools_offered"] if tr["model_requests"] else [],
        "skills_listed": listed, "skills_viewed": viewed,
        "env_actions": [{"action": s.get("_action"), "action_valid": s.get("action_valid"), "success": s.get("success"),
                         "error_type": s.get("error_type"), "observation": s.get("observation")} for s in env_steps],
        "tool_errors": [r["tool"] for r in results if '"success": false' in str(r["content"]).lower()],
        "skill_activity_changes": activity,
        "usage_before_sha256": _sha(usage_before), "usage_after_sha256": _sha(usage_after),
        "transcript_sha256": t_sha, "events_sha256": e_sha,
    }
    r_sha = atomic_write_json(out_dir / f"{spec.episode_id}.result.json", result)
    ckpt.mark_complete(spec.episode_id, r_sha)
    return result
