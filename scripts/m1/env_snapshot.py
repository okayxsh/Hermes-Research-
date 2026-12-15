"""Record which installed (non-stdlib, non-Hermes) distributions the M1 target modules actually load.

Usage: python -E env_snapshot.py <label> <hermes-src> <extra-or-> <out.json>
Uses a throwaway HERMES_HOME under the run's out dir; no bytecode written.
"""
import importlib, importlib.metadata as md, json, os, sys, sysconfig
from pathlib import Path

label, src, extra, out = sys.argv[1:5]
out = Path(out)
home = out.parent / f"envsnap-{label}-home"
home.mkdir(parents=True, exist_ok=True)
os.environ["HERMES_HOME"] = str(home)
sys.dont_write_bytecode = True
sys.path.insert(0, src)
if extra != "-":
    sys.path.insert(1, extra)
for m in ["agent.skill_utils", "tools.skill_provenance", "tools.skill_usage", "tools.skills_tool",
          "tools.skill_manager_tool", "agent.curator", "cron.jobs", "agent.agent_init"]:
    importlib.import_module(m)

stdlib = sysconfig.get_paths()["stdlib"].lower()
pkg_to_dist = md.packages_distributions()
dists = {}
for name, mod in list(sys.modules.items()):
    f = getattr(mod, "__file__", None) or ""
    top = name.split(".")[0]
    fl = f.lower()
    third_party = "site-packages" in fl or (extra != "-" and fl.startswith(extra.lower()))
    if not f or not third_party or src.lower() in fl:     # note: site-packages lives under the stdlib dir
        continue
    for d in pkg_to_dist.get(top, [top]):
        try:
            dists[d] = md.version(d)
        except md.PackageNotFoundError:
            dists[d] = "unknown"
res = {"label": label, "python": sys.version.split()[0], "executable": sys.executable,
       "third_party_loaded": dict(sorted(dists.items()))}
out.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps(res))
