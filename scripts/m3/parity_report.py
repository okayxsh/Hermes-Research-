"""Summarise M3 parity coverage from batch traces (read-only) -> results/m3/parity/parity-coverage.json."""
import ast, hashlib, json, sys
from collections import Counter
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
P = WS / "results" / "m3" / "parity"
sys.path.insert(0, str(WS / "src"))
from workload.schedules import make_schedule  # noqa: E402

cov = Counter()
kinds = Counter()
batches = []
for b in sorted(P.glob("batch-*")):
    ck = json.loads((b / "checkpoint.json").read_text())
    batches.append({"batch": b.name, **ck})
    mm = (b / "mismatches.jsonl")
    cov["mismatch_lines"] += len(mm.read_text().splitlines()) if mm.exists() else 0
    prev = {}
    for line in (b / "traces.jsonl").read_text().splitlines():
        t = json.loads(line)
        seed = t["seed"]
        kinds[t["kind"]] += 1
        sch = make_schedule(seed)
        roles = {s["name"]: s["role"] for s in sch["skills"]}
        cov["passes"] += 1
        live_managed = [n for n, r in roles.items() if r == "managed"]
        arch_now = [n for n in live_managed if t["native"][n]["state"] == "archived"]
        cov["passes_with_all_managed_archived"] += len(arch_now) == len(live_managed) and len(live_managed) > 0
        cov["passes_with_none_archived"] += t["native_counts"]["archived"] == 0 and not arch_now
        cov["archive_transitions"] += t["native_counts"]["archived"]
        cov["stale_transitions"] += t["native_counts"]["marked_stale"]
        cov["reactivations"] += t["native_counts"]["reactivated"]
        for n, s in t["native"].items():
            cov[f"cases_role_{roles[n]}"] += 1
            cov[f"cases_state_{s['state']}"] += 1
            key = (seed, n)
            if key in prev and prev[key]["state"] == "archived" and s["state"] != "archived":
                cov["restored_then_evaluated_cases"] += 1
            if s["view_count"] >= 5:
                cov["cases_high_view_count"] += 1
            if s["patch_count"] > 0 and s["use_count"] == 0:
                cov["cases_patched_never_used"] += 1
            prev[key] = s
seeds_with_restore = [s for s in range(25) if any(e[1] == "restore_archived" for e in make_schedule(s)["timeline"])]
boundary_passes = sum(1 for s in range(25) if make_schedule(s)["kind"] == "boundary"
                      for e in make_schedule(s)["timeline"] if e[1] == "pass")

ref = WS / "src" / "policies" / "native_reference.py"
imports = sorted({(n.module if isinstance(n, ast.ImportFrom) else a.name).split(".")[0]
                  for n in ast.walk(ast.parse(ref.read_text(encoding="utf-8")))
                  if isinstance(n, (ast.Import, ast.ImportFrom))
                  for a in (n.names if isinstance(n, ast.Import) else [n])})
out = {"total_cases": sum(b["cases"] for b in batches), "total_fails": sum(b["fails"] for b in batches),
       "total_realclock_leaks": sum(b["leaks"] for b in batches), "schedules": sum(len(b["completed"]) for b in batches),
       "batches": batches, "pass_kinds": dict(kinds), "coverage": dict(cov),
       "seeds_with_restore_event": seeds_with_restore, "boundary_schedule_passes": boundary_passes,
       "reference_simulator": {"path": "src/policies/native_reference.py", "sha256": hashlib.sha256(ref.read_bytes()).hexdigest(),
                               "top_level_imports": imports,
                               "imports_hermes": any(m in imports for m in ("tools", "agent", "hermes_cli", "cron", "hermes_constants"))}}
(P / "parity-coverage.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(json.dumps({k: out[k] for k in ("total_cases", "total_fails", "total_realclock_leaks", "schedules", "pass_kinds")}))
print(json.dumps(out["coverage"]))
print("restore seeds:", seeds_with_restore, "boundary passes:", boundary_passes, "reference imports:", imports)
