"""Build manifests/M7D_PACKAGE.json: identity of the M7D analysis, orchestration, scheduling, budgeting and production
wiring code (+ tests, scripts and PROPOSED configs). Earlier packages are referenced, not redefined.
Usage: python -E -B scripts/m7d/build_package_manifest.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "manifests" / "M7D_PACKAGE.json"
FILES = ["src/analysis/rq2_analysis.py", "src/analysis/archival.py", "src/experiment/__init__.py",
         "src/experiment/controller.py", "src/experiment/scheduler.py", "src/experiment/workers.py", "src/experiment/budget.py",
         "src/production/__init__.py", "src/production/backends.py", "src/production/eval_runner.py",
         "src/production/streams.py", "scripts/m7d/rq2ctl.py", "scripts/m7d/run_tests.py",
         "scripts/m7d/build_package_manifest.py", "scripts/m7d/make_deploy_package.py", "scripts/m7d/rq2.sh",
         "scripts/m7d/configs/analysis.PROPOSED.json",
         "scripts/m7d/configs/experiment.synthetic.PROPOSED.json", "scripts/m7d/configs/workers.TEMPLATE.json",
         "scripts/m7d/configs/deploy.TEMPLATE.json", "scripts/m7d/configs/reservations.TEMPLATE.json",
         "tests/m7d/m7d_fixtures.py", "tests/m7d/test_m7d_stats.py", "tests/m7d/test_m7d_archival.py",
         "tests/m7d/test_m7d_orchestration.py", "tests/m7d/test_m7d_native.py", "tests/m7d/test_m7d_cli.py"]
EXTERNAL = {"m7c:manifests/M7C_PACKAGE.json": "manifests/M7C_PACKAGE.json",
            "pilot:manifests/M7C_PILOT_PACKAGE.json": "manifests/M7C_PILOT_PACKAGE.json",
            "bundle:manifests/RQ1_BRIDGE_BUNDLE.json": "manifests/RQ1_BRIDGE_BUNDLE.json",
            "m7a:manifests/M7A_PACKAGE.json": "manifests/M7A_PACKAGE.json", "m7b:manifests/M7B_PACKAGE.json": "manifests/M7B_PACKAGE.json",
            "m5s-stats:src/analysis/rq2_stats.py": "src/analysis/rq2_stats.py"}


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
    man = {"schema": "rq2-m7d-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "note": ("Identity of the M7D analysis/orchestration/production-wiring code. SYNTHETIC — ENGINEERING VALIDATION "
                    "ONLY — NOT SCIENTIFIC EVIDENCE. Methodology and configuration values are PROPOSED. Regenerate only by "
                    "script."), **cur, "baseline_commit": "5dfbf875359f49a675bd6060479bb10e51b42a68"}
    OUT.write_bytes((json.dumps(man, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"])}))
