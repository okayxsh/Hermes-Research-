"""Build manifests/M7C_PILOT_PACKAGE.json (pilot package AMENDMENT for the byte-exact RQ1 bridge bundle).
The M5S manifest stays unchanged; the M5S files replaced here are preserved byte-exact in archive/m5s-pilot-package/.
Usage: python -E -B scripts/m7c/build_pilot_package.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
from pilot import code_identity as CI  # noqa: E402

assert CI.MANIFEST == "manifests/M7C_PILOT_PACKAGE.json", CI.MANIFEST
out = WS / CI.MANIFEST
if out.exists() and "--rebuild" not in sys.argv:
    sys.exit(f"REFUSING: {out} exists (pass --rebuild)")
cur = CI.current_identity(WS)
missing = [k for k, v in cur["files"].items() if v is None]
if missing:
    sys.exit(f"REFUSING: tracked files missing: {missing}")
prev = json.loads((WS / "manifests" / "M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
changed = sorted(k for k in set(cur["files"]) & set(prev["files"]) if cur["files"][k] != prev["files"][k])
archived = {}
for rel in changed:
    a = WS / "archive" / "m5s-pilot-package" / rel
    archived[rel] = {"archive": a.relative_to(WS).as_posix(), "m5s_sha256": prev["files"][rel],
                     "archive_sha256": hashlib.sha256(a.read_bytes()).hexdigest() if a.is_file() else None}
bad = [r for r, v in archived.items() if v["archive_sha256"] != v["m5s_sha256"]]
if bad:
    sys.exit(f"REFUSING: archived M5S copies missing or not byte-exact: {bad}")
man = {"schema": "rq2-m7c-pilot-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
       "note": ("AMENDMENT of the M5S pilot package (M7C): RQ1 bridge code is imported only from the byte-exact, hash-verified "
                "bundle (bundles/rq1-bridge, manifests/RQ1_BRIDGE_BUNDLE.json) and the identity now covers all 22 executed "
                "RQ1 files instead of 11 sibling-repo files. NOT an approval: the hermes-source-and-packaging approval must "
                "reference this identity. M5S results remain attributable to the M5S package."),
       "identity_sha256": cur["identity_sha256"], "files": cur["files"],
       "changes_from_m5s": {"changed": changed, "added": sorted(set(cur["files"]) - set(prev["files"])),
                            "removed": sorted(set(prev["files"]) - set(cur["files"]))},
       "rq1_pins_preserved": {k[len("rq1:"):]: {"m5s": v, "bundle": cur["files"].get("rq1-bundle:" + k[len("rq1:src/"):])}
                              for k, v in prev["files"].items() if k.startswith("rq1:")},
       "previous_package": {"manifest": "manifests/M5S_PILOT_PACKAGE.json", "identity_sha256": prev["identity_sha256"],
                            "archived_m5s_code": archived}}
if any(v["m5s"] != v["bundle"] for v in man["rq1_pins_preserved"].values()):
    sys.exit("REFUSING: a previously pinned RQ1 file differs in the bundle")
out.write_bytes((json.dumps(man, indent=1) + "\n").encode("utf-8"))
print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"]), "changes": man["changes_from_m5s"]["changed"],
                  "added": len(man["changes_from_m5s"]["added"]), "removed": len(man["changes_from_m5s"]["removed"])}))
