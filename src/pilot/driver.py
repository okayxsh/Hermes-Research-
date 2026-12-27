"""Pilot episode driver: the M4B driver contract (M4B files reused unchanged) with a pluggable model session and backend.

Per episode: skip if already complete (no duplication) -> attempt n recorded in the checkpoint -> restore the frozen
condition -> fresh virtual clock -> event log -> controlled environment start (deterministic env id per Hermes task id,
which is attempt-unique) -> FRESH Hermes AIAgent -> outcome read from the ENVIRONMENT (never from model text) -> atomic
artifacts -> checkpoint "complete". Data produced here is engineering/feasibility data, never a scientific estimate.

verified_outcome.termination_reason:
  task outcomes (outcome_valid = true):
    env_success | action_limit | env_failure | agent_ended_incomplete | max_iterations_exhausted
  infrastructure (outcome_valid = false; success = false; never counted as a task failure):
    environment_start_error | environment_error | model_transport_error | agent_runtime_error | success_unobservable
Only env_success has success = true, and only when the environment itself reports success is True.
"""
from __future__ import annotations

import hashlib, json, uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from m4b import alfworld_plugin as AP                       # binds the bridge used by the plugin's tool handlers
import rq1.bridge.episode_manager as RQ1EM                  # noqa: E402  (deterministic-id rebinding target)
from m4b.eventlog import EventLog, atomic_write_bytes, atomic_write_json
from pilot import session as PS
from pilot.model_adapter import call_stats, contract_check, split_realtime
from pilot.outcomes import (CheckpointInvalid, INFRA_OUTCOMES, PilotCheckpoint, TASK_OUTCOMES,  # noqa: F401
                            VIOLATION_OUTCOMES, classify_termination)

ID_NAMESPACE = uuid.UUID("5d0e3f9a-6c1b-4f7e-9a2d-3b8c7e1f0a42")      # pilot namespace (distinct from M4B's)


@dataclass
class PilotEpisodeSpec:
    episode_id: str
    condition: str                  # full (pilot); masked/archived only for fixture checks
    env_task_id: str
    split: str                      # "fixture" (fake backend) | "valid_seen" (real backend)
    seed: int
    action_limit: int
    virtual_time: datetime
    max_iterations: int
    run_id: str
    phase: str                      # gate name, e.g. "G4"
    identities: dict = field(default_factory=dict)

    def task_id(self, attempt: int) -> str:
        return f"rq2-pilot::{self.run_id}::{self.phase}::{self.episode_id}::{self.condition}::a{attempt}"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _json(s):
    try:
        v = json.loads(s) if isinstance(s, str) else s
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def skill_tree(root: Path | None) -> dict | None:
    """Content digest of the skill tree (SKILL.md files incl. .archive), excluding usage telemetry/lock/tmp files.
    Detects skill WRITES during an episode (the `skills` toolset offers skill_manage; see design review A13)."""
    if root is None:
        return None
    files = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and not p.name.startswith(".usage") and not p.name.endswith((".tmp", ".lock")):
            files[p.relative_to(root).as_posix()] = _sha(p.read_bytes())
    return {"sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(), "files": files}


def user_message_for(start: dict) -> str:
    return (f"ALFWorld episode {start['episode_id']}.\nTask: {start['instruction']}\nObservation: {start['observation']}\n"
            f"Admissible actions: {', '.join(start['admissible_actions'])}\n"
            f"Use alfworld_step with episode_id={start['episode_id']}. You may consult the skill library.\nBefore acting, use skills_list to find the best-matching skill for this task, then call skill_view on that skill by its exact name.")


def run_pilot_episode(spec: PilotEpisodeSpec, *, bridge, conditions, skill_usage, clock_cls, out_dir: Path,
                      ckpt: PilotCheckpoint, cwd: str, endpoint, recorder, model_label: str, data_class: str,
                      main_factory=None, inject_crash_before_result: bool = False, skills_root: Path | None = None,
                      library_guard=None) -> dict:
    from pilot import library_guard_plugin as LGP
    if ckpt.verified_complete(spec.episode_id, out_dir):
        return {"skipped": "already complete", "episode_id": spec.episode_id}
    attempt = ckpt.next_attempt(spec.episode_id)
    task_id = spec.task_id(attempt)
    cond_fp = conditions.restore(spec.condition)
    rebuild_before = library_guard.rebuild_and_verify(spec.condition) if library_guard else None  # fail closed
    ckpt.mark_started(spec.episode_id, task_id)
    attempts_mark = len(LGP.STATE["attempts"])
    tree_before = skill_tree(skills_root)
    usage_before = skill_usage._usage_file().read_bytes()
    clock = clock_cls()
    clock.set(spec.virtual_time)
    log = EventLog(spec.episode_id, task_id, clock)
    AP.bind(bridge, log)
    log("episode_start", {"condition": spec.condition, "condition_fingerprint": cond_fp, "attempt": attempt,
                          "env_task_id": spec.env_task_id, "split": spec.split, "seed": spec.seed,
                          "action_limit": spec.action_limit, "max_iterations": spec.max_iterations,
                          "env_backend": bridge.backend, "model_backend": model_label})
    det_id = str(uuid.uuid5(ID_NAMESPACE, task_id))
    tr, final, env_eid, user_message, reason = None, None, None, None, None
    ended_done, env_infra, main = False, [], []
    orig_uuid4 = RQ1EM.uuid4
    RQ1EM.uuid4 = lambda: det_id                    # runtime rebinding (RQ1 file untouched)
    try:
        start = bridge.start(env_task_id=spec.env_task_id, split=spec.split, seed=spec.seed,
                             action_limit=spec.action_limit, hermes_task_id=task_id,
                             run_id=f"rq2-pilot-{spec.run_id}", attempt_id=f"{spec.episode_id}-a{attempt}")
    except Exception as e:  # noqa: BLE001
        start, reason = None, "environment_start_error"
        log("env_start_error", {"type": type(e).__name__, "message": str(e)[:500]})
    finally:
        RQ1EM.uuid4 = orig_uuid4
    try:
        if start is not None:
            env_eid = start["episode_id"]
            log("env_start", {"response": start})
            user_message = user_message_for(start)
            tr = PS.run(endpoint=endpoint, recorder=recorder, user_message=user_message, task_id=task_id, clock=clock,
                        skill_usage=skill_usage, cwd=cwd, max_iterations=spec.max_iterations, main_factory=main_factory)
            results = PS.tool_results(tr)
            env_infra = [r for r in results if r["tool"] in AP.MODEL_TOOLS
                         and _json(r["content"]).get("error_type") == "bridge_error"
                         and (_json(r["content"]).get("status_code") or 0) >= 500]
            main = [c for c in tr["model_calls"] if c["origin"] == "main"]
            final = bridge.status(env_eid)
            ended_done = bool(final["done"] and not final["aborted"])
            if not ended_done:
                final = bridge.abort(env_eid, "agent ended the conversation before a terminal environment state")
    finally:
        bridge.release()
        AP.bind(bridge, None)
    post = library_guard.post_check(spec.condition, clock.now_iso()) if library_guard else None
    reason = classify_termination(started=start is not None, final=final, ended_done=ended_done,
                                  env_infra=bool(env_infra), last_call_error=bool(main and main[-1]["error"] is not None),
                                  session_error=bool(tr and tr.get("session_error") is not None), n_main=len(main),
                                  max_iterations=spec.max_iterations, violation=bool(post and post["violation"]))
    log("env_terminal", {"response": final, "termination_reason": reason, "library_post_check": post})
    if inject_crash_before_result:
        raise RuntimeError("INJECTED CRASH before the verified result was written (checkpoint test)")
    usage_after = skill_usage._usage_file().read_bytes()
    tree_after = skill_tree(skills_root)
    library = None if tree_before is None else {
        "changed_by_episode": tree_before["sha256"] != tree_after["sha256"],
        "new_files": sorted(set(tree_after["files"]) - set(tree_before["files"])),
        "removed_files": sorted(set(tree_before["files"]) - set(tree_after["files"])),
        "modified_files": sorted(k for k in set(tree_before["files"]) & set(tree_after["files"])
                                 if tree_before["files"][k] != tree_after["files"][k])}
    ub, ua = json.loads(usage_before), json.loads(usage_after)
    activity = {s: {k: [ub.get(s, {}).get(k), ua.get(s, {}).get(k)] for k in
                    ("use_count", "view_count", "last_used_at", "last_viewed_at", "state")
                    if ub.get(s, {}).get(k) != ua.get(s, {}).get(k)}
                for s in sorted(set(ub) | set(ua)) if ub.get(s) != ua.get(s)}
    tr = tr or {"model_calls": [], "messages": [], "final_response": None, "session_error": None, "wall_seconds": 0.0}
    results = PS.tool_results(tr)
    listed = next((sorted(x.get("name") for x in _json(r["content"]).get("skills", []) if isinstance(x, dict))
                   for r in results if r["tool"] == "skills_list"), None)
    viewed = [{"name": _json(r["arguments"] or "{}").get("name"), "success": bool(_json(r["content"]).get("success")),
               "dedup": bool(_json(r["content"]).get("dedup"))} for r in results if r["tool"] == "skill_view"]
    env_steps = [_json(r["content"]) | {"_action": _json(r["arguments"] or "{}").get("action")}
                 for r in results if r["tool"] == "alfworld_step"]
    hashed_calls, rt_calls = split_realtime(tr["model_calls"])
    hist_ts = [m.get("timestamp") for m in tr["messages"] if isinstance(m, dict)]
    messages = [{k: v for k, v in m.items() if k != "timestamp"} if isinstance(m, dict) else m for m in tr["messages"]]
    transcript = {"episode_id": spec.episode_id, "task_id": task_id, "attempt": attempt, "condition": spec.condition,
                  "user_message": user_message,
                  **{k: tr.get(k) for k in ("api_mode", "provider", "valid_tool_names", "skill_nudge_interval",
                                            "disable_streaming", "ollama_num_ctx", "compressor_context_length",
                                            "api_max_retries", "auto_recovery_cycles", "background_review_spawn_calls",
                                            "final_response", "session_error", "result_keys")},
                  "messages": messages}
    t_sha = atomic_write_json(out_dir / f"{spec.episode_id}.transcript.json", transcript)
    c_sha = atomic_write_bytes(out_dir / f"{spec.episode_id}.model-calls.jsonl",
                               "".join(json.dumps(c, sort_keys=True, ensure_ascii=False, default=str) + "\n"
                                       for c in hashed_calls).encode("utf-8"))
    atomic_write_json(out_dir / f"{spec.episode_id}.nonhashed-realtime.json",
                      {"note": "real-clock values; excluded from hashed artifacts", "wall_seconds": tr.get("wall_seconds"),
                       "model_call_wall": rt_calls, "hermes_history_message_timestamps": hist_ts})
    e_sha = atomic_write_bytes(out_dir / f"{spec.episode_id}.events.jsonl", log.to_jsonl())
    md = [f"# Episode {spec.episode_id} ({spec.condition}, attempt {attempt})", f"task_id: {task_id}",
          f"data_class: {data_class}", f"env_backend: {bridge.backend}", f"model_backend: {model_label}",
          f"virtual_time: {clock.now_iso()}", f"termination: {reason}", "", f"USER: {user_message}", ""]
    for r in results:
        md += [f"TOOL CALL {r['tool']} {r['arguments']}", f"TOOL RESULT: {str(r['content'])[:600]}", ""]
    md.append(f"FINAL (model text, not the outcome): {tr.get('final_response')}")
    atomic_write_bytes(out_dir / f"{spec.episode_id}.transcript.md", "\n".join(md).encode("utf-8"))
    infra = reason in INFRA_OUTCOMES
    violation = reason in VIOLATION_OUTCOMES
    attempts = LGP.STATE["attempts"][attempts_mark:]
    rebuild_after = library_guard.rebuild_and_verify(spec.condition) if (library_guard and violation) else None
    stats = call_stats(tr["model_calls"])
    result = {
        "schema": "rq2-pilot-episode-result-v1", "data_class": data_class, "scientific_use": "prohibited",
        "episode_id": spec.episode_id, "task_id": task_id, "attempt": attempt, "phase": spec.phase,
        "run_id": spec.run_id, "condition": spec.condition, "condition_fingerprint": cond_fp,
        "identities": spec.identities, "env_backend": bridge.backend, "model_backend": model_label,
        "env_task_id": spec.env_task_id, "split": spec.split, "env_episode_id": env_eid,
        "virtual_time": clock.now_iso(),
        "verified_outcome": {"termination_reason": reason, "outcome_valid": reason in TASK_OUTCOMES,
                             "infrastructure_failure": infra, "protocol_violation": violation,
                             "success": bool(final and final["done"] and not final["aborted"] and final["success"] is True
                                             and reason == "env_success"),
                             "env_reported_success": None if final is None else final["success"],
                             "done": None if final is None else final["done"],
                             "aborted": None if final is None else final["aborted"],
                             "action_count": None if final is None else final["action_count"],
                             "action_limit": spec.action_limit},
        "model_call_stats": stats,
        "request_contract": contract_check(tr["model_calls"], endpoint),
        "session_error": tr.get("session_error"),
        "skills_listed": listed, "skills_viewed": viewed,
        "env_actions": [{"action": s.get("_action"), "action_valid": s.get("action_valid"), "success": s.get("success"),
                         "error_type": s.get("error_type"), "status_code": s.get("status_code"),
                         "observation": s.get("observation")} for s in env_steps],
        "tool_errors": [r["tool"] for r in results if '"success": false' in str(r["content"]).lower()],
        "skill_activity_changes": activity, "skill_library_writes": library,
        "skill_manage_calls": sum(1 for r in results if r["tool"] == "skill_manage"),
        "skill_mutation_attempts": attempts,
        "skill_mutation_attempts_blocked": sum(1 for a in attempts if a.get("blocked")),
        "skill_mutations_effective": None if post is None else {k: post[k] for k in
                                                                 ("content_mutations", "metadata_mutations", "violation")},
        "library_guard": None if library_guard is None else {"rebuild_before": rebuild_before,
                                                             "rebuild_after_violation": rebuild_after,
                                                             "telemetry_changes": post["telemetry_changes"]},
        "usage_before_sha256": _sha(usage_before), "usage_after_sha256": _sha(usage_after),
        "transcript_sha256": t_sha, "model_calls_sha256": c_sha, "events_sha256": e_sha,
    }
    r_sha = atomic_write_json(out_dir / f"{spec.episode_id}.result.json", result)
    ckpt.mark_complete(spec.episode_id, r_sha)
    return result
