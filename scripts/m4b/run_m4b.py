"""Run ONE M4B test module. Hermes 0.22.5 from the commit zip; FIXED model-visible home path, recreated per process.

Usage (Idle priority, affinity 0x3, one process at a time):
  python -E run_m4b.py <test-module> <out-dir> [key=value ...]    (key=value -> env RQ2_M4B_<KEY>)
Fixed runtime paths (identical across processes, so model-visible paths never differ between runs/conditions):
  rq2-workspace/runtime/m4b/home      HERMES_HOME (skills, config, the RQ2 user plugin)
  rq2-workspace/runtime/m4b/parking   masked-condition parking (outside the skills tree)
  rq2-workspace/runtime/m4b/cwd       agent cwd
Outbound network is blocked in-process; attempts are recorded.
"""
import hashlib, io, json, os, platform, shutil, socket, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
SRC = str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}")
DEPS = str(WS / ".deps" / "py314-h0225")
RUNTIME = WS / "runtime" / "m4b"
HOME, PARK, CWD, USER = RUNTIME / "home", RUNTIME / "parking", RUNTIME / "cwd", RUNTIME / "user"
M2_CLEAN = WS / "results" / "m2" / "run-A-1" / "home" / "skills"

modname, out_dir = sys.argv[1], Path(sys.argv[2]).resolve()
out_dir.relative_to(WS)
if out_dir.exists():
    sys.exit(f"REFUSING: {out_dir} exists")
out_dir.mkdir(parents=True)

# fresh fixed runtime (guarded: only ever inside rq2-workspace/runtime/m4b)
if RUNTIME.exists():
    RUNTIME.resolve().relative_to((WS / "runtime").resolve())
    shutil.rmtree(RUNTIME)
for d in (HOME / "skills", PARK, CWD, USER):
    d.mkdir(parents=True)
(HOME / "config.yaml").write_text(
    "curator:\n  enabled: false\n  consolidate: false\n"
    "skills:\n  creation_nudge_interval: 0\n"
    "agent:\n  environment_probe: false\n"
    "tools:\n  tool_search:\n    enabled: \"off\"\n"
    "plugins:\n  enabled:\n  - rq2-alfworld\n", encoding="utf-8")
plug = HOME / "plugins" / "rq2-alfworld"
plug.mkdir(parents=True)
(plug / "plugin.yaml").write_text("name: rq2-alfworld\nversion: \"0.1.0\"\n"
                                  "description: RQ2 M4B in-process bridge to RQ1 ALFWorld tools (engineering fixture).\n",
                                  encoding="utf-8")
(plug / "__init__.py").write_text('"""RQ2 user plugin loaded by Hermes\'s own plugin manager."""\n'
                                  "from m4b.alfworld_plugin import register  # noqa: F401\n", encoding="utf-8")
slugs = sorted(p.name for p in M2_CLEAN.iterdir() if p.is_dir() and p.name.startswith("rq1-"))
for i, s in enumerate(slugs, 1):
    (HOME / "skills" / s).mkdir()
    (HOME / "skills" / s / "SKILL.md").write_bytes((M2_CLEAN / s / "SKILL.md").read_bytes())
    if i % 10 == 0:
        time.sleep(0.5)

os.environ.update({"HERMES_HOME": str(HOME), "HOME": str(USER), "USERPROFILE": str(USER), "RQ2_WS": str(WS),
                   "RQ2_M4B_OUT": str(out_dir), "RQ2_M4B_CWD": str(CWD), "RQ2_M4B_PARK": str(PARK)})
for kv in sys.argv[3:]:
    k, v = kv.split("=", 1)
    os.environ[f"RQ2_M4B_{k.upper()}"] = v
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL"):
        del os.environ[k]
NET_ATTEMPTS = []


def _blocked(*a, **k):
    NET_ATTEMPTS.append(repr(a[1:2])[:120] if len(a) > 1 else repr(a[:1])[:120])
    raise OSError("RQ2 M4B network guard: outbound connections are blocked")


socket.socket.connect = lambda self, address, *a, **k: _blocked(self, address)
socket.create_connection = lambda address, *a, **k: _blocked(None, address)

sys.dont_write_bytecode = True
sys.path[:0] = [SRC, DEPS, str(WS / "src"), str(WS / "tests" / "m4b")]
t0 = time.time()
T = __import__(modname)
T.NET_ATTEMPTS = NET_ATTEMPTS
stream = io.StringIO()
result = unittest.TextTestRunner(stream=stream, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(T))
(out_dir / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")
with open(out_dir / "checks.jsonl", "w", encoding="utf-8") as f:
    for r in getattr(T, "RESULTS", []):
        f.write(json.dumps(r, ensure_ascii=False, default=str, sort_keys=True) + "\n")
verdicts = {}
for r in getattr(T, "RESULTS", []):
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
summary = {"module": modname, "module_sha256": hashlib.sha256(Path(T.__file__).read_bytes()).hexdigest(),
           "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "hermes_commit": COMMIT,
           "args": sys.argv[3:], "python": sys.version.split()[0], "platform": platform.platform(),
           "unittest": {"run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
                        "skipped": len(result.skipped), "was_successful": result.wasSuccessful()},
           "check_verdicts": verdicts, "network_attempts": NET_ATTEMPTS, "seconds": round(time.time() - t0, 2),
           "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
(out_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("module", "unittest", "check_verdicts", "seconds")} | {"network_attempts": len(NET_ATTEMPTS)}))
for kind, items in (("FAIL", result.failures), ("ERROR", result.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n" + "\n".join(tb.strip().splitlines()[-5:])[:1200])
