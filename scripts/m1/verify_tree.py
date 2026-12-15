"""Verify an on-disk source tree against a git commit, file by file (read-only on the tree).

Usage: python -I verify_tree.py <git-dir-or-repo> <commit> <tree-dir> <report.json>

For every blob in `git ls-tree -r <commit>` the file bytes are hashed as a git blob (SHA-1 of
"blob <len>\\0" + bytes). Reads are sequential and throttled (sleep every 100 files) to keep
I/O pressure low. Files present on disk but absent from the commit are listed as extras.
"""
import hashlib, json, os, subprocess, sys, time
from pathlib import Path

repo, commit, tree_dir, report = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
safe = repo.replace("\\", "/")
out = subprocess.run(["git", "-c", "core.longpaths=true", "-c", f"safe.directory={safe}", "-C", repo,
                      "ls-tree", "-r", "-z", "--full-tree", commit], capture_output=True, check=True).stdout
entries = []
for rec in out.split(b"\0"):
    if not rec:
        continue
    meta, path = rec.split(b"\t", 1)
    mode, typ, oid = meta.decode().split()
    entries.append((mode, typ, oid, path.decode("utf-8")))

def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

ok = missing = mismatch = eol_only = skipped = 0
problems = []
expected_paths = set()
for i, (mode, typ, oid, rel) in enumerate(entries, 1):
    if i % 100 == 0:
        time.sleep(0.05)
    expected_paths.add(rel)
    if typ != "blob" or mode == "120000":           # submodule or symlink: record, don't hash
        skipped += 1
        continue
    p = tree_dir / rel
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        missing += 1; problems.append({"path": rel, "issue": "missing"}); continue
    except OSError as e:
        missing += 1; problems.append({"path": rel, "issue": f"unreadable: {e}"}); continue
    if blob_sha(data) == oid:
        ok += 1
    elif blob_sha(data.replace(b"\r\n", b"\n")) == oid:
        eol_only += 1; problems.append({"path": rel, "issue": "eol-converted (CRLF on disk, LF in git)"})
    else:
        mismatch += 1; problems.append({"path": rel, "issue": "content mismatch", "expected_blob": oid})

extras = []
if tree_dir.exists():
    for dirpath, dirnames, filenames in os.walk(tree_dir):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for fn in filenames:
            rel = Path(dirpath, fn).relative_to(tree_dir).as_posix()
            if rel == ".git":
                continue
            if rel not in expected_paths:
                extras.append(rel)

res = {"commit": commit, "tree_dir": str(tree_dir), "entries": len(entries), "ok": ok, "missing": missing,
       "mismatch": mismatch, "eol_only": eol_only, "skipped_nonblob_or_symlink": skipped,
       "extras": len(extras), "extra_paths": extras[:200], "problems": problems[:500],
       "verdict": "PASS" if (missing == mismatch == eol_only == 0 and not extras) else "FAIL"}
report.parent.mkdir(parents=True, exist_ok=True)
report.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps({k: res[k] for k in ("entries", "ok", "missing", "mismatch", "eol_only", "skipped_nonblob_or_symlink", "extras", "verdict")}))
