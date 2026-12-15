"""M1 isolation check (low impact): proves RQ1 and M0 artifacts were not changed.

Usage: python -E isolation_check.py <research-root> <m0-baseline-dir> <since-iso-local> <out.json>
- Content hashes ONLY for the 61 M0 inputs (vs manifests/RQ2_INPUT_MANIFEST.json) and the 4 RQ1 archives.
- RQ1 git: compare current refs/HEAD/status with the M0 after-git.txt record (read-only git, no locks).
- Rest of the research folder: METADATA ONLY (path + size + mtime, no reads) vs the M0 path list, and any
  file outside rq2-workspace with an mtime newer than <since>.
"""
import hashlib, json, os, stat, subprocess, sys, time
from datetime import datetime
from pathlib import Path

root, m0dir, since, out = Path(sys.argv[1]), Path(sys.argv[2]), datetime.fromisoformat(sys.argv[3]).timestamp(), Path(sys.argv[4])
ws = root / "rq2-workspace"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


res = {}
man = json.loads((ws / "manifests" / "RQ2_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
bad = []
for a in man["artifacts"]:
    p = ws / a["workspace_path"]
    ro = not (os.stat(p).st_mode & stat.S_IWRITE)
    if sha(p) != a["written_file_sha256"] or not ro:
        bad.append({"path": a["workspace_path"], "hash_ok": sha(p) == a["written_file_sha256"], "read_only": ro})
res["m0_inputs"] = {"checked": len(man["artifacts"]), "problems": bad, "ok": not bad}

arch = []
for name, a in man["source_archives"].items():
    p = root / a["path"]
    arch.append({"name": name, "expected": a["sha256"], "actual": sha(p), "ok": sha(p) == a["sha256"]})
    time.sleep(0.2)
res["archives"] = {"items": arch, "ok": all(x["ok"] for x in arch)}

G = root / "experiment/runpod-preparation-clone/.git"
safe = str(G).replace("\\", "/")
def git(*args, wt=None, gd=G):
    cmd = ["git", "--no-optional-locks", "-c", f"safe.directory={safe}", "-c", f"safe.directory={str(gd).replace(chr(92), '/')}",
           f"--git-dir={gd}"] + ([f"--work-tree={wt}"] if wt else []) + list(args)
    if wt:
        cmd[5:5] = ["-c", f"safe.directory={str(wt).replace(chr(92), '/')}"]
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
wtg = G / "worktrees" / "rq1-protocol-migration"
now_git = [
    f"worktree HEAD: {(wtg / 'HEAD').read_text().strip()}",
    git("rev-parse", "HEAD", wt=root / "experiment/rq1-protocol-migration", gd=wtg),
    str(len([l for l in git("status", "--porcelain", wt=root / "experiment/rq1-protocol-migration", gd=wtg).splitlines() if l])),
    "clone HEAD:",
    git("rev-parse", "--abbrev-ref", "HEAD", wt=root / "experiment/runpod-preparation-clone"),
    git("rev-parse", "HEAD"),
]
status_clone = git("status", "--porcelain", wt=root / "experiment/runpod-preparation-clone")
refs = git("for-each-ref", "--format=%(refname) %(objectname)")
current = "\n".join(now_git + ([status_clone] if status_clone else []) + [refs])
baseline = (m0dir / "after-git.txt").read_text(encoding="utf-8").strip()
norm = lambda s: [l.strip() for l in s.splitlines() if l.strip()]
res["rq1_git"] = {"identical_to_m0_record": norm(current) == norm(baseline),
                  "current_lines": norm(current), "m0_lines": norm(baseline),
                  "only_in_current": [l for l in norm(current) if l not in norm(baseline)],
                  "only_in_m0": [l for l in norm(baseline) if l not in norm(current)]}

base_paths = set()
for line in (m0dir / "after-sha256.txt").read_text(encoding="utf-8").splitlines():
    # sha256sum format: "<hash>  <path>" (text) or "<hash> *<path>" (binary mode, used on Windows)
    if len(line) > 66 and line[64] == " ":
        base_paths.add(line[66:].replace("\\", "/") if line[65] in " *" else line[65:].replace("\\", "/"))
now_paths, newer = set(), []
for dp, dns, fns in os.walk(root):
    if Path(dp).resolve() == ws.resolve():
        dns[:] = []
        continue
    dns[:] = [d for d in dns if (Path(dp) / d).resolve() != ws.resolve()]
    for fn in fns:
        p = Path(dp) / fn
        rel = "./" + p.relative_to(root).as_posix()
        now_paths.add(rel)
        try:
            if p.stat().st_mtime > since:
                newer.append(rel)
        except OSError:
            pass
res["outside_workspace"] = {
    "m0_baseline_files": len(base_paths), "current_files": len(now_paths),
    "added": sorted(now_paths - base_paths)[:50], "removed": sorted(base_paths - now_paths)[:50],
    "modified_since": sorted(newer)[:50],
}
res["outside_workspace"]["ok"] = not (res["outside_workspace"]["added"] or res["outside_workspace"]["removed"]
                                      or res["outside_workspace"]["modified_since"])
res["real_user_hermes_dir_exists"] = (Path(os.environ.get("USERPROFILE", "")) / ".hermes").exists()
res["verdict"] = "PASS" if all(res[k]["ok"] for k in ("m0_inputs", "archives", "outside_workspace")) and res["rq1_git"]["identical_to_m0_record"] else "CHECK"
out.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps({"verdict": res["verdict"], "m0_inputs_ok": res["m0_inputs"]["ok"], "archives_ok": res["archives"]["ok"],
                  "rq1_git_identical": res["rq1_git"]["identical_to_m0_record"],
                  "outside": {k: res["outside_workspace"][k] for k in ("m0_baseline_files", "current_files", "added", "removed", "modified_since")},
                  "real_user_hermes_dir_exists": res["real_user_hermes_dir_exists"]}))
