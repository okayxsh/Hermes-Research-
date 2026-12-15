"""Build manifests/M7A_PACKAGE.json: identity of the M7A library-state engine (code, tests, runner, PROPOSED config).
The pilot package (manifests/M5S_PILOT_PACKAGE.json) is separate and unchanged by M7A.
Usage: python -E -B scripts/m7a/build_package_manifest.py [--rebuild]"""
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "manifests" / "M7A_PACKAGE.json"
FILES = ["src/corpus/state_manifest.py", "src/corpus/library_state.py", "src/corpus/condition_builder.py",
         "src/corpus/blanked.py", "src/workload/virtual_clock.py", "scripts/m7a/run_tests.py",
         "scripts/m7a/build_package_manifest.py", "scripts/m7a/configs/library-state.PROPOSED.json",
         "tests/m7a/test_m7a_pure.py", "tests/m7a/test_m7a_native.py"]
EXTERNAL = {"hermes:.cache/hermes-bf0203a7.zip": ".cache/hermes-bf0203a7.zip",
            "corpus:manifests/M2_SKILL_IMPORT_MANIFEST.json": "manifests/M2_SKILL_IMPORT_MANIFEST.json"}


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
    pilot = json.loads((WS / "manifests" / "M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
    man = {"schema": "rq2-m7a-package-v1", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "note": ("Identity of the M7A library-state engine. Hashes are of working-tree bytes (verify after any transfer: "
                    "core.autocrlf can change line endings). Configuration values are PROPOSED. Regenerate only by script."),
           **cur, "pilot_package_unchanged": {"manifest": "manifests/M5S_PILOT_PACKAGE.json",
                                              "identity_sha256": pilot["identity_sha256"]},
           "baseline_commit": "7a61c092f20a3a00beb9cd5a64ed1403e1717f50"}
    OUT.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"identity_sha256": cur["identity_sha256"], "files": len(cur["files"])}))
