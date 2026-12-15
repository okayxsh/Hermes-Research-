"""M1 import probe: which third-party libraries do Hermes's skill/curator modules need?

Low-impact by design: no installs, no extraction, no bytecode writes.
Usage: python -E probe_imports.py <label> <source-path-or-zip-subpath> <hermes-home> <out.json>
(-E ignores PYTHON* env vars but keeps the user site-packages where pyyaml etc. already live.)

Missing third-party modules are recorded and replaced by inert stub modules ONLY so discovery can
continue past the first ImportError. Stubbed results are discovery data, not behavioural evidence.
"""
import importlib, importlib.abc, importlib.machinery, json, os, sys, time, types
sys.dont_write_bytecode = True

label, src, home, out = sys.argv[1:5]
extra = sys.argv[5] if len(sys.argv) > 5 else ""   # optional private dependency folder
os.environ["HERMES_HOME"] = home
os.makedirs(home, exist_ok=True)
sys.path.insert(0, src)
if extra:
    sys.path.insert(1, extra)

TARGETS = ["agent.skill_utils", "tools.skill_provenance", "tools.skill_usage", "tools.skills_tool",
           "tools.skill_manager_tool", "agent.curator"]
if len(sys.argv) > 6 and sys.argv[6]:          # optional comma-separated override (M4A: run_agent etc.)
    TARGETS = sys.argv[6].split(",")
missing = []

class _StubLoader(importlib.abc.Loader):
    def create_module(self, spec):
        m = types.ModuleType(spec.name)
        m.__path__ = []          # allow submodule imports
        m.__getattr__ = lambda attr: type(attr, (), {})  # any attribute resolves to a dummy class
        return m
    def exec_module(self, module):
        pass

class _StubFinder(importlib.abc.MetaPathFinder):
    """Last-resort finder: only reached when no real finder can locate the module."""
    def find_spec(self, name, path, target=None):
        top = name.split(".")[0]
        # never stub standard-library modules (e.g. Unix-only fcntl/pwd on Windows): Hermes probes
        # for them on purpose, and faking them would change its platform code paths.
        if top in sys.stdlib_module_names:
            return None
        # never stub a submodule of a REAL installed package (e.g. PyYAML's optional C ext yaml._yaml):
        # its absence is handled by the package itself, and a fake would change behaviour.
        if "." in name and top in sys.modules and top not in missing:
            return None
        # never stub Hermes's own packages: a missing in-repo module is a real finding
        if os.path.exists(os.path.join(src, top)) or os.path.exists(os.path.join(src, top + ".py")):
            return None
        if ".zip" in src:
            return None if _in_zip(top) else self._stub(name)
        return self._stub(name)
    def _stub(self, name):
        if name.split(".")[0] not in missing:
            missing.append(name.split(".")[0])
        return importlib.machinery.ModuleSpec(name, _StubLoader(), is_package=True)

def _in_zip(top):
    import zipimport
    zi = zipimport.zipimporter(src)
    try:
        return zi.find_spec(top) is not None
    except Exception:
        return False

if os.path.basename(out).startswith("nostub-"):    # M4A: real behaviour, no fakes (first true ImportError wins)
    pass
else:
    sys.meta_path.append(_StubFinder())

results = {}
t0 = time.time()
for mod in TARGETS:
    try:
        m = importlib.import_module(mod)
        results[mod] = {"ok": True, "file": getattr(m, "__file__", None)}
    except Exception as e:
        results[mod] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}

hermes_mods = sorted(n for n in sys.modules if n.split(".")[0] in {"agent", "tools", "hermes_cli", "hermes_constants", "utils", "gateway", "cron", "plugins"})
report = {
    "label": label, "python": sys.version.split()[0], "source": src, "hermes_home": home,
    "targets": results, "missing_third_party": sorted(missing),
    "hermes_modules_loaded": len(hermes_mods), "seconds": round(time.time() - t0, 2),
}
with open(out, "w", encoding="utf-8") as f:
    json.dump(report, f, indent=1)
print(json.dumps({k: report[k] for k in ("label", "python", "missing_third_party", "hermes_modules_loaded", "seconds")}))
print({k: v["ok"] for k, v in results.items()})
