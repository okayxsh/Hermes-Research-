"""M5R code identity (manifest switched to M5S in M5S): every gate verifies the EXECUTED source against MANIFEST before doing
anything, and a pilot run is bound to the identity it started with (changes need a new run id or a recorded amendment).

Identity = sha256 over {relative path: sha256} for: the pilot package (every *.py in src/pilot, so a planted extra module
is also a mismatch), the runner, the reused M3/M4A/M4B modules it imports, the Hermes commit zip and (M7C) every file of
the byte-exact RQ1 bridge bundle + its manifest (the full executed closure; previously 11 sibling-repo files only).
Experiment outputs, configs (bound separately by hash), docs and results are NOT part of it.
"""
from __future__ import annotations

import hashlib, json
from pathlib import Path

MANIFEST = "manifests/M7C_PILOT_PACKAGE.json"     # M7C amendment; M5S/M5R manifests and replaced code are preserved (archive/)
FIXED_FILES = ["scripts/pilot/run_gate.py", "src/m4b/env_bridge.py", "src/m4b/alfworld_plugin.py", "src/m4b/conditions.py",
               "src/m4b/eventlog.py", "src/agentproof/fake_model.py", "src/workload/virtual_clock.py"]
HERMES_ZIP = ".cache/hermes-bf0203a7.zip"
RQ1_REPO = "../experiment/rq1-protocol-migration"   # historical (M5R/M5S); RQ1 code now comes from the bundle below
RQ1_BUNDLE_MANIFEST = "manifests/RQ1_BRIDGE_BUNDLE.json"


class CodeIdentityError(RuntimeError):
    pass


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tracked_files(ws: Path) -> list:
    return sorted({p.relative_to(ws).as_posix() for p in (ws / "src" / "pilot").glob("*.py")} | set(FIXED_FILES))


def current_identity(ws: Path, *, rq1_files: list | None = None, include_zip: bool = True) -> dict:
    """rq1_files=None: every file of the verified RQ1 bridge bundle (the full transitive closure actually executed) plus
    the bundle manifest; rq1_files=[]: none (unit tests on miniature workspaces)."""
    ws = Path(ws)
    files = {}
    for rel in tracked_files(ws):
        p = ws / rel
        files[rel] = _sha_file(p) if p.is_file() else None
    if include_zip:
        z = ws / HERMES_ZIP
        files["hermes:" + HERMES_ZIP] = _sha_file(z) if z.is_file() else None
    if rq1_files is None:
        mp = ws / RQ1_BUNDLE_MANIFEST
        files["rq1-bundle-manifest:" + RQ1_BUNDLE_MANIFEST] = _sha_file(mp) if mp.is_file() else None
        try:
            man = json.loads(mp.read_text(encoding="utf-8"))
            root, listed = ws / man["bundle_root"], sorted(man["files"])
        except (OSError, ValueError, KeyError):
            root, listed = None, []
        for rel in listed:
            p = root / rel
            files["rq1-bundle:" + rel] = _sha_file(p) if p.is_file() else None
    else:
        for rel in rq1_files:
            files["rq1:" + rel] = None
    return {"files": files, "identity_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


def compare(current: dict, manifest: dict) -> list:
    if not manifest or "files" not in manifest:
        return ["package identity manifest missing or unreadable"]
    a, b = current["files"], manifest["files"]
    errs = [f"missing file: {k}" for k in sorted(set(b) - set(a))]
    errs += [f"unexpected extra file: {k}" for k in sorted(set(a) - set(b))]
    errs += [f"changed: {k}" for k in sorted(set(a) & set(b)) if a[k] != b[k]]
    errs += [f"absent on disk: {k}" for k, v in sorted(a.items()) if v is None]
    if not errs and current["identity_sha256"] != manifest.get("identity_sha256"):
        errs.append("identity hash differs from manifest")
    return errs


def load_manifest(ws: Path):
    p = Path(ws) / MANIFEST
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def verify_or_raise(ws: Path) -> dict:
    cur = current_identity(ws)
    errs = compare(cur, load_manifest(ws))
    if errs:
        raise CodeIdentityError(f"executed code does not match {MANIFEST}: " + "; ".join(errs[:6]))
    return cur
