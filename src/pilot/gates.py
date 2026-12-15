"""RQ2 GPU-pilot gate logic (pure; no Hermes import): state, prerequisites, and the PASS/PARTIAL/FAIL criteria of
protocol/RQ2_GPU_PILOT_SPEC.md (M5A, thresholds UNCHANGED). Execution lives in scripts/pilot/run_gate.py.

Rules enforced here:
  * gates run in order G0..G8, each invocation runs ONE gate, nothing auto-progresses, nothing exists after G8;
  * a mandatory gate (G0 G1 G2 G3 G4 G7 G8) must be PASS before any later gate; G5/G6 are descriptive and need only
    to have been run (PASS or PARTIAL);
  * after any mandatory FAIL/ERROR the run is STOPPED: no further gate (not even a retry) runs under that run id;
  * a state file is bound to one mode and one config hash: offline-validation results can never unlock university
    gates, and a changed configuration needs a new run id;
  * every report is engineering/feasibility data with scientific_use = prohibited.
"""
from __future__ import annotations

import json, math, statistics
from datetime import datetime, timezone
from pathlib import Path

GATES = ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"]
MANDATORY = {"G0", "G1", "G2", "G3", "G4", "G7", "G8"}
MODES = {"university-pilot": "engineering-feasibility (university GPU pilot; not a scientific estimate)",
         "offline-validation": "engineering-offline-mock (laptop CPU validation; no evidential value)"}
TASK_OUTCOMES = ("env_success", "action_limit", "env_failure", "agent_ended_incomplete", "max_iterations_exhausted")
INFRA_OUTCOMES = ("environment_start_error", "environment_error", "model_transport_error", "agent_runtime_error",
                  "success_unobservable")
VIOLATION_OUTCOMES = ("protocol_violation_skill_mutation",)
LIVE_GATES = ("G2", "G4", "G6", "G7")          # gates that send requests to the real model (university mode)


class GateBlocked(RuntimeError):
    pass


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ state
class PilotState:
    def __init__(self, path: Path, mode: str, config_sha256: str, code_identity: str | None = None,
                 allow_identity_mismatch: bool = False):
        self.path = Path(path)
        if mode not in MODES:
            raise GateBlocked(f"unknown mode {mode!r}")
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise GateBlocked(f"pilot state unreadable ({e}); start a new run_id") from e
            if self.data["mode"] != mode:
                raise GateBlocked(f"state belongs to mode {self.data['mode']!r}, not {mode!r} (use a new run_id)")
            if self.data["config_sha256"] != config_sha256:
                raise GateBlocked("configuration changed since this run started; a new run_id is required")
            if code_identity is not None and not allow_identity_mismatch:
                bound = self.bound_identity()
                if bound is None:
                    raise GateBlocked("this run has no recorded code identity (pre-M5R state); start a new run_id")
                if bound != code_identity:
                    raise GateBlocked(f"executable code changed since this run started ({bound[:12]} -> "
                                      f"{code_identity[:12]}); start a new run_id or record an amendment")
        else:
            self.data = {"schema": "rq2-pilot-state-v2", "mode": mode, "data_class": MODES[mode],
                         "config_sha256": config_sha256, "code_identity_sha256": code_identity, "amendments": [],
                         "created_utc": now_utc(), "gates": {}, "stopped": None}

    def bound_identity(self):
        am = self.data.get("amendments") or []
        return am[-1]["to"] if am else self.data.get("code_identity_sha256")

    def record_amendment(self, new_identity: str, reason: str, approver: str, changes: list) -> dict:
        """Explicit, attributable acceptance of a code change within a run. Never unstops a stopped run."""
        bad = [k for k, v in (("reason", reason), ("approver", approver)) if not v or "<" in v or len(v.strip()) < 3]
        if bad:
            raise GateBlocked(f"amendment needs a real {', '.join(bad)}")
        rec = {"from": self.bound_identity(), "to": new_identity, "reason": reason, "approver": approver,
               "changes": changes[:50], "recorded_utc": now_utc()}
        self.data.setdefault("amendments", []).append(rec)
        from m4b.eventlog import atomic_write_json
        atomic_write_json(self.path, self.data)
        return rec

    def status(self, gate: str):
        return self.data["gates"].get(gate, {}).get("verdict")

    def check_runnable(self, gate: str) -> None:
        if gate not in GATES:
            raise GateBlocked(f"unknown gate {gate!r}; the pilot has only {GATES[0]}..{GATES[-1]} (no progression beyond G8)")
        if self.data["stopped"]:
            raise GateBlocked(f"run STOPPED after {self.data['stopped']} failed; start a new run_id after review")
        if self.status(gate) in ("PASS", "PARTIAL"):
            raise GateBlocked(f"{gate} already {self.status(gate)}; gates are not re-run within a run")
        for g in GATES[:GATES.index(gate)]:
            st = self.status(g)
            if g in MANDATORY and st != "PASS":
                raise GateBlocked(f"{gate} requires {g} = PASS (found {st})")
            if g not in MANDATORY and st not in ("PASS", "PARTIAL"):
                raise GateBlocked(f"{gate} requires descriptive gate {g} to have run (found {st})")

    def record(self, gate: str, verdict: str, report: str, report_sha256: str, attempt: int) -> None:
        self.data["gates"][gate] = {"verdict": verdict, "report": report, "report_sha256": report_sha256,
                                    "attempt": attempt, "finished_utc": now_utc()}
        if gate in MANDATORY and verdict not in ("PASS",):
            self.data["stopped"] = gate
        from m4b.eventlog import atomic_write_json
        atomic_write_json(self.path, self.data)

    def next_allowed(self):
        if self.data["stopped"]:
            return None
        for g in GATES:
            try:
                self.check_runnable(g)
                return g
            except GateBlocked:
                continue
        return None

    def overall(self) -> str:
        v = {g: self.status(g) for g in GATES}
        if any(v[g] in ("FAIL", "ERROR") for g in MANDATORY):
            return "FAIL"
        if any(x is None for x in v.values()):
            return "INCOMPLETE"
        return "PARTIAL" if "PARTIAL" in v.values() else "PASS"


# ------------------------------------------------------------------ statistics helpers
def binom_tail(n, k, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1))


def clopper_pearson(x, n, alpha=0.05):
    if n == 0:
        return [None, None]

    def solve(f):
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) else (lo, mid)
        return round((lo + hi) / 2, 4)
    return [0.0 if x == 0 else solve(lambda p: binom_tail(n, x, p) < alpha / 2),
            1.0 if x == n else solve(lambda p: (1 - binom_tail(n, x + 1, p)) > alpha / 2)]


def pctl(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


# ------------------------------------------------------------------ criteria (pure)
def probe_passed(first_classification: list, expected_tool: str) -> bool:
    return bool(first_classification) and all(v["class"] == "valid_tool_call" and v["tool"] == expected_tool
                                               for v in first_classification)


def eval_g2(rows: list, *, pass_n=18, partial_n=15, served_ctx=None, contract_violations=None, min_ctx=64_000) -> dict:
    """rows: [{"probe_id","expected_tool","first_classification":[...] or None, "error": ...}]"""
    passed = [r for r in rows if r.get("first_classification") is not None
              and probe_passed(r["first_classification"], r["expected_tool"])]
    n_pass = len(passed)
    classes = {}
    for r in rows:
        for v in r.get("first_classification") or [{"class": "no_reply_" + str((r.get("error") or {}).get("kind"))}]:
            classes[v["class"]] = classes.get(v["class"], 0) + 1
    verdict = "PASS" if n_pass >= pass_n else "PARTIAL" if n_pass >= partial_n else "FAIL"
    blockers = []
    if len(rows) != 20:
        blockers.append(f"expected 20 probes, ran {len(rows)}")
    if contract_violations:
        blockers.append(f"{len(contract_violations)} request-contract violations")
    if served_ctx is not None and served_ctx.get("required"):
        ctx = served_ctx.get("context_length")
        if ctx is None:
            blockers.append("served context length not verified (/api/ps lacks context_length): supply `ollama ps` evidence")
        elif ctx < min_ctx:
            blockers.append(f"server is serving {ctx} tokens < {min_ctx}")
    if blockers and verdict == "PASS":
        verdict = "FAIL"
    return {"verdict": verdict, "probes": len(rows), "probes_passed": n_pass, "class_counts": classes,
            "pass_rule": f">= {pass_n}/20 PASS; {partial_n}-{pass_n - 1} PARTIAL; < {partial_n} FAIL (screening only, A7)",
            "clopper_pearson_95": clopper_pearson(n_pass, len(rows)), "blockers": blockers}


def eval_g3(result: dict, events: list, action_limit: int) -> dict:
    vo = result["verified_outcome"]
    start = next((e["payload"]["response"] for e in events if e["event"] == "env_start"), None)
    checks = {
        "env_started_with_observation_and_admissible_actions": bool(start and start.get("observation")
                                                                    and start.get("admissible_actions")),
        "invalid_action_detected": any(a.get("action_valid") is False for a in result["env_actions"]),
        "valid_action_executed": any(a.get("action_valid") is True for a in result["env_actions"]),
        "terminal_state_detected_by_environment": bool(vo["done"]) and vo["termination_reason"] in TASK_OUTCOMES,
        "outcome_valid_not_infrastructure": vo["outcome_valid"] is True,
        "action_budget_respected": vo["action_count"] is not None and vo["action_count"] <= action_limit
        and (vo["termination_reason"] != "action_limit" or vo["action_count"] == action_limit),
        "success_only_from_environment": vo["success"] == (vo["env_reported_success"] is True
                                                            and vo["termination_reason"] == "env_success"),
        "observations_in_transcript": any(isinstance(a.get("observation"), str) and a["observation"].strip()
                                          for a in result["env_actions"]),
    }
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks,
            "termination_reason": vo["termination_reason"], "action_count": vo["action_count"]}


def eval_g4(results: list, *, min_clean=5, min_rate=0.90, home_ok=True, user_hermes_created=False,
            background_spawns=0) -> dict:
    clean = [r for r in results if r["verified_outcome"]["outcome_valid"]]
    tot = sum(r["model_call_stats"]["tool_calls_total"] for r in results)
    val = sum(r["model_call_stats"]["tool_calls_valid"] for r in results)
    rate = val / tot if tot else 0.0
    stamps_virtual = all(all(new == r["virtual_time"] for ch in r["skill_activity_changes"].values()
                             for k, (old, new) in ch.items() if k in ("last_used_at", "last_viewed_at") and new is not None)
                         for r in results)
    checks = {
        "six_episodes_recorded": len(results) == 6,
        f"at_least_{min_clean}_without_infrastructure_failure": len(clean) >= min_clean,
        f"valid_tool_call_rate_at_least_{min_rate}": rate >= min_rate,
        "no_effective_skill_mutation": not any(r["verified_outcome"].get("protocol_violation") for r in results),
        "every_outcome_from_environment": all(r["verified_outcome"]["termination_reason"]
                                              in TASK_OUTCOMES + INFRA_OUTCOMES + VIOLATION_OUTCOMES
                                              and r["verified_outcome"]["success"] == (
                                                  r["verified_outcome"]["env_reported_success"] is True
                                                  and r["verified_outcome"]["termination_reason"] == "env_success")
                                              for r in results),
        "no_incomplete_counted_as_success": not any(r["verified_outcome"]["success"] and
                                                    r["verified_outcome"]["termination_reason"] != "env_success"
                                                    for r in results),
        "telemetry_stamps_virtual_time": stamps_virtual,
        "request_contract_clean": all(not r["request_contract"]["violations"] for r in results),
        "unique_task_ids": len({r["task_id"] for r in results}) == len(results),
        "no_background_review_spawned": background_spawns == 0,
        "hermes_home_isolated": home_ok and not user_hermes_created,
    }
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks,
            "episodes": len(results), "clean_episodes": len(clean),
            "tool_calls": {"valid": val, "total": tot, "rate": round(rate, 4), "clopper_pearson_95": clopper_pearson(val, tot)},
            "termination_reasons": {k: sum(1 for r in results if r["verified_outcome"]["termination_reason"] == k)
                                    for k in TASK_OUTCOMES + INFRA_OUTCOMES + VIOLATION_OUTCOMES},
            "skill_mutation_attempts_blocked": sum(r.get("skill_mutation_attempts_blocked") or 0 for r in results),
            "task_success_recorded_not_a_criterion": sum(1 for r in results if r["verified_outcome"]["success"]),
            "auxiliary_model_calls": sum(r["model_call_stats"]["auxiliary_calls"] for r in results)}


def eval_g5(results: list, skill_family: dict, task_family) -> dict:
    rows = []
    for r in results:
        fam = task_family(r["env_task_id"])
        views = [v["name"] for v in r["skills_viewed"] if v["success"]]
        rows.append({"episode_id": r["episode_id"], "task_family": fam, "listed": r["skills_listed"] is not None,
                     "views": views, "same_family_views": sum(1 for v in views if skill_family.get(v) == fam)})
    any_view = sum(1 for x in rows if x["views"])
    return {"verdict": "PASS" if any_view else "PARTIAL", "descriptive_only": True,
            "episodes_with_skill_list": sum(1 for x in rows if x["listed"]),
            "episodes_with_skill_view": any_view, "rows": rows,
            "note": "0 views => PARTIAL: activity streams would give the curator no signal (prompt design REQUIRES APPROVAL)"}


def eval_g6(timings: list, seed_runs: dict, *, timing_source: str) -> dict:
    """timings: [{"episode_id","wall_seconds","tokens":{...},"call_seconds":[...]}] measured; seed_runs: {task: [actions-run1, actions-run2]}"""
    walls = [t["wall_seconds"] for t in timings if isinstance(t.get("wall_seconds"), (int, float))]
    calls = [s for t in timings for s in t.get("call_seconds", []) if isinstance(s, (int, float))]
    toks = [t["tokens"]["prompt"] + t["tokens"]["completion"] for t in timings if t.get("tokens")]
    measured = len(walls) == len(timings) and len(timings) > 0
    agreement = {task: {"identical_action_sequences": len(runs) == 2 and runs[0] == runs[1],
                        "lengths": [len(x) for x in runs]} for task, runs in seed_runs.items()}
    return {"verdict": "PASS" if measured and seed_runs and all(len(v) == 2 for v in seed_runs.values()) else "FAIL",
            "timing_source": timing_source, "episodes_measured": len(walls),
            "episode_seconds": {"median": pctl(walls, 0.5), "p95": pctl(walls, 0.95), "max": max(walls) if walls else None,
                                "mean": round(statistics.mean(walls), 3) if walls else None},
            "model_call_seconds": {"median": pctl(calls, 0.5), "p95": pctl(calls, 0.95), "n": len(calls)},
            "tokens_per_episode": {"median": pctl(toks, 0.5), "max": max(toks) if toks else None},
            "seed_agreement": agreement,
            "note": "computed only from recorded wall-clock measurements; no runtime value is assumed"}


def eval_g7(obs: dict) -> dict:
    checks = {
        "killed_child_exited_with_kill_code": obs.get("kill_exit_code") == obs.get("expected_kill_code"),
        "no_result_record_after_kill": obs.get("result_after_kill") is False,
        "resume_plan_lists_episode_incomplete": obs.get("incomplete_after_kill") == [obs.get("episode_id")],
        "resume_completed_episode": obs.get("resume_exit_code") == 0 and obs.get("complete_after_resume") == [obs.get("episode_id")],
        "new_attempt_and_task_id": obs.get("attempts_after_resume") == 2 and len(set(obs.get("task_ids") or [])) == 2,
        "fresh_environment_episode_on_resume": obs.get("env_episode_dirs_after_resume", 0) == 2,
        "second_resume_does_not_duplicate": obs.get("rerun_exit_code") == 0 and obs.get("result_sha_stable") is True
        and obs.get("attempts_after_rerun") == 2,
        "killed_attempt_never_counted_as_success": obs.get("killed_attempt_result") is None,
    }
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks}


def eval_g8(pre: dict, post: dict, intrusion_hits: list, user_hermes_created: bool) -> dict:
    changed = {}
    for root in set(pre) | set(post):
        a, b = pre.get(root, {}), post.get(root, {})
        diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        if diff:
            changed[root] = diff[:50]
    checks = {"rq1_protected_paths_unchanged": not changed, "no_rq2_files_in_rq1_live_paths": not intrusion_hits,
              "no_user_hermes_home_created": not user_hermes_created}
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "changed": changed,
            "intrusions": intrusion_hits[:50]}
