"""Run M2 tests in ONE fresh isolated Hermes home (Hermes 0.22.5 imported from the commit zip).

Usage (launch at Idle priority, affinity 0x3, one process at a time):
  python -E run_m2_tests.py A <run-dir>
  python -E run_m2_tests.py B <run-dir> <mode-A-run-dir>
"""
import hashlib, io, json, os, platform, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
SRC = str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}")
DEPS = str(WS / ".deps" / "py314-h0225")
LIBRARY_DIGEST = "ee2f24b1594c8b36bff5be42778f21e48fed7fca2663d67c019cbed261aa3cf5"

mode, run_dir = sys.argv[1], Path(sys.argv[2]).resolve()
ref = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else None
run_dir.relative_to(WS)
if run_dir.exists():
    sys.exit(f"REFUSING: {run_dir} exists")
home, user = run_dir / "home", run_dir / "user"
home.mkdir(parents=True)
user.mkdir()
os.environ.update({"HERMES_HOME": str(home), "HOME": str(user), "USERPROFILE": str(user), "RQ2_M2_MODE": mode,
                   "RQ2_M2_OUT": str(run_dir), "RQ2_WS": str(WS), "RQ2_M2_LIBRARY_DIGEST": LIBRARY_DIGEST})
if ref:
    os.environ["RQ2_M2_REF"] = str(ref)
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN"):
        del os.environ[k]
sys.dont_write_bytecode = True
sys.path[:0] = [SRC, DEPS, str(WS / "src"), str(WS / "tests" / "m2")]

t0 = time.time()
import test_import as T   # noqa: E402
stream = io.StringIO()
result = unittest.TextTestRunner(stream=stream, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(T))
(run_dir / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")
with open(run_dir / "results.jsonl", "w", encoding="utf-8") as f:
    for r in T.RESULTS:
        f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
verdicts = {}
for r in T.RESULTS:
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
summary = {"mode": mode, "hermes_commit": COMMIT, "hermes_src": SRC,
           "loaded_skill_usage_from": sys.modules["tools.skill_usage"].__file__,
           "python": sys.version.split()[0], "platform": platform.platform(),
           "test_file_sha256": hashlib.sha256((WS / "tests" / "m2" / "test_import.py").read_bytes()).hexdigest(),
           "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "importer_sha256": hashlib.sha256((WS / "src" / "corpus" / "importer.py").read_bytes()).hexdigest(),
           "unittest": {"run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
                        "skipped": len(result.skipped), "was_successful": result.wasSuccessful()},
           "check_verdicts": verdicts, "seconds": round(time.time() - t0, 2),
           "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
(run_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("mode", "unittest", "check_verdicts", "seconds")}))
for kind, items in (("FAIL", result.failures), ("ERROR", result.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n{tb.strip().splitlines()[-1][:300]}")
