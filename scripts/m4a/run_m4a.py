"""Run ONE M4A test module in a fresh isolated Hermes home (Hermes 0.22.5 from the commit zip).

Usage (Idle priority, affinity 0x3, one process at a time):
  python -E run_m4a.py <test-module> <run-dir>
The process CWD must be <run-dir>'s parent or any workspace dir; Hermes is given cwd=<run-dir>/cwd explicitly.
Outbound network is blocked inside the process (socket-level guard) and every attempt is recorded.
"""
import hashlib, io, json, os, platform, socket, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
SRC = str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}")
DEPS = str(WS / ".deps" / "py314-h0225")

modname, run_dir = sys.argv[1], Path(sys.argv[2]).resolve()
run_dir.relative_to(WS)
if run_dir.exists():
    sys.exit(f"REFUSING: {run_dir} exists")
home, user, cwd = run_dir / "home", run_dir / "user", run_dir / "cwd"
for d in (home, user, cwd):
    d.mkdir(parents=True)
(home / "config.yaml").write_text(
    "curator:\n  enabled: false\n  consolidate: false\n"
    "skills:\n  creation_nudge_interval: 0\n"
    "agent:\n  environment_probe: false\n"
    "tools:\n  tool_search:\n    enabled: \"off\"\n", encoding="utf-8")   # all tools eager (as in RQ1); no BM25 deferral
os.environ.update({"HERMES_HOME": str(home), "HOME": str(user), "USERPROFILE": str(user),
                   "RQ2_M4A_OUT": str(run_dir), "RQ2_WS": str(WS), "RQ2_M4A_CWD": str(cwd)})
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL"):
        del os.environ[k]

# ---- network guard: no outbound connections at all; record attempts ----
NET_ATTEMPTS = []
_orig_connect = socket.socket.connect
_orig_create = socket.create_connection


def _blocked_connect(self, address, *a, **k):
    NET_ATTEMPTS.append({"api": "socket.connect", "address": repr(address)[:120]})
    raise OSError("RQ2 M4A network guard: outbound connections are blocked")


def _blocked_create(address, *a, **k):
    NET_ATTEMPTS.append({"api": "socket.create_connection", "address": repr(address)[:120]})
    raise OSError("RQ2 M4A network guard: outbound connections are blocked")


socket.socket.connect = _blocked_connect
socket.create_connection = _blocked_create

sys.dont_write_bytecode = True
sys.path[:0] = [SRC, DEPS, str(WS / "src"), str(WS / "tests" / "m4a")]
t0 = time.time()
T = __import__(modname)
T.NET_ATTEMPTS = NET_ATTEMPTS
stream = io.StringIO()
result = unittest.TextTestRunner(stream=stream, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(T))
(run_dir / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")
with open(run_dir / "results.jsonl", "w", encoding="utf-8") as f:
    for r in getattr(T, "RESULTS", []):
        f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
verdicts = {}
for r in getattr(T, "RESULTS", []):
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
summary = {"module": modname, "module_sha256": hashlib.sha256(Path(T.__file__).read_bytes()).hexdigest(),
           "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "hermes_commit": COMMIT,
           "python": sys.version.split()[0], "platform": platform.platform(),
           "unittest": {"run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
                        "skipped": len(result.skipped), "was_successful": result.wasSuccessful()},
           "check_verdicts": verdicts, "network_attempts": NET_ATTEMPTS, "seconds": round(time.time() - t0, 2),
           "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
(run_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("module", "unittest", "check_verdicts", "seconds")} | {"network_attempts": len(NET_ATTEMPTS)}))
for kind, items in (("FAIL", result.failures), ("ERROR", result.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n" + "\n".join(tb.strip().splitlines()[-4:])[:900])
