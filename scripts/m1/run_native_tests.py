"""Run the M1 native curator tests against ONE Hermes revision, in a fresh isolated home.

Usage (low impact: launch at Idle priority on 2 CPUs; see audits/M1_NATIVE_CURATOR_AUDIT.md):
  python -E run_native_tests.py <label> <commit> <hermes-src> <extra-path-or-> <run-dir>

- <hermes-src> may be a directory or a zip sub-path (zipimport; nothing is extracted).
- <run-dir> must NOT exist; it receives home/ (HERMES_HOME), user/ (HOME/USERPROFILE), results.jsonl,
  summary.json and unittest.log. Refuses to run outside the RQ2 workspace.
- No model, no network: provider API-key env vars are removed before Hermes is imported.
"""
import hashlib, io, json, os, platform, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

label, commit, src, extra, run_dir = sys.argv[1:6]
WS = Path(__file__).resolve().parents[2]
run_dir = Path(run_dir).resolve()
run_dir.relative_to(WS)                       # refuse anything outside the workspace
if run_dir.exists():
    sys.exit(f"REFUSING: {run_dir} exists (each run must start from a known empty state)")
home, user = run_dir / "home", run_dir / "user"
home.mkdir(parents=True)
user.mkdir()

# Isolation: Hermes home, OS home and no credentials
os.environ["HERMES_HOME"] = str(home)
os.environ["HOME"] = os.environ["USERPROFILE"] = str(user)
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k in ("OPENAI_BASE_URL", "ANTHROPIC_BASE_URL"):
        del os.environ[k]
os.environ["RQ2_M1_LABEL"] = label
os.environ["RQ2_M1_OUT"] = str(run_dir)
sys.dont_write_bytecode = True
sys.path.insert(0, src)
if extra and extra != "-":
    sys.path.insert(1, extra)
sys.path.insert(0, str(WS / "tests" / "m1"))

t0 = time.time()
import test_native_curator as T            # noqa: E402  (imports Hermes from <hermes-src>)

stream = io.StringIO()
suite = unittest.defaultTestLoader.loadTestsFromModule(T)
result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
(run_dir / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")

with open(run_dir / "results.jsonl", "w", encoding="utf-8") as f:
    for r in T.RESULTS:
        f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def _ver(mod):
    try:
        m = __import__(mod)
        return getattr(m, "__version__", None) or getattr(m, "version_info", None)
    except Exception:
        return None


verdicts = {}
for r in T.RESULTS:
    verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
hermes_file = Path(sys.modules["tools.skill_usage"].__file__)
summary = {
    "label": label, "commit": commit, "hermes_src": src, "extra_path": extra,
    "loaded_skill_usage_from": str(hermes_file),
    "python": sys.version.split()[0], "platform": platform.platform(),
    "deps": {"yaml": str(_ver("yaml")), "ruamel.yaml": str(_ver("ruamel.yaml"))},
    "test_file_sha256": hashlib.sha256((WS / "tests" / "m1" / "test_native_curator.py").read_bytes()).hexdigest(),
    "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "unittest": {"run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
                 "skipped": len(result.skipped), "was_successful": result.wasSuccessful()},
    "check_verdicts": verdicts,
    "seconds": round(time.time() - t0, 2),
    "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "real_user_hermes_dir_exists": (Path(os.path.expandvars(r"%SystemDrive%")) / "Users" / os.environ.get("USERNAME", "") / ".hermes").exists(),
}
(run_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("label", "unittest", "check_verdicts", "seconds")}))
for kind, items in (("FAIL", result.failures), ("ERROR", result.errors)):
    for test, tb in items:
        print(f"--- {kind}: {test.id()}\n{tb.strip().splitlines()[-1][:300]}")
