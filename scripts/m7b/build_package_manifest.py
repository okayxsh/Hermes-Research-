"""Build manifests/M7B_PACKAGE.json: identity of the M7B stream engine (code, tests, scripts, PROPOSED config).
The pilot package (manifests/M5S_PILOT_PACKAGE.json) and the M7A package are separate and unchanged by M7B.
Usage: python -E -B scripts/m7b/build_package_manifest.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "manifests" / "M7B_PACKAGE.json"
FILES = ["src/streams/__init__.py", "src/streams/schedule.py", "src/streams/stream_guard.py", "src/streams/checkpoints.py",
         "src/streams/episodes.py", "src/streams/stream_runner.py", "scripts/m7b/run_tests.py", "scripts/m7b/run_stream.py",
         "scripts/m7b/check_line_endings.py", "scripts/m7b/build_package_manifest.py",
         "scripts/m7b/configs/stream.PROPOSED.json", "tests/m7b/test_m7b_pure.py", "tests/m7b/test_m7b_native.py"]
EXTERNAL = {"m7a:manifests/M7A_PACKAGE.json": "manifests/M7A_PACKAGE.json",
            "hermes:.cache/hermes-bf0203a7.zip": ".cache/hermes-bf0203a7.zip",
            "reference:src/policies/native_reference.py": "src/policies/native_reference.py",
            "m4b:src/m4b/episode_driver.py": "src/m4b/episode_driver.py"}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def current() -> dict:
    files = {rel: sha(WS / rel) for rel in FILES}
    files.update({k: sha(WS / v) for k, v in EXTERNAL.items()})
    return {"files": files, "identity_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


if __name__ == "__main__":
    if OUT.exists() and "--rebuild" not in sys.argv:
        sys.exit(f"REFUSING: {OUT} exists (pass --rebuild)")
    cur = current()
    man = {"schema": "rq2-m7b-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "note": ("Identity of the M7B longitudinal stream engine. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC "
                    "EVIDENCE. Hashes are of working-tree bytes (check with scripts/m7b/check_line_endings.py after any "
                    "transfer). Configuration values are PROPOSED. Regenerate only by script."),
           **cur, "baseline_commit": "79a0b4f37c4b2ee0d66cde8e16c721601983899e",
           "pilot_package_identity_sha256": json.loads((WS / "manifests/M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))["identity_sha256"],
           "m7a_package_identity_sha256": json.loads((WS / "manifests/M7A_PACKAGE.json").read_text(encoding="utf-8"))["identity_sha256"]}
    OUT.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"])}))
