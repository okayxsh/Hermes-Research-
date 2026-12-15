"""Build the portable RQ2 deployment archive (M7E). Deterministic: the same file bytes always give the same archive.

Contents (allow-list; everything else is excluded):
  code + verification      src/ scripts/ tests/ bundles/ (byte-exact 22-file RQ1 bundle) manifests/ deploy/
  documents                protocol/ docs/ library/ archive/ README.md .gitattributes .gitignore
  authorised inputs        tasks/ (V task file, S pool file) and ONLY the M0-copied RQ1 inputs the code reads
  required results         results/m5a/ (pools), results/m2/run-A-1/home/ (clean adopted library), results/m5p design numbers
  Hermes source            .cache/hermes-bf0203a7.zip (sha-verified against the pilot identity by `rq2ctl verify`)
Excluded: credentials and personal configuration, model weights, Hermes homes, virtual environments and .deps/, runtime/,
bulk results, audits/manuscript, every other RQ1 artefact (approvals, rater/validation data, RQ1 results, decisions), and
any held-out (valid_unseen) task file (H task files are built on the target only after A9 preparation).
Inside the archive: DEPLOY_FILES.json (every file's sha256). Next to it: <archive>.sha256 and <archive>.json (sidecar
with the source git state; kept OUT of the archive so the archive hash depends on file bytes only).
Byte identity vs semantic equivalence (release hardening): the archive carries WORKING-TREE bytes. The sidecar records,
for every archived tracked file, whether those bytes are IDENTICAL to the committed blob (git hash-object --no-filters
== the HEAD blob id), differ ONLY by line endings (git's own text=auto/eol normalisation reproduces the blob), or
differ in content (a refusal). Four historical result files are line-ending-only: they were written with CRLF on
Windows before the first checkpoint commit, git stored LF blobs, and the CRLF bytes are the ones the recorded evidence
hashes (docs/RQ2_RELEASE_RISKS.md R6). They are preserved unchanged, so "byte-identical to the commit" is claimed only
for the files listed as such.
Usage: python -E -B scripts/m7e/make_deploy_archive.py <runtime/deploy/...> [--dry-run]"""
import hashlib, json, re, subprocess, sys, time, zipfile
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
PREFIXES = ("src/", "scripts/", "tests/", "bundles/", "manifests/", "deploy/", "protocol/", "docs/", "library/", "archive/",
            "tasks/", "results/m5a/", "results/m2/run-A-1/home/")
SINGLE = {"README.md", ".gitattributes", ".gitignore", "results/README.md", "results/m5p/design-review-numbers.json",
          "inputs/rq1-repo-275ae94/university-gpu/prospective/feasibility-200-candidate.json"}
RQ1_INPUTS = ("acquisition-closeout/rq1-acquisition-240-final/final-skill-pool-50.json",
              "evaluation-libraries/libraries-0030f89e76c6bc4c.json",
              "task_manifests/frozen/acquisition-b64c383e0f335b90.json",
              "task_manifests/frozen_extension/acquisition-extension-4b9e3c8cda4dd809.json",
              "freezes/acquisition-environment-freeze.json")
SINGLE |= {f"inputs/rq1-complete-experiment-final/repo/artifacts/{r}" for r in RQ1_INPUTS}
DENY = re.compile(r"(^|/)(\.env|.*\.pem|.*\.key|.*token.*|.*secret.*|.*credential.*|__pycache__|.*\.pyc|.*\.gguf|"
                  r".*\.safetensors|heldout-H.*\.json|.*valid_unseen.*)$", re.I)
HERMES_ZIP = ".cache/hermes-bf0203a7.zip"
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def candidates() -> list:
    run = lambda *a: subprocess.run(["git", "-C", str(WS), *a], capture_output=True, text=True, check=True).stdout.splitlines()  # noqa: E731
    files = set(run("ls-files")) | set(run("ls-files", "--others", "--exclude-standard"))
    keep = sorted(f for f in files if (f.startswith(PREFIXES) or f in SINGLE) and not DENY.search(f) and (WS / f).is_file())
    return keep


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def commit_identity(files: list) -> dict:
    """Archived working-tree bytes vs the HEAD blobs: byte-identical, line-endings-only, content differs, untracked."""
    git = lambda *a, inp=None: subprocess.run(["git", "-C", str(WS), *a], input=inp, capture_output=True, text=True,  # noqa: E731
                                              check=True).stdout
    blob = {}
    for line in git("ls-tree", "-r", "-z", "HEAD").split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        blob[path] = meta.split()[2]
    tracked = [f for f in files if f in blob]
    raw = git("hash-object", "--no-filters", "--stdin-paths", inp="\n".join(tracked) + "\n").split()
    diff = [f for f, r in zip(tracked, raw) if r != blob[f]]
    norm = git("hash-object", "--stdin-paths", inp="\n".join(diff) + "\n").split() if diff else []
    eol_only = sorted(f for f, n in zip(diff, norm) if n == blob[f])
    return {"tracked_files": len(tracked), "byte_identical_to_commit": len(tracked) - len(diff),
            "line_endings_only": eol_only, "content_differs": sorted(set(diff) - set(eol_only)),
            "untracked_in_archive": sorted(f for f in files if f not in blob)}


def build(out_dir: Path, dry=False) -> dict:
    files = candidates()
    missing_inputs = sorted(s for s in SINGLE if not (WS / s).is_file())
    hashes = {}
    for i, f in enumerate(files):
        hashes[f] = sha(WS / f)
        if i % 50 == 49:
            time.sleep(0.2)                                   # laptop: throttled small-file I/O
    hashes[HERMES_ZIP] = sha(WS / HERMES_ZIP)
    deploy_files = {"schema": "rq2-deploy-files-v1",
                    "designation": "deployment package; contains no scientific results",
                    "policy": "allow-list in scripts/m7e/make_deploy_archive.py (credentials, weights, homes, venvs, bulk "
                              "results, unauthorised RQ1 evidence and held-out task files excluded)",
                    "files": dict(sorted(hashes.items()))}
    df_bytes = (json.dumps(deploy_files, indent=1, sort_keys=True) + "\n").encode("utf-8")
    ident = hashlib.sha256(df_bytes).hexdigest()
    head = subprocess.run(["git", "-C", str(WS), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--untracked-files=all", "--", *PREFIXES],
                           capture_output=True, text=True).stdout.splitlines()
    ci = commit_identity(files)
    committed = not dirty and not ci["content_differs"] and not ci["untracked_in_archive"]
    side = {"schema": "rq2-deploy-archive-v2", "deploy_files_sha256": ident, "files": len(hashes),
            "source_git_head": head, "uncommitted_paths_in_scope": len(dirty), "commit_identity": ci,
            "state": ((f"built from a clean checkout of {head[:12]}: {ci['byte_identical_to_commit']} of "
                       f"{ci['tracked_files']} archived tracked files are byte-identical to their committed blobs; "
                       f"{len(ci['line_endings_only'])} differ from their blobs ONLY in line endings (the archive keeps "
                       "the original working-copy bytes; semantically equivalent, NOT byte-identical); "
                       f"{HERMES_ZIP} is git-ignored and verified by the pilot identity")
                      if committed else
                      "PRE-COMMIT CANDIDATE or content differs from the commit: not a committed release "
                      "(rebuild from a clean committed tree; identical file bytes give the identical archive)"),
            "missing_required_inputs": missing_inputs}
    if dry:
        return {**side, "dry_run": True, "sample": files[:10]}
    if missing_inputs:
        raise SystemExit(f"REFUSING: required inputs missing: {missing_inputs}")
    out_dir = out_dir.resolve()
    out_dir.relative_to((WS / "runtime").resolve())
    out_dir.mkdir(parents=True, exist_ok=True)
    zp = out_dir / f"rq2-deploy-{ident[:12]}.zip"
    if zp.exists():
        raise SystemExit(f"REFUSING: {zp} exists")
    with zipfile.ZipFile(zp, "w") as z:
        def add(name, data=None, path=None, mode=0o644, compress=zipfile.ZIP_DEFLATED):
            zi = zipfile.ZipInfo(f"rq2-workspace/{name}", FIXED_TIME)
            zi.external_attr = (0o100000 | mode) << 16
            zi.compress_type = compress
            if path is not None:
                with open(path, "rb") as src, z.open(zi, "w") as dst:
                    for b in iter(lambda: src.read(1 << 20), b""):
                        dst.write(b)
            else:
                z.writestr(zi, data)
        add("DEPLOY_FILES.json", df_bytes)
        for i, f in enumerate(files):
            add(f, path=WS / f, mode=0o755 if f.endswith(".sh") else 0o644)
            if i % 50 == 49:
                time.sleep(0.2)
        add(HERMES_ZIP, path=WS / HERMES_ZIP, compress=zipfile.ZIP_STORED)
    asha = sha(zp)
    (out_dir / (zp.name + ".sha256")).write_text(f"{asha}  {zp.name}\n", encoding="utf-8", newline="\n")
    side.update({"archive": zp.name, "archive_sha256": asha, "archive_bytes": zp.stat().st_size})
    (out_dir / (zp.name + ".json")).write_text(json.dumps(side, indent=1) + "\n", encoding="utf-8", newline="\n")
    return side


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(json.dumps(build(WS / sys.argv[1], dry="--dry-run" in sys.argv), indent=1))
