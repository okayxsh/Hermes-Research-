"""Run M7D test modules (one process; outbound network blocked and recorded). Launch at Idle priority on 2 CPUs.
Usage: python -E -B scripts/m7d/run_tests.py <results-out-dir> [--hermes] <test_module> [...]
--hermes : put the verified Hermes 0.22.5 commit zip and the private deps on sys.path and give the process an isolated
           default HERMES_HOME/HOME under runtime/m7d/<run-name>/ (the real ~/.hermes is never used).
Disposable state goes to runtime/m7d/<run-name>/ (git-ignored); the results dir receives logs, checks and summaries
(written with LF line endings so recorded hashes survive any checkout)."""
import hashlib, io, json, os, platform, socket, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
args = sys.argv[1:]
out = Path(args.pop(0)).resolve()
out.relative_to(WS / "results" / "m7d")
hermes = "--hermes" in args
mods = [a for a in args if a != "--hermes"]
if not mods:
    sys.exit("usage: run_tests.py <out-dir> [--hermes] <module> [...]")
runtime = WS / "runtime" / "m7d" / out.name
if out.exists() or runtime.exists():
    sys.exit(f"REFUSING: {out} or {runtime} exists")
out.mkdir(parents=True)
(runtime / "default-home").mkdir(parents=True)
(runtime / "user").mkdir()
NET = []


def _blocked(*a, **k):
    NET.append(repr(a[1:2])[:100])
    raise OSError("blocked by the M7D test runner")


socket.socket.connect = _blocked
socket.create_connection = _blocked
os.environ["RQ2_ORIG_HOME"] = str(Path.home())          # recorded BEFORE redirection: tests prove ~/.hermes is untouched
os.environ.update({"RQ2_WS": str(WS), "RQ2_M7D_RUNTIME": str(runtime), "RQ2_M7D_OUT": str(out),
                   "HERMES_HOME": str(runtime / "default-home"), "HOME": str(runtime / "user"),
                   "USERPROFILE": str(runtime / "user")})
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL") or k == "OLLAMA_HOST":
        del os.environ[k]
sys.dont_write_bytecode = True
sys.path[:0] = [str(WS / "src"), str(WS / "tests" / "m7d")]
if hermes:
    sys.path[:0] = [str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}"), str(WS / ".deps" / "py314-h0225")]
t0 = time.time()
suite, loaded, results = unittest.TestSuite(), [], []
for name in mods:
    m = __import__(name)
    loaded.append(m)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(m))
stream = io.StringIO()
res = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
(out / "unittest.log").write_text(stream.getvalue(), encoding="utf-8", newline="\n")
for m in loaded:
    results += getattr(m, "RESULTS", [])
with open(out / "checks.jsonl", "w", encoding="utf-8", newline="\n") as f:
    for r in results:
        f.write(json.dumps(r, sort_keys=True, default=str) + "\n")
verdicts = {}
for r in results:
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
summary = {"modules": {m.__name__: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest() for m in loaded},
           "genuine_hermes_on_path": hermes, "hermes_commit": COMMIT if hermes else None,
           "python": sys.version.split()[0], "platform": platform.platform(),
           "unittest": {"run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
                        "skipped": len(res.skipped), "was_successful": res.wasSuccessful()},
           "check_verdicts": verdicts, "checks": {r["id"]: r["verdict"] for r in results},
           "check_kinds": {r["id"]: r.get("kind") for r in results},
           "network_attempts": NET, "runtime_dir": str(runtime.relative_to(WS)).replace("\\", "/"),
           "seconds": round(time.time() - t0, 2), "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
(out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8", newline="\n")
print(json.dumps({k: summary[k] for k in ("unittest", "check_verdicts", "seconds")} | {"network_attempts": len(NET)}))
for kind, items in (("FAIL", res.failures), ("ERROR", res.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n" + "\n".join(tb.strip().splitlines()[-12:])[:3000])
