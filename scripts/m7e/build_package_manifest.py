"""Build manifests/M7E_PACKAGE.json: identity of the M7E integration code (stage backend, gated held-out adapter,
protocol-freeze enforcement, live-stream fixes, M7E runner/controller, task files, deadline scenarios, CLI, deployment
tooling, tests, templates, dependency specification). Earlier packages are referenced, not redefined; no M7A-M7D file is changed by M7E.
Usage: python -E -B scripts/m7e/build_package_manifest.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "manifests" / "M7E_PACKAGE.json"
FILES = ["src/production/stage_backend.py", "src/production/heldout.py", "src/production/protocol_freeze.py",
         "src/production/eval_runner_e.py",
         "src/production/live_streams.py", "src/production/synthetic_transport.py", "src/production/tasks.py",
         "src/experiment/controller_e.py", "src/experiment/scenarios.py",
         "scripts/m7e/rq2ctl.py", "scripts/m7e/rq2.sh", "scripts/m7e/run_tests.py", "scripts/m7e/build_package_manifest.py",
         "scripts/m7e/make_requirements.py", "scripts/m7e/make_deploy_archive.py", "scripts/m7e/verify_deploy_archive.py",
         "deploy/requirements-rq2-py314.txt", "tasks/valuation-V.json", "tasks/streams-S.json",
         "scripts/m7e/configs/deploy.TEMPLATE.json", "scripts/m7e/configs/experiment.production.TEMPLATE.json",
         "scripts/m7e/configs/valuation.experimental.TEMPLATE.json", "scripts/m7e/configs/heldout.experimental.TEMPLATE.json",
         "scripts/m7e/configs/stream.experimental.TEMPLATE.json", "scripts/m7e/configs/rehearsal/experiment.json",
         "scripts/m7e/configs/rehearsal/stream.json", "scripts/m7e/configs/rehearsal/valuation.json",
         "scripts/m7e/configs/rehearsal/heldout.json", "scripts/m7e/configs/rehearsal/analysis.json",
         "tests/m7e/m7e_fixtures.py", "tests/m7e/test_m7e_pure.py", "tests/m7e/test_m7e_native.py",
         "tests/m7e/test_m7e_rehearsal.py", "tests/m7e/test_m7e_freeze.py"]
EXTERNAL = {f"{k.lower()}:manifests/{k}_PACKAGE.json": f"manifests/{k}_PACKAGE.json" for k in ("M7A", "M7B", "M7C", "M7D")}
EXTERNAL.update({"pilot:manifests/M7C_PILOT_PACKAGE.json": "manifests/M7C_PILOT_PACKAGE.json",
                 "bundle:manifests/RQ1_BRIDGE_BUNDLE.json": "manifests/RQ1_BRIDGE_BUNDLE.json"})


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
    man = {"schema": "rq2-m7e-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "note": ("Identity of the M7E integration/deployment code. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT "
                    "SCIENTIFIC EVIDENCE. Methodology and configuration values are PROPOSED. Regenerate only by script."),
           **cur, "baseline_commit": "82cf6c6b77933d823d1342c10adacaf369d31a94"}
    OUT.write_bytes((json.dumps(man, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"])}))
