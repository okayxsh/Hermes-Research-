"""Build manifests/M5P_PILOT_PACKAGE.json: SHA-256 of every M5P pilot-package file, of the reused M3/M4A/M4B modules,
and of the RQ1 modules the pilot imports READ-ONLY (G0 at the university compares its RQ1 snapshot with these).
Reads ~40 small files. Usage: python -E scripts/m5p/build_package_manifest.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
from pilot import identity as ID  # noqa: E402

OUT = WS / "manifests" / "M5P_PILOT_PACKAGE.json"
HEAD_REF = "experiment/runpod-preparation-clone/.git/worktrees/rq1-protocol-migration/HEAD"   # read by tests/m4b (G1)
if OUT.exists() and "--rebuild" not in sys.argv:
    sys.exit(f"REFUSING: {OUT} exists (pass --rebuild to regenerate by script)")
PATTERNS = ["src/pilot/*.py", "scripts/pilot/*.py", "scripts/pilot/configs/*.json", "scripts/m5p/*.py", "tests/m5p/*.py",
            "protocol/M5P_DESIGN_REVIEW.md", "docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md", "audits/M5P_PILOT_READINESS.md",
            "manifests/M5P_OPEN_DECISIONS.json"]
REUSED = ["src/m4b/env_bridge.py", "src/m4b/alfworld_plugin.py", "src/m4b/conditions.py", "src/m4b/eventlog.py",
          "src/m4b/episode_driver.py", "src/m4b/hermes_session.py", "src/agentproof/fake_model.py",
          "src/workload/virtual_clock.py", "src/pilot/toolcall_gate.py"]
files = sorted({p.relative_to(WS).as_posix() for pat in PATTERNS for p in WS.glob(pat) if p.is_file()})
out = {"schema": "rq2-m5p-pilot-package-v1",
       "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
       "note": "Regenerate only by script. Nothing here is approved; the package is engineering code for the M6 pilot.",
       "hermes": {"commit": ID.HERMES_COMMIT, "zip": ".cache/hermes-bf0203a7.zip", "zip_sha256": ID.HERMES_ZIP_SHA256},
       "rq1_repo_relative": "../experiment/rq1-protocol-migration",
       "rq1_imported_sha256": ID.rq1_snapshot(WS.parent / "experiment" / "rq1-protocol-migration"),
       "m4b_suite_head_ref_file": {"path_relative": HEAD_REF, "sha256": hashlib.sha256((WS.parent / HEAD_REF).read_bytes()).hexdigest()},
       "reused_unchanged_sha256": {p: hashlib.sha256((WS / p).read_bytes()).hexdigest() for p in REUSED},
       "files_sha256": {p: hashlib.sha256((WS / p).read_bytes()).hexdigest() for p in files if p != OUT.relative_to(WS).as_posix()}}
OUT.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
print(json.dumps({"files": len(out["files_sha256"]), "rq1_imported": {k: (v or "MISSING")[:12] for k, v in out["rq1_imported_sha256"].items()}}, indent=1))
