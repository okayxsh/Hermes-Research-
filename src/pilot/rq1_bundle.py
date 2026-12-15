"""M7C: hash-verified import of the byte-exact RQ1 bridge bundle (bundles/rq1-bridge/src; manifests/RQ1_BRIDGE_BUNDLE.json).

Fixes two verified deployment defects of the M5R/M5S pilot:
  1. RQ1 code was located at a sibling repository path and appended to sys.path, so any other `rq1` package earlier on
     sys.path would have been imported instead (shadowing), and nothing checked that the executed files were the hashed
     ones; the pilot identity also hashed only 11 of the 22 RQ1 files actually executed (5 package __init__ files and
     hermes/adapter, capabilities, models, reconcile, utils/__init__, utils/time were executed unhashed);
  2. those files were CRLF in the laptop's RQ1 working copy, so a Linux LF checkout of RQ1 would change them.
install() verifies every bundle file against the manifest, then puts a meta-path finder FIRST: every `rq1` / `rq1.*`
import is served only from the bundle, only if listed in the manifest, and only after its bytes re-verify; code is
compiled from those verified bytes (never from a .pyc). Anything else raises BundleError (fail closed).
"""
from __future__ import annotations

import hashlib, importlib.abc, importlib.util, json, sys
from pathlib import Path

MANIFEST = "manifests/RQ1_BRIDGE_BUNDLE.json"
ROOT = "bundles/rq1-bridge/src"


class BundleError(ImportError):
    pass


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class _VerifiedLoader(importlib.abc.Loader):
    def __init__(self, path: Path, expected: str):
        self.path, self.expected = Path(path), expected

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        data = self.path.read_bytes()
        if _sha(data) != self.expected:
            raise BundleError(f"rq1 bundle file changed since verification: {self.path.name}")
        exec(compile(data, str(self.path), "exec", dont_inherit=True), module.__dict__)


class _BundleFinder(importlib.abc.MetaPathFinder):
    def __init__(self, root: Path, files: dict):
        self.root, self.files = root, files

    def find_spec(self, fullname, path=None, target=None):
        if fullname != "rq1" and not fullname.startswith("rq1."):
            return None
        rel = fullname.replace(".", "/")
        if f"{rel}/__init__.py" in self.files:
            f = f"{rel}/__init__.py"
            return importlib.util.spec_from_file_location(fullname, self.root / f, loader=_VerifiedLoader(self.root / f, self.files[f]),
                                                          submodule_search_locations=[str(self.root / rel)])
        if f"{rel}.py" in self.files:
            f = f"{rel}.py"
            return importlib.util.spec_from_file_location(fullname, self.root / f, loader=_VerifiedLoader(self.root / f, self.files[f]))
        raise BundleError(f"rq1 module {fullname!r} is not in the verified RQ2 bundle (unauthorised import)")


_STATE = {"installed": None}


def install(ws: Path) -> dict:
    """Verify the whole bundle and install the finder (idempotent per process; refuses a conflicting earlier import)."""
    ws = Path(ws).resolve()
    if _STATE["installed"] is not None:
        if _STATE["installed"]["workspace"] != str(ws):
            raise BundleError("rq1 bundle already installed from a different workspace in this process")
        return _STATE["installed"]
    try:
        man = json.loads((ws / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BundleError(f"rq1 bundle manifest unreadable: {e}") from e
    root = ws / man.get("bundle_root", ROOT)
    files = man.get("files") or {}
    bad = [rel for rel, h in files.items() if not (root / rel).is_file() or _sha((root / rel).read_bytes()) != h]
    if not files or bad:
        raise BundleError(f"rq1 bundle does not match its manifest: {bad[:5] or 'empty manifest'}")
    early = sorted(n for n in sys.modules if n == "rq1" or n.startswith("rq1."))
    if early:
        raise BundleError(f"rq1 modules were imported before the verified bundle was installed: {early[:3]}")
    finder = _BundleFinder(root, files)
    sys.meta_path.insert(0, finder)
    _STATE["installed"] = {"workspace": str(ws), "bundle_root": str(root), "files": len(files),
                           "manifest_sha256": _sha((ws / MANIFEST).read_bytes())}
    return _STATE["installed"]


def loaded_report() -> dict:
    """Every imported rq1 module must have been served by the verified loader from inside the bundle."""
    info = _STATE["installed"]
    if info is None:
        return {"ok": False, "errors": ["bundle not installed"], "modules": {}}
    root = Path(info["bundle_root"]).resolve()
    errs, mods = [], {}
    for n, m in sorted(sys.modules.items()):
        if n != "rq1" and not n.startswith("rq1."):
            continue
        f = getattr(m, "__file__", None)
        spec = getattr(m, "__spec__", None)
        mods[n] = f
        try:
            Path(f).resolve().relative_to(root)
        except (TypeError, ValueError):
            errs.append(f"{n} loaded from outside the bundle: {f}")
        if not isinstance(getattr(spec, "loader", None), _VerifiedLoader):
            errs.append(f"{n} was not loaded by the verifying loader")
    return {"ok": not errs, "errors": errs, "modules": mods}
