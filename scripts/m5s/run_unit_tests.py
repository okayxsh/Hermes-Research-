"""Run M5S CPU-only test modules (no Hermes, no model; outbound network blocked and recorded). One process.
Launch at Idle priority on 2 CPUs (see docs/RQ2_M6_SAFE_EXECUTION.md §0 for the laptop launcher).
Usage: python -E scripts/m5s/run_unit_tests.py <out-dir> <test_module> [<test_module> ...]"""
import hashlib, io, json, os, platform, socket, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1]).resolve()
out.relative_to(WS)
mods = sys.argv[2:]
if not mods:
    sys.exit("usage: run_unit_tests.py <out-dir> <module> [...]")
if out.exists():
    sys.exit(f"REFUSING: {out} exists")
out.mkdir(parents=True)
NET = []


def _blocked(self, a, *x, **k):
    NET.append(repr(a))
    raise OSError("blocked by the M5S unit-test runner")


socket.socket.connect = _blocked
socket.create_connection = lambda a, *x, **k: _blocked(None, a)
os.environ["RQ2_WS"] = str(WS)
sys.dont_write_bytecode = True
sys.path[:0] = [str(WS / "src"), str(WS / "tests" / "m5s"), str(WS / "scripts" / "m5s")]
t0 = time.time()
suite, loaded, results = unittest.TestSuite(), [], []
for name in mods:
    m = __import__(name)
    loaded.append(m)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(m))
stream = io.StringIO()
res = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
(out / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")
for m in loaded:
    results += getattr(m, "RESULTS", [])
with open(out / "checks.jsonl", "w", encoding="utf-8") as f:
    for r in results:
        f.write(json.dumps(r, sort_keys=True, default=str) + "\n")
verdicts = {}
for r in results:
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
summary = {"modules": {m.__name__: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest() for m in loaded},
           "python": sys.version.split()[0], "platform": platform.platform(),
           "unittest": {"run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
                        "skipped": len(res.skipped), "was_successful": res.wasSuccessful()},
           "check_verdicts": verdicts, "checks": {r["id"]: r["verdict"] for r in results},
           "network_attempts": NET, "seconds": round(time.time() - t0, 2),
           "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
(out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("unittest", "check_verdicts", "seconds")} | {"network_attempts": len(NET)}))
for kind, items in (("FAIL", res.failures), ("ERROR", res.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n" + "\n".join(tb.strip().splitlines()[-10:])[:2500])
