"""Build results/m5p/m5p-test-summary.json from the recorded M5P artifacts (no numbers typed by hand).
Also re-runs four cheap gate-runner refusals (they write nothing) so the blocking evidence is reproducible.
Usage: python -E scripts/m5p/build_test_summary.py"""
import json, os, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "results" / "m5p" / "m5p-test-summary.json"
if OUT.exists() and "--rebuild" not in sys.argv:
    sys.exit(f"REFUSING: {OUT} exists (pass --rebuild to regenerate by script)")
RG = WS / "scripts" / "pilot" / "run_gate.py"
CFG = WS / "scripts" / "pilot" / "configs" / "offline-validation.json"
NEG = WS / "scripts" / "pilot" / "configs" / "offline-validation-g0-fail.json"
LOW = {"creationflags": 0x40} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}


def j(rel):
    return json.loads((WS / rel).read_text(encoding="utf-8"))


def cli(cfg, gate):
    p = subprocess.run([sys.executable, "-E", str(RG), str(cfg), gate], capture_output=True, text=True, **LOW)
    return {"command": f"run_gate.py {cfg.name} {gate}", "exit_code": p.returncode, "stdout_head": p.stdout.strip()[:300]}


refusals = {"blocked_after_g0_fail": cli(NEG, "G1"), "no_gate_beyond_g8": cli(CFG, "G9"),
            "passed_gate_not_rerun": cli(CFG, "G0")}
status = subprocess.run([sys.executable, "-E", str(RG), str(CFG), "--status"], capture_output=True, text=True, **LOW)
st = json.loads(status.stdout)
refusals["status_after_g8"] = {"exit_code": status.returncode, "overall": st["overall"], "next_allowed": st["next_allowed"]}
run2 = j("results/pilot/offline-validation-2/pilot-state.json")
gates = {}
for g, rec in run2["gates"].items():
    rep = j(rec["report"])
    keep = {k: rep.get(k) for k in ("verdict", "checks", "probes_passed", "probes", "class_counts", "clean_episodes",
                                     "tool_calls", "termination_reasons", "task_success_recorded_not_a_criterion",
                                     "auxiliary_model_calls", "skill_manage_calls", "episodes_with_skill_view",
                                     "timing_source", "episode_seconds", "seed_agreement", "execution",
                                     "termination_reason", "action_count", "env_backend", "wall_seconds_measured")
            if rep.get(k) is not None}
    keep["network_attempts"] = len(rep.get("network_attempts", []))
    keep["report"], keep["report_sha256"] = rec["report"], rec["report_sha256"]
    gates[g] = keep
run1 = j("results/pilot/offline-validation-1/pilot-state.json")
neg = j("results/pilot/offline-validation-g0-fail-1/pilot-state.json")
negrep = j(neg["gates"]["G0"]["report"])
unit = {d: j(f"results/m5p/{d}/summary.json") for d in ("unit-tests-1", "unit-tests-2")}
parity = j("results/m5p/parity-m4b/parity.json")
probe = j("results/m5p/probe-http-path/probe.json")["cases"]
summary = {
    "schema": "rq2-m5p-test-summary-v1", "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "data_class": "engineering-offline-mock (laptop CPU; no model inference; no real ALFWorld; no scientific outcome)",
    "unit_tests": {d: {"unittest": s["unittest"], "check_verdicts": s["check_verdicts"],
                       "network_attempts": len(s["network_attempts"])} for d, s in unit.items()},
    "hermes_http_path_probe": {
        "ctx65536": {"init": probe["ctx65536"]["init"], "agent": probe["ctx65536"]["agent"],
                     "request_keys": sorted(probe["ctx65536"]["chat_completion_calls"][0]),
                     "network_attempts": len(probe["ctx65536"]["network_attempts_blocked"])},
        "ctx32768": {"init": probe["ctx32768"]["init"][:160]}},
    "offline_gate_run": {"run_id": "offline-validation-2", "overall": st["overall"], "gates": gates},
    "superseded_run": {"run_id": "offline-validation-1", "stopped_after": run1["stopped"],
                       "verdicts": {g: r["verdict"] for g, r in run1["gates"].items()},
                       "cause": "pilot driver omitted per-action observation text; G3 caught it; fixed; new run id"},
    "negative_path": {"run_id": "offline-validation-g0-fail-1", "g0_verdict": negrep["verdict"],
                      "config_errors": negrep["info"]["config_errors"], "stopped_after": neg["stopped"]},
    "refusals_rerun_now": refusals,
    "m4b_parity": {"verdict": parity["verdict"], "equal": {k: v["equal"] for k, v in parity["comparisons"].items()},
                   "network_attempts": len(parity["network_attempts"])},
}
ef_path = WS / "results" / "m5p" / "env-fault-check" / "env-fault.json"
if ef_path.exists():
    ef = json.loads(ef_path.read_text(encoding="utf-8"))
    summary["environment_fault_check"] = {"verdict": ef["verdict"], "checks": ef["checks"],
                                          "termination_reasons": {k: v["verified_outcome"]["termination_reason"]
                                                                  for k, v in ef["episodes"].items()},
                                          "labelled_files_scanned": ef["label_scan"]["files"],
                                          "network_attempts": len(ef["network_attempts"])}
OUT.write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
print(json.dumps({"overall": st["overall"], "gates": {g: v["verdict"] for g, v in gates.items()},
                  "refusals": {k: v.get("exit_code") for k, v in refusals.items()}, "parity": parity["verdict"],
                  "unit": {d: s["check_verdicts"] for d, s in unit.items()}}, indent=1))
