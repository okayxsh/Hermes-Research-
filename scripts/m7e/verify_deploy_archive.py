"""Verify an RQ2 deployment archive by extracting it into a FRESH isolated directory and checking it there (M7E).

  1. archive sha256 == the .sha256 sidecar (transferred out of band)
  2. every zip entry is a plain relative path under rq2-workspace/ (no absolute paths, no '..', no links)
  3. extraction (throttled) -> every file's sha256 == DEPLOY_FILES.json; no file outside the list
  4. inside the extracted tree: `rq2ctl verify --deployed` (M7A..M7E identities, pilot identity, Hermes zip, Python, RQ1
     bundle import probe served from THIS tree's 22 bundled files)
  5. optional --smoke: the M7E pure test module inside the extracted tree (CPU only)
The extracted tree's parent has no sibling RQ1 repository, so any hidden dependency on it fails here.
A local round trip proves byte integrity and self-containment only; it does NOT prove Linux compatibility.
Usage: python -E -B scripts/m7e/verify_deploy_archive.py <archive.zip> <runtime/... fresh dir> [--smoke]"""
import hashlib, json, subprocess, sys, time, zipfile
from pathlib import Path, PurePosixPath

WS = Path(__file__).resolve().parents[2]


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(archive: Path, dest: Path, smoke: bool) -> dict:
    res, errs = {"archive": archive.name}, []
    side = archive.with_name(archive.name + ".sha256")
    want = side.read_text(encoding="utf-8").split()[0] if side.exists() else None
    res["archive_sha256"] = got = sha(archive)
    if want != got:
        errs.append("archive sha256 differs from its .sha256 sidecar")
    dest = dest.resolve()
    if dest.exists():
        raise SystemExit(f"REFUSING: {dest} exists (use a fresh directory)")
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        bad = [n for n in names if n.startswith("/") or ".." in PurePosixPath(n).parts or not n.startswith("rq2-workspace/")
               or (z.getinfo(n).external_attr >> 16) & 0o170000 == 0o120000]
        if bad:
            errs.append(f"unsafe archive entries: {bad[:5]}")
            return {**res, "errors": errs}
        for i, n in enumerate(names):
            z.extract(n, dest)
            if i % 10 == 9:
                time.sleep(0.25)                               # laptop: throttled small-file I/O
    root = dest / "rq2-workspace"
    man = json.loads((root / "DEPLOY_FILES.json").read_text(encoding="utf-8"))
    mism = [f for f, h in man["files"].items() if not (root / f).is_file() or sha(root / f) != h]
    extra = [n[len("rq2-workspace/"):] for n in names if n != "rq2-workspace/DEPLOY_FILES.json"
             and n[len("rq2-workspace/"):] not in man["files"]]
    res.update({"files": len(man["files"]), "hash_mismatches": mism[:10], "unlisted_entries": extra[:10]})
    errs += ["extracted files differ from DEPLOY_FILES.json"] if mism else []
    errs += ["archive holds unlisted entries"] if extra else []
    v = subprocess.run([sys.executable, "-E", "-B", str(root / "scripts/m7e/rq2ctl.py"), "verify", "--deployed"],
                       cwd=str(root), capture_output=True, text=True)
    try:
        res["deployed_verify"] = json.loads(v.stdout)
    except ValueError:
        res["deployed_verify"] = {"stdout": v.stdout[-800:], "stderr": v.stderr[-800:]}
    if v.returncode != 0:
        errs.append("rq2ctl verify --deployed failed inside the extracted tree")
    if smoke:
        s = subprocess.run([sys.executable, "-E", "-B", str(root / "scripts/m7e/run_tests.py"),
                            str(root / "results/m7e/deployed-smoke"), "test_m7e_pure"], cwd=str(root), capture_output=True,
                           text=True)
        res["smoke"] = {"returncode": s.returncode, "tail": s.stdout[-600:] + s.stderr[-300:]}
        if s.returncode != 0 or '"was_successful": true' not in s.stdout:
            errs.append("CPU smoke tests failed inside the extracted tree")
    res["errors"] = errs
    res["verdict"] = "PASS" if not errs else "FAIL"
    res["scope"] = "byte integrity + self-containment on this laptop; Linux compatibility NOT proven"
    return res


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(a) != 2:
        sys.exit(__doc__)
    dest = (WS / a[1]).resolve()
    dest.relative_to((WS / "runtime").resolve())
    r = main(Path(a[0]).resolve(), dest, "--smoke" in sys.argv)
    print(json.dumps(r, indent=1, default=str))
    sys.exit(0 if r["verdict"] == "PASS" else 2)
