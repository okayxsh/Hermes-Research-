"""M4B engineering suite: genuine Hermes agent + RQ1 ALFWorld fixture tools + episode driver (scripted fake model).

All episodes run once, sequentially, in setUpModule (condition probes in RQ2_M4B_ORDER); tests then check the
recorded, verified artifacts. Simulated-environment validation only (FakeALFWorldAdapter); NOT real ALFWorld.
"""
import json, os, unittest
from pathlib import Path

import m4b_setup as S

RESULTS = []
NET_ATTEMPTS = []
ORDER = os.environ.get("RQ2_M4B_ORDER", "full,masked,archived").split(",")
R = {}            # episode_id -> result dict
TR = {}           # episode_id -> transcript dict
CRASH = {}


def setUpModule():
    bridge, cond, frozen, ckpt = S.make_env()
    R["_frozen"] = frozen
    plan = [("E1-success", "full", "script_success", S.script_success, 1, 10),
            ("E2-invalid-then-success", "full", "script_invalid_then_success", S.script_invalid_then_success, 2, 10),
            ("E3-action-limit", "full", "script_action_limit_failure", S.script_action_limit_failure, 3, 3),
            ("E4-incomplete", "full", "script_incomplete", S.script_incomplete, 4, 10),
            ("E5-wrong-episode", "full", "script_wrong_episode", S.script_wrong_episode, 5, 10)]
    plan += [(f"C-{c}", c, "script_condition_probe", S.script_condition_probe, 10, 10) for c in ORDER]
    for eid, c, sn, fn, day, lim in plan:
        R[eid] = S.run(S.spec(eid, c, sn, fn, day=day, action_limit=lim), bridge, cond, ckpt)
        TR[eid] = json.loads((S.OUT / f"{eid}.transcript.json").read_text(encoding="utf-8"))
    # ---- interruption + resume (checkpoint convention) ----
    sp = S.spec("R1-crash-resume", "full", "script_success", S.script_success, day=20)
    try:
        S.run(sp, bridge, cond, ckpt, inject_crash_before_result=True)
        CRASH["raised"] = False
    except RuntimeError as e:
        CRASH["raised"] = "INJECTED CRASH" in str(e)
    CRASH["result_file_after_crash"] = (S.OUT / "R1-crash-resume.result.json").exists()
    reloaded = S.Checkpoint(S.OUT / "checkpoint.json")                  # what a restarted process would read
    CRASH["status_after_crash"] = reloaded.data["episodes"]["R1-crash-resume"]["status"]
    CRASH["plan_after_crash"] = reloaded.resume_plan(S.OUT)
    R["R1-crash-resume"] = S.run(sp, S.InProcessBridge(S.OUT / "env-logs-resumed"), cond, reloaded)
    CRASH["plan_after_resume"] = S.Checkpoint(S.OUT / "checkpoint.json").resume_plan(S.OUT)


class M4B(unittest.TestCase):
    maxDiff = None

    def chk(self, tid, title, inp, expected, observed, note=""):
        RESULTS.append({"id": tid, "title": title, "input": inp, "expected": expected, "observed": observed,
                        "verdict": "PASS" if expected == observed else "FAIL", "note": note})
        self.assertEqual(expected, observed, f"{tid} {title}")

    def test_T01_registration(self):
        from m4b import alfworld_plugin as AP
        self.chk("T01", "Hermes's own plugin manager loaded the RQ2 plugin; the model is offered RQ1's ALFWorld tools "
                 "alongside the native skill tools", "first request of E1",
                 {"registered_by_hermes": ["alfworld_status", "alfworld_step"], "hooks": ["pre_tool_call", "post_tool_call", "on_skill_lifecycle"],
                  "tools_offered": ["alfworld_status", "alfworld_step", "skill_manage", "skill_view", "skills_list"]},
                 {"registered_by_hermes": sorted(set(AP.STATE["registered"])), "hooks": list(dict.fromkeys(AP.STATE["hooks"])),
                  "tools_offered": R["E1-success"]["tools_offered_first_request"]})

    def test_T02_dispatch_and_observations(self):
        r = R["E1-success"]
        tool_msgs = [m.get("content") or "" for m in TR["E1-success"]["messages"] if m.get("role") == "tool"]
        self.chk("T02", "model-issued alfworld_step calls reach the RQ1 EpisodeManager and the observations come back "
                 "inside the Hermes conversation", "E1",
                 {"actions": ["go to countertop 1", "take target", "complete task"],
                  "observations_in_conversation": True},
                 {"actions": [a["action"] for a in r["env_actions"]],
                  "observations_in_conversation": all(any(a["observation"] in t for t in tool_msgs) for a in r["env_actions"])})

    def test_T03_success_termination(self):
        self.chk("T03", "scripted successful episode terminates with a VERIFIED environment success", "E1",
                 {"done": True, "success": True, "aborted": False, "termination_reason": "env_success", "action_count": 3},
                 {k: R["E1-success"]["verified_outcome"][k] for k in ("done", "success", "aborted", "termination_reason", "action_count")})

    def test_T04_invalid_action(self):
        r = R["E2-invalid-then-success"]
        self.chk("T04", "an invalid action is reported to the model as action_valid=false and the episode continues",
                 "E2", {"first_action_valid": False, "termination_reason": "env_success", "success": True},
                 {"first_action_valid": r["env_actions"][0]["action_valid"], "termination_reason": r["verified_outcome"]["termination_reason"],
                  "success": r["verified_outcome"]["success"]})

    def test_T05_failure_termination(self):
        o = R["E3-action-limit"]["verified_outcome"]
        self.chk("T05", "scripted failure: the action budget ends the episode as an explicit FAILURE (model text ignored)",
                 "E3 (limit 3)", {"done": True, "success": False, "termination_reason": "action_limit", "action_count": 3},
                 {k: o[k] for k in ("done", "success", "termination_reason", "action_count")},
                 note=f"model said: {TR['E3-action-limit']['final_response']!r}")

    def test_T06_incomplete_termination(self):
        o = R["E4-incomplete"]["verified_outcome"]
        self.chk("T06", "if the agent stops before a terminal state, the driver aborts and records agent_ended_incomplete",
                 "E4", {"success": False, "aborted": True, "termination_reason": "agent_ended_incomplete"},
                 {k: o[k] for k in ("success", "aborted", "termination_reason")})

    def test_T07_episode_binding(self):
        r = R["E5-wrong-episode"]
        content = [m.get("content") for m in TR["E5-wrong-episode"]["messages"] if m.get("role") == "tool"][0]
        self.chk("T07", "a tool call addressing a different episode is refused (episode_binding) and never reaches the "
                 "environment", "E5", {"error_type": "episode_binding", "env_action_count": 0, "termination_reason": "agent_ended_incomplete"},
                 {"error_type": json.loads(content).get("error_type"), "env_action_count": r["verified_outcome"]["action_count"],
                  "termination_reason": r["verified_outcome"]["termination_reason"]})

    def test_T08_unique_task_ids(self):
        ids = [r["task_id"] for k, r in R.items() if not k.startswith("_")]
        envs = [r["env_episode_id"] for k, r in R.items() if not k.startswith("_")]
        self.chk("T08", "every episode has a globally unique Hermes task id and env episode id", f"{len(ids)} episodes",
                 {"unique_task_ids": True, "unique_env_ids": True, "all_contain_episode_id": True},
                 {"unique_task_ids": len(set(ids)) == len(ids), "unique_env_ids": len(set(envs)) == len(envs),
                  "all_contain_episode_id": all(k in R[k]["task_id"] for k in R if not k.startswith("_"))})

    def test_T09_fresh_session_isolation(self):
        envs = {k: R[k]["env_episode_id"] for k in TR}
        leaks = {k: [o for o in envs if o != k and envs[o] in json.dumps(TR[k]["model_requests"])] for k in TR}
        roles = {k: [m.get("role") for m in TR[k]["model_requests"][0]["messages"]] for k in TR}
        self.chk("T09", "every episode starts a fresh conversation (system+user) and never sees another episode's ids",
                 "all transcripts", {"first_roles": {k: ["system", "user"] for k in TR}, "foreign_ids": {k: [] for k in TR}},
                 {"first_roles": roles, "foreign_ids": leaks})

    def test_T10_conditions_visibility(self):
        out = {}
        for c in ("full", "masked", "archived"):
            r, sp = R[f"C-{c}"], TR[f"C-{c}"]["model_requests"][0]["messages"][0]["content"]
            v = {x["name"]: x["success"] for x in r["skills_viewed"]}
            out[c] = {"target_listed": S.TARGET in (r["skills_listed"] or []), "target_viewable": v.get(S.TARGET),
                      "target_in_index": S.TARGET in sp, "retained_viewable": v.get(S.RETAINED), "listed": len(r["skills_listed"] or [])}
        self.chk("T10", "full: selected skill listed/indexed/viewable; masked and archived: neither listed, indexed nor "
                 "viewable; the retained skill is viewable in every condition", "condition probes",
                 {"full": {"target_listed": True, "target_viewable": True, "target_in_index": True, "retained_viewable": True, "listed": 50},
                  "masked": {"target_listed": False, "target_viewable": False, "target_in_index": False, "retained_viewable": True, "listed": 49},
                  "archived": {"target_listed": False, "target_viewable": False, "target_in_index": False, "retained_viewable": True, "listed": 49}},
                 out)

    def test_T11_counters_do_not_leak(self):
        import hashlib
        fr = R["_frozen"]
        out = {c: {"start_usage_is_frozen": R[f"C-{c}"]["usage_before_sha256"] == fr[c]["usage_sha256"],
                   "changed_skills": sorted(R[f"C-{c}"]["skill_activity_changes"])} for c in ("full", "masked", "archived")}
        self.chk("T11", "each condition starts from its frozen usage bytes (no counters carried over) and only the skills it "
                 "actually viewed change", "condition probes",
                 {"full": {"start_usage_is_frozen": True, "changed_skills": sorted([S.TARGET, S.RETAINED])},
                  "masked": {"start_usage_is_frozen": True, "changed_skills": [S.RETAINED]},
                  "archived": {"start_usage_is_frozen": True, "changed_skills": [S.RETAINED]}}, out)

    def test_T12_path_formatting_controlled(self):
        def retained_dir(c):
            for m in TR[f"C-{c}"]["messages"]:
                if m.get("role") == "tool" and S.RETAINED in (m.get("content") or "") and '"skill_dir"' in (m.get("content") or ""):
                    return json.loads(m["content"]).get("skill_dir")
        dirs = {c: retained_dir(c) for c in ("full", "masked", "archived")}
        self.chk("T12", "the model-visible skill path is identical across conditions (fixed home path)", "retained skill_view",
                 {"identical": True, "under_fixed_home": True},
                 {"identical": len(set(dirs.values())) == 1, "under_fixed_home": all("runtime" in (d or "") and "m4b" in (d or "") for d in dirs.values())},
                 note=str(dirs.get("full")))

    def test_T13_virtual_time(self):
        bad = {}
        for k in TR:
            vt = R[k]["virtual_time"]
            ev = [json.loads(l) for l in (S.OUT / f"{k}.events.jsonl").read_text(encoding="utf-8").splitlines()]
            stamps = [s for ch in R[k]["skill_activity_changes"].values() for f, (a, b) in ch.items() if f.startswith("last_") for s in [b]]
            wrong = [e["seq"] for e in ev if e["virtual_time"] != vt] + [s for s in stamps if s != vt]
            if wrong:
                bad[k] = wrong
        self.chk("T13", "every event and every skill-telemetry stamp carries the episode's virtual time", "all episodes",
                 {"mismatches": {}}, {"mismatches": bad})

    def test_T14_background_disabled(self):
        self.chk("T14", "background review never spawned, nudge interval 0, curator never ran, no new skills", "all episodes",
                 {"nudge": [0] * len(TR), "spawns": 0, "curator_state": False, "non_rq1_records": []},
                 {"nudge": [TR[k]["skill_nudge_interval"] for k in TR], "spawns": sum(len(TR[k]["background_review_spawn_calls"]) for k in TR),
                  "curator_state": (S.HOME / "skills" / ".curator_state").exists(),
                  "non_rq1_records": sorted(n for n in S.su.load_usage() if not n.startswith("rq1-"))})

    def test_T15_checkpoint_recovery(self):
        self.chk("T15", "an interrupted episode leaves NO result record, stays 'started' and is reported INCOMPLETE; a "
                 "resumed run completes it with a verified result", "injected crash before the result write, then resume",
                 {"raised": True, "result_file_after_crash": False, "status_after_crash": "started",
                  "incomplete_after_crash": ["R1-crash-resume"], "incomplete_after_resume": [],
                  "resumed_success": True},
                 {"raised": CRASH["raised"], "result_file_after_crash": CRASH["result_file_after_crash"],
                  "status_after_crash": CRASH["status_after_crash"], "incomplete_after_crash": CRASH["plan_after_crash"]["incomplete"],
                  "incomplete_after_resume": CRASH["plan_after_resume"]["incomplete"],
                  "resumed_success": R["R1-crash-resume"]["verified_outcome"]["success"]})

    def test_T16_network(self):
        self.chk("T16", "no outbound network attempt", "runner guard", {"attempts": 0}, {"attempts": len(globals().get("NET_ATTEMPTS", []))})
