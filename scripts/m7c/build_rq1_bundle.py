"""Build the byte-exact RQ2 dependency bundle of RQ1 bridge code (M7C deployment fix). Reads RQ1, never writes it.

1. Discover the TRANSITIVE import closure empirically: a separate `python -I -B` process with ONLY RQ1's src on the path
   imports every RQ1 entry module the RQ2 pilot uses (m4b.env_bridge, pilot.env_backends) and reports each loaded
   rq1 module file. (-B: no bytecode is ever written into RQ1.)
2. Copy exactly those files, byte-for-byte (CRLF preserved), into bundles/rq1-bridge/src/rq1/... (`bundles/** -text`
   in .gitattributes, so git never converts their bytes on any platform).
3. Verify every copy against its source, and the 11 files already pinned by the M5S pilot identity against those pins.
4. Write manifests/RQ1_BRIDGE_BUNDLE.json (per-file sha256, line endings, closure, source reference).
Usage: python -E -B scripts/m7c/build_rq1_bundle.py [--rebuild]"""
import hashlib, json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
RQ1 = WS.parent / "experiment" / "rq1-protocol-migration"
SRC = RQ1 / "src"
BUNDLE = WS / "bundles" / "rq1-bridge" / "src"
OUT = WS / "manifests" / "RQ1_BRIDGE_BUNDLE.json"
ENTRY = ["rq1.bridge.episode_manager", "rq1.bridge.environment", "rq1.bridge.models", "rq1.hermes.plugin_runtime",
         "rq1.bridge.adapters.task_index", "rq1.bridge.adapters.alfworld_v042", "rq1.bridge.adapters.capabilities",
         "rq1.bridge.adapters.unseen_access", "rq1.bridge.adapters.base", "rq1.recovery.state_digest", "rq1.recovery.models"]
PROBE = ("import sys, json, os; sys.path.insert(0, sys.argv[1])\n"
         "for m in sys.argv[2:]: __import__(m)\n"
         "root = sys.argv[1]\n"
         "print(json.dumps(sorted(os.path.relpath(m.__file__, root).replace(os.sep, '/') for n, m in sys.modules.items()"
         " if n.split('.')[0] == 'rq1' and getattr(m, '__file__', None))))")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


if __name__ == "__main__":
    if OUT.exists() and "--rebuild" not in sys.argv:
        sys.exit(f"REFUSING: {OUT} exists (pass --rebuild)")
    r = subprocess.run([sys.executable, "-I", "-B", "-c", PROBE, str(SRC)] + ENTRY, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"closure probe failed: {r.stderr[-800:]}")
    closure = json.loads(r.stdout.strip().splitlines()[-1])
    pilot = json.loads((WS / "manifests" / "M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))["files"]
    pinned = {k[len("rq1:src/"):]: v for k, v in pilot.items() if k.startswith("rq1:src/")}
    files, eol, bad = {}, {}, []
    for i, rel in enumerate(closure, 1):
        data = (SRC / rel).read_bytes()
        dst = BUNDLE / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and dst.read_bytes() != data:
            bad.append(f"existing bundle file differs from RQ1 source: {rel}")
            continue
        dst.write_bytes(data)
        if dst.read_bytes() != data:
            bad.append(f"copy not byte-exact: {rel}")
        files[rel] = sha(data)
        eol[rel] = "CRLF" if b"\r\n" in data else "LF"
    missing_pins = sorted(set(pinned) - set(files))
    pin_mismatch = sorted(k for k in pinned if k in files and files[k] != pinned[k])
    if bad or missing_pins or pin_mismatch:
        sys.exit(f"REFUSING: {bad[:3]} missing pinned {missing_pins} pin mismatch {pin_mismatch}")
    head = (WS.parent / "experiment" / "runpod-preparation-clone" / ".git" / "worktrees" / "rq1-protocol-migration" / "HEAD")
    man = {"schema": "rq2-rq1-bridge-bundle-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "bundle_root": "bundles/rq1-bridge/src", "files": files, "line_endings": eol, "file_count": len(files),
           "closure": {"method": "separate python -I -B process, only RQ1 src on sys.path, imports the entry modules",
                       "entry_modules": ENTRY},
           "source": {"repository_relative": "../experiment/rq1-protocol-migration/src",
                      "worktree_head_ref": head.read_text(encoding="utf-8").strip() if head.exists() else None,
                      "note": "byte-exact copies of the laptop RQ1 working copy (CRLF preserved); RQ1 was only read"},
           "m5s_pilot_identity_cross_check": {"pinned_files": len(pinned), "all_equal": True,
                                              "previously_unhashed_but_executed": sorted(set(files) - set(pinned))}}
    OUT.write_bytes((json.dumps(man, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"files": len(files), "pinned_equal": len(pinned), "newly_covered": len(set(files) - set(pinned)),
                      "crlf": sum(v == "CRLF" for v in eol.values())}))
