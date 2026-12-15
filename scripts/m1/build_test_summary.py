"""Combine the final M1 runs into results/m1/test-summary.json (read-only on run dirs)."""
import json, sys
from pathlib import Path

ws = Path(__file__).resolve().parents[2]
m1 = ws / "results" / "m1"
FINAL = {"0.21.2": "run-0.21.2-c", "0.22.5": "run-0.22.5-b"}
SUPERSEDED = {
    "run-0.21.2-a": "T45 stand-in agent lacked run_budget_seconds (harness gap; 34 PASS, 1 UNVERIFIED)",
    "run-0.21.2-b": "all PASS, but test file later revised for 0.22.5 API differences (T11/T20)",
    "run-0.22.5-a": "T11 asserted the 0.21.2 created_by label; T20 called a function removed in 0.22.5 (harness issues, not Hermes failures)",
}
out = {"schema": "rq2-m1-test-summary-v1", "final_runs": {}, "superseded_runs": SUPERSEDED, "checks": {}}
for ver, run in FINAL.items():
    s = json.loads((m1 / run / "summary.json").read_text(encoding="utf-8"))
    out["final_runs"][ver] = {k: s[k] for k in ("commit", "hermes_src", "extra_path", "loaded_skill_usage_from", "python",
                                                 "platform", "deps", "test_file_sha256", "runner_sha256", "unittest",
                                                 "check_verdicts", "seconds", "finished_utc", "real_user_hermes_dir_exists")}
    out["final_runs"][ver]["run_dir"] = f"results/m1/{run}"
    for line in (m1 / run / "results.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out["checks"].setdefault(r["id"], {"title": r["title"]})[ver] = {"verdict": r["verdict"], "observed": r["observed"]}
hashes = {v["test_file_sha256"] for v in out["final_runs"].values()}
out["same_test_file_for_both_versions"] = len(hashes) == 1
for cid, c in out["checks"].items():
    a, b = c.get("0.21.2", {}).get("observed"), c.get("0.22.5", {}).get("observed")
    c["differs_between_versions"] = a != b
(m1 / "test-summary.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
print(json.dumps({"versions": {v: r["check_verdicts"] for v, r in out["final_runs"].items()},
                  "same_test_file": out["same_test_file_for_both_versions"],
                  "checks_differing": sorted(k for k, c in out["checks"].items() if c["differs_between_versions"])}))
