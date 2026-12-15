"""M5P parity check: the pilot driver (src/pilot/driver.py, HTTP provider path + recording adapter) reproduces the M4B
reference episode E1-success (results/m4b/suite-forward-2/E1-success.result.json, M4B driver, acp:// fake-model path)
on the same fixture: same scripted model turns, same task/seed/budget/virtual time, same frozen FULL condition.
Offline only (mock endpoint, FakeALFWorldAdapter, network blocked). Usage: python -E scripts/m5p/parity_m4b.py <out-dir>"""
import importlib.util, json, sys
from datetime import timedelta
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1]).resolve()
out.relative_to(WS)
if out.exists():
    sys.exit(f"REFUSING: {out} exists")
out.mkdir(parents=True)
sys.dont_write_bytecode = True
spec_ = importlib.util.spec_from_file_location("run_gate", WS / "scripts" / "pilot" / "run_gate.py")
RG = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(RG)                                  # defines helpers only (main() is guarded)
policy_net = RG.NetworkPolicy([]).install()
cfg = {"hermes_zip": ".cache/hermes-bf0203a7.zip", "deps_path": ".deps/py314-h0225"}
ep = RG.EndpointConfig(base_url=RG.MOCK_BASE, model="rq2-scripted-fake", kind="mock", api_max_retries=1)
RG.setup_runtime(cfg, ep)
st = RG.hermes_stack()
TARGET = st.slugs[0]
MK = st.MK


def step(cid, action):
    return lambda kw: MK.reply(kw, calls=[(cid, "alfworld_step", {"episode_id": MK.episode_id(kw), "action": action})])


script = MK.Scripted([lambda kw: MK.reply(kw, calls=[("c1", "skills_list", {})]),
                      lambda kw: MK.reply(kw, calls=[("c2", "skill_view", {"name": TARGET})]),
                      step("c3", "go to countertop 1"), step("c4", "take target"), step("c5", "complete task"),
                      lambda kw: MK.reply(kw, "I completed the task.")])
bridge = st.EBK.fake_bridge(out / "env-logs")
spec = st.DR.PilotEpisodeSpec(episode_id="E1-success-parity", condition="full", env_task_id=RG.FIXTURE_TASK,
                              split="fixture", seed=11, action_limit=10, virtual_time=st.EPOCH + timedelta(days=1),
                              max_iterations=12, run_id="m5p-parity", phase="PARITY")
r = st.DR.run_pilot_episode(spec, bridge=bridge, conditions=st.cond, skill_usage=st.su, clock_cls=st.VirtualClock,
                            out_dir=out / "episodes", ckpt=st.DR.PilotCheckpoint(out / "checkpoint.json"), cwd=str(RG.CWD),
                            endpoint=ep, recorder=RG.CallRecorder(), model_label=MK.LABEL,
                            data_class="engineering-offline-mock (parity check)", main_factory=MK.factory(script),
                            skills_root=RG.HOME / "skills")
ref = json.loads((WS / "results" / "m4b" / "suite-forward-2" / "E1-success.result.json").read_text(encoding="utf-8"))
calls = [json.loads(x) for x in (out / "episodes" / "E1-success-parity.model-calls.jsonl").read_text(encoding="utf-8").splitlines()]
vo = r["verified_outcome"]
cmp = {
    "verified_outcome": ({k: vo[k] for k in ("done", "success", "aborted", "action_count", "termination_reason")},
                         {k: ref["verified_outcome"][k] for k in ("done", "success", "aborted", "action_count", "termination_reason")}),
    "env_actions": ([[a["action"], a["action_valid"], a["success"], a["observation"]] for a in r["env_actions"]],
                    [[a["action"], a["action_valid"], a["success"], a["observation"]] for a in ref["env_actions"]]),
    "skills_viewed": (r["skills_viewed"], ref["skills_viewed"]),
    "skills_listed": (r["skills_listed"], ref["skills_listed"]),
    "skill_activity_changes": (r["skill_activity_changes"], ref["skill_activity_changes"]),
    "tools_offered_first_request": (calls[0]["request"]["tools_offered"], ref["tools_offered_first_request"]),
    "condition_fingerprint": (r["condition_fingerprint"], ref["condition_fingerprint"]),
    "usage_before_sha256": (r["usage_before_sha256"], ref["usage_before_sha256"]),
    "usage_after_sha256": (r["usage_after_sha256"], ref["usage_after_sha256"]),
    "virtual_time": (r["virtual_time"], ref["virtual_time"]),
}
rows = {k: {"equal": a == b, "pilot": a if a != b else "(equal)", "m4b": b if a != b else "(equal)"} for k, (a, b) in cmp.items()}
report = {"schema": "rq2-m5p-parity-v1", "data_class": "engineering-offline-mock (no evidential value about any model)",
          "reference": "results/m4b/suite-forward-2/E1-success.result.json",
          "difference_by_design": "transport: M4B acp:// ScriptedClient vs pilot http:// provider path + recording adapter",
          "verdict": "PASS" if all(v["equal"] for v in rows.values()) else "FAIL", "comparisons": rows,
          "pilot_request_contract": r["request_contract"], "network_attempts": policy_net.attempts}
(out / "parity.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
print(json.dumps({"verdict": report["verdict"], "equal": {k: v["equal"] for k, v in rows.items()},
                  "network_attempts": len(policy_net.attempts)}, indent=1))
