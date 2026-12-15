"""M5P offline check: ENVIRONMENT errors are classified as infrastructure failures (never task failures, never success),
end to end through the pilot driver and genuine Hermes (mock endpoint, network blocked). Two injected adapter faults
(subclasses of RQ1's FakeALFWorldAdapter, defined here; RQ1 files untouched):
  EF-start  adapter.start raises        -> EpisodeManager BridgeError 500 -> environment_start_error (no model call)
  EF-step   adapter.step raises from the 2nd action -> tool results carry bridge_error 500 -> environment_error
Also scans every gate report and episode result of offline run 2 for the no-scientific-use labels.
Usage: python -E scripts/m5p/env_fault_check.py <out-dir>"""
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
s_ = importlib.util.spec_from_file_location("run_gate", WS / "scripts" / "pilot" / "run_gate.py")
RG = importlib.util.module_from_spec(s_)
s_.loader.exec_module(RG)
net = RG.NetworkPolicy([]).install()
ep = RG.EndpointConfig(base_url=RG.MOCK_BASE, model="rq2-scripted-fake", kind="mock", api_max_retries=1)
RG.setup_runtime({"hermes_zip": ".cache/hermes-bf0203a7.zip", "deps_path": ".deps/py314-h0225"}, ep)
st = RG.hermes_stack()
from rq1.bridge.environment import FakeALFWorldAdapter  # noqa: E402  (importable after hermes_stack)


class StartFails(FakeALFWorldAdapter):
    def start(self, request):
        raise RuntimeError("simulated adapter start failure (offline fault injection)")


class StepCrashes(FakeALFWorldAdapter):
    def __init__(self):
        super().__init__()
        self._n = 0

    def step(self, action):
        self._n += 1
        if self._n >= 2:
            raise RuntimeError("simulated adapter crash during step (offline fault injection)")
        return super().step(action)


rows = {}
for eid, adapter in (("EF-start", StartFails), ("EF-step", StepCrashes)):
    bridge = st.EBK.PilotBridge(out / f"env-logs-{eid}", adapter, f"fault-injection:{adapter.__name__}", {"fixture"})
    spec = st.DR.PilotEpisodeSpec(episode_id=eid, condition="full", env_task_id=RG.FIXTURE_TASK, split="fixture", seed=11,
                                  action_limit=10, virtual_time=st.EPOCH + timedelta(days=3), max_iterations=6,
                                  run_id="m5p-env-fault", phase="EF")
    r = st.DR.run_pilot_episode(spec, bridge=bridge, conditions=st.cond, skill_usage=st.su, clock_cls=st.VirtualClock,
                                out_dir=out / "episodes", ckpt=st.DR.PilotCheckpoint(out / "checkpoint.json"),
                                cwd=str(RG.CWD), endpoint=ep, recorder=RG.CallRecorder(), model_label=st.MK.LABEL,
                                data_class="engineering-offline-mock (fault injection)",
                                main_factory=st.MK.factory(st.MK.ReactiveALFWorld(prefer=RG.FIXTURE_PREFER)),
                                skills_root=RG.HOME / "skills")
    vo = r["verified_outcome"]
    rows[eid] = {"verified_outcome": vo, "main_model_calls": r["model_call_stats"]["main_calls"],
                 "env_tool_errors": [a for a in r["env_actions"] if a.get("error_type")][:3]}
checks = {
    "start_failure_is_environment_start_error": rows["EF-start"]["verified_outcome"]["termination_reason"] == "environment_start_error",
    "start_failure_made_no_model_call": rows["EF-start"]["main_model_calls"] == 0,
    "step_crash_is_environment_error": rows["EF-step"]["verified_outcome"]["termination_reason"] == "environment_error",
    "step_crash_surfaced_as_bridge_error_500": any(a.get("error_type") == "bridge_error" and a.get("status_code") == 500
                                                   for a in rows["EF-step"]["env_tool_errors"]),
    "both_marked_infrastructure_not_task_outcome": all(v["verified_outcome"]["infrastructure_failure"] is True
                                                       and v["verified_outcome"]["outcome_valid"] is False for v in rows.values()),
    "neither_counted_as_success": all(v["verified_outcome"]["success"] is False for v in rows.values()),
}
labels = {"files": 0, "bad": []}
for p in sorted((WS / "results" / "pilot" / "offline-validation-2").rglob("*.json")):
    if p.name == "gate-report.json" or p.name.endswith(".result.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        labels["files"] += 1
        if d.get("scientific_use") != "prohibited" or "offline-mock" not in str(d.get("data_class")):
            labels["bad"].append(str(p.relative_to(WS)))
checks["every_offline_report_and_result_labelled_no_scientific_use"] = labels["files"] > 0 and not labels["bad"]
rep = {"schema": "rq2-m5p-env-fault-check-v1", "data_class": "engineering-offline-mock (fault injection)",
       "verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "episodes": rows,
       "label_scan": labels, "network_attempts": net.attempts}
(out / "env-fault.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
print(json.dumps({"verdict": rep["verdict"], "checks": checks, "labelled_files": labels["files"],
                  "network_attempts": len(net.attempts)}, indent=1))
