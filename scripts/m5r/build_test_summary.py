"""Build results/m5r/m5r-test-summary.json from recorded M5R artifacts (nothing typed by hand).
Usage: python -E scripts/m5r/build_test_summary.py [--rebuild]"""
import json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
R = WS / "results" / "m5r"
OUT = R / "m5r-test-summary.json"
if OUT.exists() and "--rebuild" not in sys.argv:
    sys.exit(f"REFUSING: {OUT} exists")


def j(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


unit = {d: j(R / d / "summary.json") for d in ("unit-tests-1", "unit-tests-2")}
unit_checks = [json.loads(x) for x in (R / "unit-tests-2" / "checks.jsonl").read_text(encoding="utf-8").splitlines()]
mut = {d: (j(R / d / "mutation-check.json") if (R / d / "mutation-check.json").exists() else None)
       for d in ("mutation-check-1", "mutation-check-2", "mutation-check-3", "mutation-check-4")}
state = j(WS / "results/pilot/offline-validation-m5r-1/pilot-state.json")
g4 = j(WS / state["gates"]["G4"]["report"])
summary = {
    "schema": "rq2-m5r-test-summary-v1", "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "data_class": "engineering-offline-mock (laptop CPU; no model, no real ALFWorld, no GPU)",
    "package_identity_sha256": j(WS / "manifests/M5R_PILOT_PACKAGE.json")["identity_sha256"],
    "unit_tests": {"final": {"run": "unit-tests-2", **unit["unit-tests-2"]["unittest"],
                             "checks": {c["id"]: c["verdict"] for c in unit_checks}},
                   "superseded": {"run": "unit-tests-1", **unit["unit-tests-1"]["unittest"],
                                  "cause": "R13 test exercised a code path that cannot fail (test bug); corrected"}},
    "mutation_containment": {
        "final": {"run": "mutation-check-4", "verdict": mut["mutation-check-4"]["verdict"],
                  "checks": mut["mutation-check-4"]["checks"], "observed": mut["mutation-check-4"]["observed"]},
        "superseded_runs": {
            "mutation-check-1": "REFUSED at M1 with GuardNotActive: the guard plugin.yaml was unparsable (unquoted ': ') and "
                                "Hermes silently skipped the plugin; the session check refused before any model call. Fixed.",
            "mutation-check-2": "harness bug (duplicate keyword) after M1 passed; fixed",
            "mutation-check-3": (f"verdict {mut['mutation-check-3']['verdict']}: expected Hermes to fail open on a hook exception; "
                                 "observed it does NOT execute the call. Check corrected to the real safety property and M2b added")}},
    "runner_refusals": j(R / "runner-refusal-1" / "runner-refusal.json")["checks"],
    "tamper_between_gates": j(R / "tamper-between-gates.json")["checks"],
    "offline_gate_run": {"run_id": "offline-validation-m5r-1", "code_identity": state.get("code_identity_sha256"),
                         "verdicts": {g: v["verdict"] for g, v in state["gates"].items()},
                         "g4_checks": g4["checks"], "g4_blocked_mutation_attempts": g4["skill_mutation_attempts_blocked"],
                         "g4_termination_reasons": {k: v for k, v in g4["termination_reasons"].items() if v}},
    "m4b_parity_under_m5r": {k: v["equal"] for k, v in j(R / "parity-m4b" / "parity.json")["comparisons"].items()},
    "not_executable_offline": ["real Ollama /api/ps, sentinel and nvidia-smi values", "/proc process identity (Linux only)",
                               "real openai SDK client", "real ALFWorld adapter path"],
}
OUT.write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
print(json.dumps({"unit": summary["unit_tests"]["final"]["was_successful"],
                  "mutation": summary["mutation_containment"]["final"]["verdict"],
                  "refusals": all(summary["runner_refusals"].values()), "tamper": all(summary["tamper_between_gates"].values()),
                  "gates": summary["offline_gate_run"]["verdicts"], "parity": all(summary["m4b_parity_under_m5r"].values())},
                 indent=1))
