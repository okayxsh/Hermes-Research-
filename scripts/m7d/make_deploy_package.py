"""Build the RQ2 deployment package for the university machine (M7E input). Writes ONLY into the given output dir.

Contents: rq2.bundle (git bundle of the committed HEAD: byte-exact, -text paths preserved; no working-tree files),
hermes-bf0203a7.zip (copied, sha-verified against the pilot identity), DEPLOY_MANIFEST.json (commit, file hashes,
verification commands). Refuses if the code paths have uncommitted changes. --dry-run writes the manifest only
(no bundle, no zip copy). Usage: python -E -B scripts/m7d/make_deploy_package.py <out-dir under runtime/> [--dry-run]
On the target (Linux):  git clone rq2.bundle rq2-workspace && cp hermes-bf0203a7.zip rq2-workspace/.cache/ &&
                        sh rq2-workspace/scripts/m7d/rq2.sh verify
"""
import hashlib, json, shutil, subprocess, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
ZIP = WS / ".cache" / "hermes-bf0203a7.zip"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def git(*a):
    return subprocess.run(["git", "-C", str(WS), *a], capture_output=True, text=True)


def main():
    out = Path(sys.argv[1]).resolve()
    out.relative_to((WS / "runtime").resolve())
    dry = "--dry-run" in sys.argv
    if out.exists():
        sys.exit(f"REFUSING: {out} exists")
    dirty = git("status", "--porcelain", "--", "src", "scripts", "bundles", "manifests", "tests", ".gitattributes").stdout.strip()
    if dirty and not dry:
        sys.exit("REFUSING: uncommitted changes in code paths; commit first (deploy only committed code)")
    sys.path.insert(0, str(WS / "src"))
    from pilot import code_identity as CI
    man_pilot = CI.load_manifest(WS)
    zip_sha = sha(ZIP)
    if man_pilot["files"].get("hermes:" + CI.HERMES_ZIP) != zip_sha:
        sys.exit("REFUSING: the Hermes zip does not match the pilot identity")
    head = git("rev-parse", "HEAD").stdout.strip()
    out.mkdir(parents=True)
    files = {}
    if not dry:
        b = out / "rq2.bundle"
        r = git("bundle", "create", str(b), "HEAD")
        if r.returncode != 0:
            sys.exit(f"git bundle failed: {r.stderr[-300:]}")
        if git("bundle", "verify", str(b)).returncode != 0:
            sys.exit("git bundle verify failed")
        shutil.copyfile(ZIP, out / ZIP.name)
        if sha(out / ZIP.name) != zip_sha:
            sys.exit("copied zip hash differs")
        files = {"rq2.bundle": sha(b), ZIP.name: zip_sha}
    manifest = {"schema": "rq2-deploy-package-v1", "commit": head, "dry_run": dry, "uncommitted_code": bool(dirty),
                "files": files, "hermes_zip_sha256": zip_sha,
                "pilot_identity_sha256": man_pilot["identity_sha256"],
                "packages": {p: sha(WS / "manifests" / p) for p in ("M7A_PACKAGE.json", "M7B_PACKAGE.json", "M7C_PACKAGE.json",
                                                                   "M7D_PACKAGE.json", "M7C_PILOT_PACKAGE.json",
                                                                   "RQ1_BRIDGE_BUNDLE.json") if (WS / "manifests" / p).exists()},
                "on_target": ["git clone rq2.bundle rq2-workspace", "mkdir -p rq2-workspace/.cache",
                              "cp hermes-bf0203a7.zip rq2-workspace/.cache/", "cd rq2-workspace",
                              "sha256sum .cache/hermes-bf0203a7.zip  # must equal hermes_zip_sha256",
                              "sh scripts/m7d/rq2.sh verify   # identities + byte-exact RQ1 bundle import probe",
                              "sh scripts/m7d/rq2.sh deps"],
                "not_included": ["runtime/ (disposable)", ".deps/ (rebuild for the target platform from `rq2ctl deps`)",
                                 "ALFWorld data (already on the target; identity verified by preflight)", "model weights"]}
    (out / "DEPLOY_MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"out": str(out.relative_to(WS)), "commit": head, "dry_run": dry, "files": list(files)}))


if __name__ == "__main__":
    main()
