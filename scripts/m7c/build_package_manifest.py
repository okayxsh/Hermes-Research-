"""Build manifests/M7C_PACKAGE.json: identity of the M7C evaluation engine (code, tests, scripts, PROPOSED configs).
The amended pilot package (manifests/M7C_PILOT_PACKAGE.json), M7A and M7B packages are referenced, not redefined.
Usage: python -E -B scripts/m7c/build_package_manifest.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "manifests" / "M7C_PACKAGE.json"
FILES = ["src/evaluation/__init__.py", "src/evaluation/plan.py", "src/evaluation/provenance.py", "src/evaluation/runner.py",
         "src/evaluation/mock_policy.py", "src/evaluation/export.py", "scripts/m7c/run_eval.py", "scripts/m7c/run_tests.py",
         "scripts/m7c/build_rq1_bundle.py", "scripts/m7c/build_pilot_package.py", "scripts/m7c/build_package_manifest.py",
         "scripts/m7c/configs/valuation.PROPOSED.json", "scripts/m7c/configs/heldout.PROPOSED.json",
         "tests/m7c/test_m7c_bundle.py", "tests/m7c/test_m7c_pure.py", "tests/m7c/test_m7c_native.py",
         "tests/m7c/test_m7c_amendments.py"]
EXTERNAL = {"pilot:manifests/M7C_PILOT_PACKAGE.json": "manifests/M7C_PILOT_PACKAGE.json",
            "bundle:manifests/RQ1_BRIDGE_BUNDLE.json": "manifests/RQ1_BRIDGE_BUNDLE.json",
            "m7a:manifests/M7A_PACKAGE.json": "manifests/M7A_PACKAGE.json", "m7b:manifests/M7B_PACKAGE.json": "manifests/M7B_PACKAGE.json"}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def current() -> dict:
    files = {rel: sha(WS / rel) for rel in FILES}
    files.update({k: sha(WS / v) for k, v in EXTERNAL.items()})
    return {"files": files, "identity_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


if __name__ == "__main__":
    if OUT.exists() and "--rebuild" not in sys.argv:
        sys.exit(f"REFUSING: {OUT} exists (pass --rebuild)")
    cur = current()
    man = {"schema": "rq2-m7c-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "note": ("Identity of the M7C evaluation engine. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE. "
                    "Configuration values are PROPOSED. Regenerate only by script."),
           **cur, "baseline_commit": "394a4850174707f735fb191c973dbecff6896247"}
    OUT.write_bytes((json.dumps(man, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"])}))
