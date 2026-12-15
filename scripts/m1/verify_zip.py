"""Verify a GitHub commit zip against `git ls-tree -r <commit>` IN MEMORY (no extraction).

Usage: python -E verify_zip.py <git-repo> <commit> <zip> <report.json>
Each zip member is hashed as a git blob and compared with the commit's blob id. Members differing only
by CRLF line endings (git `eol=crlf` attributes applied by `git archive`) are reported separately.
Paced: short sleep every 200 members.
"""
import hashlib, json, subprocess, sys, time, zipfile
from pathlib import Path

repo, commit, zpath, report = sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4])
safe = repo.replace("\\", "/")
out = subprocess.run(["git", "-c", f"safe.directory={safe}", "-C", repo, "ls-tree", "-r", "-z", "--full-tree", commit],
                     capture_output=True, check=True).stdout
tree = {}
for rec in out.split(b"\0"):
    if rec:
        meta, path = rec.split(b"\t", 1)
        mode, typ, oid = meta.decode().split()
        tree[path.decode("utf-8")] = (mode, typ, oid)

blob = lambda d: hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest()
ok = eol = mismatch = 0
problems, seen = [], set()
with zipfile.ZipFile(zpath) as z:
    for i, info in enumerate(z.infolist(), 1):
        if i % 200 == 0:
            time.sleep(0.02)
        if info.is_dir() or "/" not in info.filename:
            continue
        rel = info.filename.split("/", 1)[1]
        seen.add(rel)
        if rel not in tree:
            problems.append({"path": rel, "issue": "extra (not in commit tree)"}); mismatch += 1; continue
        mode, typ, oid = tree[rel]
        data = z.read(info)
        if mode == "120000":                         # symlink: zip stores target text
            ok += blob(data) == oid
            continue
        if blob(data) == oid:
            ok += 1
        elif blob(data.replace(b"\r\n", b"\n")) == oid:
            eol += 1; problems.append({"path": rel, "issue": "eol-converted (CRLF in zip)"})
        else:
            mismatch += 1; problems.append({"path": rel, "issue": "content mismatch"})
missing = sorted(p for p, (m, t, o) in tree.items() if t == "blob" and p not in seen)
res = {"commit": commit, "zip": zpath, "zip_sha256": hashlib.sha256(Path(zpath).read_bytes()).hexdigest(),
       "tree_blobs": sum(1 for v in tree.values() if v[1] == "blob"), "ok": ok, "eol_only": eol,
       "mismatch_or_extra": mismatch, "missing": len(missing), "missing_paths": missing[:100],
       "problems": problems[:300],
       "verdict": "PASS" if mismatch == 0 and not missing else "FAIL"}
report.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps({k: res[k] for k in ("tree_blobs", "ok", "eol_only", "mismatch_or_extra", "missing", "verdict")}))
