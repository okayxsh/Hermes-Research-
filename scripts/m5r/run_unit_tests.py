"""Run the M5R CPU-only adversarial unit tests (no Hermes, network blocked). One process; Idle priority, 2 CPUs.
Usage: python -E scripts/m5r/run_unit_tests.py <out-dir>"""
import hashlib, io, json, os, platform, socket, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1]).resolve()
out.relative_to(WS)
if out.exists():
    sys.exit(f"REFUSING: {out} exists")
out.mkdir(parents=True)
NET = []


def _blocked(self, a, *x, **k):
    NET.append(repr(a))
    raise OSError("blocked by the M5R unit-test runner")


socket.socket.connect = _blocked
os.environ["RQ2_WS"] = str(WS)
sys.dont_write_bytecode = True
sys.path[:0] = [str(WS / "src"), str(WS / "tests" / "m5r")]
t0 = time.time()
import test_m5r_units as T  # noqa: E402
stream = io.StringIO()
res = unittest.TextTestRunner(stream=stream, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(T))
(out / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")
with open(out / "checks.jsonl", "w", encoding="utf-8") as f:
    for r in T.RESULTS:
        f.write(json.dumps(r, sort_keys=True, default=str) + "\n")
verdicts = {}
for r in T.RESULTS:
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
summary = {"module": "test_m5r_units", "module_sha256": hashlib.sha256(Path(T.__file__).read_bytes()).hexdigest(),
           "python": sys.version.split()[0], "platform": platform.platform(),
           "unittest": {"run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
                        "skipped": len(res.skipped), "was_successful": res.wasSuccessful()},
           "check_verdicts": verdicts, "network_attempts_outside_tests": NET, "seconds": round(time.time() - t0, 2),
           "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
(out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("unittest", "check_verdicts", "seconds")}))
for kind, items in (("FAIL", res.failures), ("ERROR", res.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n" + "\n".join(tb.strip().splitlines()[-8:])[:1800])
