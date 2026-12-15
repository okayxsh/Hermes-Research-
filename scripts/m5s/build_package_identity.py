"""Build manifests/M5S_PILOT_PACKAGE.json with pilot.code_identity (the SAME function every gate uses to verify).
The M5R manifest is left untouched; the two M5R files changed in M5S are preserved byte-exact in archive/m5r-pilot-package/.
Usage: python -E scripts/m5s/build_package_identity.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
from pilot import code_identity as CI  # noqa: E402

assert CI.MANIFEST == "manifests/M5S_PILOT_PACKAGE.json", CI.MANIFEST
out = WS / CI.MANIFEST
if out.exists() and "--rebuild" not in sys.argv:
    sys.exit(f"REFUSING: {out} exists (pass --rebuild)")
cur = CI.current_identity(WS)
missing = [k for k, v in cur["files"].items() if v is None]
if missing:
    sys.exit(f"REFUSING: tracked files missing: {missing}")
prev = json.loads((WS / "manifests" / "M5R_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
changed = sorted(k for k in set(cur["files"]) & set(prev["files"]) if cur["files"][k] != prev["files"][k])
added = sorted(set(cur["files"]) - set(prev["files"]))
removed = sorted(set(prev["files"]) - set(cur["files"]))
archived = {}
for rel in changed:
    a = WS / "archive" / "m5r-pilot-package" / rel
    archived[rel] = {"archive": a.relative_to(WS).as_posix(),
                     "archive_sha256": hashlib.sha256(a.read_bytes()).hexdigest() if a.is_file() else None,
                     "m5r_sha256": prev["files"][rel]}
bad = [r for r, v in archived.items() if v["archive_sha256"] != v["m5r_sha256"]]
if bad:
    sys.exit(f"REFUSING: archived M5R copies missing or not byte-exact: {bad}")
man = {"schema": "rq2-m5s-pilot-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
       "note": ("Executable identity of the RQ2 pilot after M5S (positive GPU placement). Every gate refuses to run if the "
                "executed code differs. Outputs, configs (bound by hash per run), docs and results are excluded. "
                "Regenerate only by script. M5R results remain attributable to the M5R package below."),
       "identity_sha256": cur["identity_sha256"], "files": cur["files"],
       "changes_from_m5r": {"changed": changed, "added": added, "removed": removed},
       "previous_package": {"manifest": "manifests/M5R_PILOT_PACKAGE.json", "identity_sha256": prev["identity_sha256"],
                            "archived_m5r_code": archived}}
out.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"]),
                  "changes_from_m5r": man["changes_from_m5r"]}, indent=1))
