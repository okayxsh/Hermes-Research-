"""Build manifests/M5R_PILOT_PACKAGE.json with pilot.code_identity (the SAME function every gate uses to verify).
Usage: python -E scripts/m5r/build_package_identity.py [--rebuild]"""
import json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
from pilot import code_identity as CI  # noqa: E402

out = WS / CI.MANIFEST
if out.exists() and "--rebuild" not in sys.argv:
    sys.exit(f"REFUSING: {out} exists (pass --rebuild)")
cur = CI.current_identity(WS)
missing = [k for k, v in cur["files"].items() if v is None]
if missing:
    sys.exit(f"REFUSING: tracked files missing: {missing}")
man = {"schema": "rq2-m5r-pilot-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
       "note": ("Executable identity of the RQ2 pilot. Every gate refuses to run if the executed code differs. "
                "Outputs, configs (bound by hash per run), docs and results are excluded. Regenerate only by script."),
       "identity_sha256": cur["identity_sha256"], "files": cur["files"],
       "previous_package": {"manifest": "manifests/M5P_PILOT_PACKAGE.json",
                            "archived_m5p_code": "archive/m5p-pilot-package/ (exact copies of the M5P versions replaced in M5R)"}}
out.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"])}, indent=1))
