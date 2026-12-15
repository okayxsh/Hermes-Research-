"""Read-only deployment check: which identity-hashed files contain CRLF (or no LF) in their CURRENT bytes?
Package identities (pilot, M7A, M7B) hash working-tree bytes, so a Windows->Linux transfer that rewrites line endings
breaks them. Run on BOTH machines and compare. Writes nothing. Usage: python -E -B scripts/m7b/check_line_endings.py"""
import json, subprocess
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
RQ1 = WS.parent / "experiment" / "rq1-protocol-migration"


def byte_preserved(rel: str) -> bool:
    """True when this repository's .gitattributes marks the file -text (bytes stored and checked out unchanged)."""
    r = subprocess.run(["git", "-C", str(WS), "check-attr", "text", "--", rel], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip().endswith(": unset")


out = {}
for man in ("manifests/M5S_PILOT_PACKAGE.json", "manifests/M7A_PACKAGE.json", "manifests/M7B_PACKAGE.json"):
    p = WS / man
    if not p.exists():
        out[man] = "absent"
        continue
    files = json.loads(p.read_text(encoding="utf-8"))["files"]
    rows = {}
    for key in files:
        kind, _, rel = key.partition(":") if ":" in key else ("rq2", "", key)
        path = (RQ1 / rel) if kind == "rq1" else (WS / (rel if kind != "rq2" else key))
        if path.suffix == ".zip" or not path.is_file():
            continue
        b = path.read_bytes()
        if b"\r\n" in b:
            if kind == "rq1":
                rows[key] = "CRLF in the RQ1 working copy (outside this repo): AT RISK unless transferred byte-exact"
            elif byte_preserved(str(path.relative_to(WS)).replace("\\", "/")):
                rows[key] = "CRLF, but -text in .gitattributes: bytes preserved by git on every platform"
            else:
                rows[key] = "CRLF and normalised by git: AT RISK"
    risky = {k: v for k, v in rows.items() if "AT RISK" in v}
    out[man] = {"files": len(files), "crlf_files": rows,
                "verdict": "OK" if not risky else f"AT RISK: {len(risky)} file(s) change under a Linux LF checkout or transfer"}
print(json.dumps(out, indent=1))
