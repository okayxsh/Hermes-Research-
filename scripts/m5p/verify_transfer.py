"""Read-only integrity check of a transferred RQ2 workspace (run FIRST on the university machine, before G0).

Re-hashes: the 61 M0 inputs (manifests/RQ2_INPUT_MANIFEST.json), the M2 library digest and the 50 adopted SKILL.md
files the pilot copies (manifests/M2_SKILL_IMPORT_MANIFEST.json), the M5P package files plus the reused M3/M4A/M4B
modules and the Hermes commit zip (manifests/M5P_PILOT_PACKAGE.json), and the RQ1 modules imported read-only from
../experiment/rq1-protocol-migration. Writes nothing unless an output path is given.
Usage: python -E scripts/m5p/verify_transfer.py [out.json]      exit 0 = everything matches
"""
import hashlib, json, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]


def sha(p: Path) -> str | None:
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load(rel):
    return json.loads((WS / rel).read_text(encoding="utf-8"))


bad, counts = [], {}
m0 = load("manifests/RQ2_INPUT_MANIFEST.json")
for a in m0["artifacts"]:
    if sha(WS / a["workspace_path"]) != a["written_file_sha256"]:
        bad.append(f"M0 input: {a['workspace_path']}")
counts["m0_inputs"] = len(m0["artifacts"])
m2 = load("manifests/M2_SKILL_IMPORT_MANIFEST.json")
lib = WS / m2["library"]["path"] / "skills"
lines = "".join(f"{s.name}\t{sha(s / 'SKILL.md')}\n" for s in sorted(lib.iterdir()) if s.is_dir())
if hashlib.sha256(lines.encode("utf-8")).hexdigest() != m2["library"]["digest"]:
    bad.append("M2 library digest")
for s in m2["skills"]:
    if sha(WS / "results" / "m2" / "run-A-1" / "home" / "skills" / s["slug"] / "SKILL.md") != s["skill_md_sha256"]:
        bad.append(f"M2 adopted home SKILL.md: {s['slug']}")
counts["m2_skills"] = len(m2["skills"])
pk = load("manifests/M5P_PILOT_PACKAGE.json")
for group in ("files_sha256", "reused_unchanged_sha256"):
    for rel, h in pk[group].items():
        if sha(WS / rel) != h:
            bad.append(f"M5P {group}: {rel}")
    counts[group] = len(pk[group])
zp = WS / pk["hermes"]["zip"]
counts["hermes_zip"] = "present" if zp.is_file() else "ABSENT"
if sha(zp) != pk["hermes"]["zip_sha256"]:
    bad.append("Hermes commit zip missing or different (G1-G7 import Hermes from it)")
rq1 = (WS / pk["rq1_repo_relative"]).resolve()
for rel, h in pk["rq1_imported_sha256"].items():
    if sha(rq1 / rel) != h:
        bad.append(f"RQ1 imported module: {rel} (expected under {rq1})")
counts["rq1_imported"] = len(pk["rq1_imported_sha256"])
hr = pk.get("m4b_suite_head_ref_file")
if hr and sha(WS.parent / hr["path_relative"]) != hr["sha256"]:
    bad.append(f"RQ1 worktree HEAD ref file read by the M4B suite (G1): ../{hr['path_relative']}")
if WS.name != "rq2-workspace":
    bad.append("workspace directory must be named rq2-workspace (M4B bridge guard)")
report = {"workspace": str(WS), "checked": counts, "mismatches": bad, "ok": not bad}
if len(sys.argv) > 1:
    out = Path(sys.argv[1]).resolve()
    out.relative_to(WS)
    if out.exists():
        sys.exit(f"REFUSING: {out} exists")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
print(json.dumps(report, indent=1))
sys.exit(0 if not bad else 1)
