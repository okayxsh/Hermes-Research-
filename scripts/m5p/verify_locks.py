"""Re-hash every workspace file locked by an earlier milestone manifest (read-only).

Collects (workspace-relative path -> sha256) pairs from the M1-M5A lock manifests: any JSON object entry whose key is
an existing workspace file path and whose value is a 64-hex digest, plus {"path"/"file": ..., "sha256": ...} records.
Usage: python -E scripts/m5p/verify_locks.py <out.json>   (exit 0 = all locked files unchanged)"""
import hashlib, json, re, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
MANIFESTS = ["manifests/M1_ENVIRONMENT_LOCK.json", "manifests/M2_SKILL_IMPORT_MANIFEST.json",
             "manifests/M3_CLOCK_AND_POLICY_LOCK.json", "manifests/M4B_DRIVER_CONFIGURATION.json",
             "results/m4a/m4a-summary.json", "results/m4b/m4b-summary.json"]
HEX = re.compile(r"[0-9a-f]{64}")
out = Path(sys.argv[1]).resolve()
out.relative_to(WS)
if out.exists():
    sys.exit(f"REFUSING: {out} exists")


def is_file(rel):
    return isinstance(rel, str) and "/" in rel and not rel.startswith(("http", "$")) and (WS / rel).is_file()


locks = {}


def walk(o, src):
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, str) and HEX.fullmatch(v) and is_file(k):
                locks.setdefault(k, set()).add((v, src))
        p = o.get("path") or o.get("file") or o.get("workspace_path")
        h = o.get("sha256")
        if is_file(p) and isinstance(h, str) and HEX.fullmatch(h):
            locks.setdefault(p, set()).add((h, src))
        for v in o.values():
            walk(v, src)
    elif isinstance(o, list):
        for v in o:
            walk(v, src)


for m in MANIFESTS:
    if (WS / m).is_file():
        walk(json.loads((WS / m).read_text(encoding="utf-8")), m)
rows, bad = {}, []
for rel, entries in sorted(locks.items()):
    now = hashlib.sha256((WS / rel).read_bytes()).hexdigest()
    ok = all(h == now for h, _ in entries)
    rows[rel] = {"ok": ok, "sources": sorted({s for _, s in entries})}
    if not ok:
        bad.append({"path": rel, "now": now, "locked": sorted({h for h, _ in entries})})
rep = {"manifests": MANIFESTS, "locked_files": len(rows), "matching": sum(r["ok"] for r in rows.values()),
       "mismatches": bad, "files": rows}
out.write_text(json.dumps(rep, indent=1), encoding="utf-8")
print(json.dumps({"locked_files": rep["locked_files"], "matching": rep["matching"], "mismatches": bad}, indent=1))
sys.exit(0 if not bad else 1)
