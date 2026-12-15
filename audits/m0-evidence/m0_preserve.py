"""RQ2 M0 preservation: copy selected members out of verified RQ1 archives (read-only on sources).

Writes ONLY inside the new workspace given as argv[2]. Refuses if the workspace already exists.
"""
import hashlib, json, os, re, stat, subprocess, sys, tarfile, unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(sys.argv[1])           # research folder root
W = Path(sys.argv[2])              # new workspace
OUT_JSON = Path(sys.argv[3])       # scratch summary for the report author

ARCH_DIR = ROOT / "experiment/runs download results/rq1-final/03_Experiment_Archives"
COMPLETE = ARCH_DIR / "rq1-complete-experiment-final-20260914.tar.gz"
EVAL360 = ARCH_DIR / "rq1-evaluation-360-final-20260914.tar.gz"
ACQ180 = ROOT / "experiment/runs download results/rq1-archive/rq1-acquisition-180-final-20260914.tar.gz"
COPYPASTE_EVAL = ROOT / "copy paste/rq1-evaluation-360-final-20260914.tar.gz"
RQ1_REPO = ROOT / "experiment/rq1-protocol-migration"
GITDIR = ROOT / "experiment/runpod-preparation-clone/.git/worktrees/rq1-protocol-migration"

def sha256_bytes(b): return hashlib.sha256(b).hexdigest()
def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()
def sidecar(p):
    for cand in (Path(str(p) + ".sha256"),):
        if cand.exists(): return cand.read_text().split()[0].lower()
    return None

if W.exists():
    sys.exit(f"REFUSING: {W} already exists")

# ---------------- 1. archive integrity (before) ----------------
archives = {}
for name, p in [("complete", COMPLETE), ("evaluation360", EVAL360), ("acquisition180", ACQ180), ("evaluation360_copy_paste", COPYPASTE_EVAL)]:
    rec = {"path": str(p.relative_to(ROOT)).replace("\\", "/"), "size": p.stat().st_size, "sha256": sha256_file(p),
           "sidecar_sha256": sidecar(p)}
    mpath = Path(str(p) + ".manifest.json")
    if mpath.exists():
        m = json.loads(mpath.read_text(encoding="utf-8"))
        rec["manifest_path"] = str(mpath.relative_to(ROOT)).replace("\\", "/")
        rec["manifest_sha256"] = sha256_file(mpath)
        rec["manifest_archive_sha256"] = m.get("archive_sha256")
        rec["manifest_member_count"] = m.get("member_count")
    rec["sidecar_match"] = (rec["sidecar_sha256"] == rec["sha256"]) if rec["sidecar_sha256"] else None
    rec["manifest_match"] = (rec.get("manifest_archive_sha256") == rec["sha256"]) if rec.get("manifest_archive_sha256") else None
    archives[name] = rec
assert archives["complete"]["sidecar_match"] and archives["complete"]["manifest_match"], archives["complete"]

cman = json.loads(Path(str(COMPLETE) + ".manifest.json").read_text(encoding="utf-8"))
cmembers = {m["path"]: m for m in cman["members"]}
eman = json.loads(Path(str(EVAL360) + ".manifest.json").read_text(encoding="utf-8"))
emembers = {m["path"]: m for m in eman["members"]}

# ---------------- 2. selection ----------------
C = "rq1-complete-experiment-final/repo/"
SEL = [
 # (member, category, role)
 (C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/final-skill-pool-50.json", "skill_pool", "AUTHORITATIVE raw 50-skill pool (pool_hash 7fb4b72d...)"),
 (C+"results/final/rq1-acquisition-gemma4-12b-ext-181-240/skill_pool.json", "skill_pool", "extension run snapshot (50 skills); declared authority of final pool"),
 (C+"results/final/rq1-acquisition-gemma4-12b/skill_pool.json", "skill_pool", "parent run snapshot after units 1-180 (34 skills)"),
 (C+"artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json", "library_config", "AUTHORITATIVE executed RQ1 libraries (Decision 012, Rule A: 0/6/12/18)"),
 (C+"configs/libraries.yaml", "library_config", "SUPERSEDED pre-amendment library config (Clean-24/Accum-60/Accum-96); conflict evidence only"),
 (C+"artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.csv", "skill_review", "AUTHORITATIVE completed Core review (Rule A)"),
 (C+"artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.md", "skill_review", "Core review package / rubric"),
 (C+"artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.template-c038293983eae11a.csv", "skill_review", "blank template retained by RQ1 (identical bytes to on-disk blank copy)"),
 (C+"artifacts/skill-validation/rq1-acquisition-240/skill-validation-review.csv", "skill_review", "machine pre-screen of all 50 skills"),
 (C+"artifacts/skill-validation/rq1-acquisition-240/skill-validation-review.json", "skill_review", "machine pre-screen of all 50 skills (JSON)"),
 (C+"artifacts/skill-validation/rq1-acquisition-240/skill-validation-instructions.md", "skill_review", "review instructions"),
 (C+"artifacts/task_manifests/frozen/acquisition-b64c383e0f335b90.json", "task_manifest", "frozen acquisition tasks 1-180 (train)"),
 (C+"artifacts/task_manifests/frozen_extension/acquisition-extension-4b9e3c8cda4dd809.json", "task_manifest", "frozen acquisition extension tasks 181-240 (train)"),
 (C+"artifacts/task_manifests/frozen_evaluation/evaluation-amended-b83a2ecacba19992.json", "task_manifest", "frozen RQ1 evaluation task set (30 valid_unseen)"),
 (C+"artifacts/task_manifests/frozen_evaluation/controlled-failures-69e1d7e924db8991.json", "task_manifest", "frozen RQ1 checkpoints/detour failures for the 30 valid_unseen tasks"),
 (C+"artifacts/evaluation-matrix/c052e2cbdaa6/matrix.json", "task_manifest", "RQ1 360-unit evaluation matrix"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/combined-closeout-manifest.json", "provenance", "240-episode acquisition closeout manifest"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/acquisition-yield-240.json", "provenance", "240-episode yield (incl. duplicate rejection count)"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/acquisition-yield-240.md", "provenance", "240-episode yield (human-readable)"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/acquisition-hard-cap-verification.json", "provenance", "240 hard-cap verification"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/pre-evaluation-library-feasibility.md", "provenance", "library feasibility analysis before Decision 012"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-gemma4-12b/closeout-manifest.json", "provenance", "180-episode closeout manifest"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-gemma4-12b/yield-report.json", "provenance", "180-episode yield"),
 (C+"artifacts/acquisition-closeout/rq1-acquisition-gemma4-12b/yield-report.md", "provenance", "180-episode yield (human-readable)"),
 (C+"results/final/rq1-acquisition-gemma4-12b/run_manifest.json", "provenance", "parent acquisition run manifest"),
 (C+"results/final/rq1-acquisition-gemma4-12b/manifests/acquisition.json", "provenance", "parent acquisition manifest"),
 (C+"results/final/rq1-acquisition-gemma4-12b-ext-181-240/run_manifest.json", "provenance", "extension acquisition run manifest"),
 (C+"results/final/rq1-acquisition-gemma4-12b-ext-181-240/manifests/acquisition.json", "provenance", "extension acquisition manifest"),
 (C+"artifacts/evaluation-closeout/rq1-evaluation-360-final/reproducibility/frozen-identities.json", "provenance", "frozen model/retriever/software identities used in RQ1"),
 (C+"artifacts/evaluation-closeout/rq1-evaluation-360-final/reproducibility/git.json", "provenance", "RQ1 evaluation git identity"),
 (C+"artifacts/evaluation-closeout/rq1-evaluation-360-final/reproducibility/environment.txt", "provenance", "RQ1 evaluation environment"),
]
SEL += [(p, "provenance", "frozen protocol/environment record") for p in sorted(cmembers) if p.startswith(C+"artifacts/freezes/") and p.endswith(".json")]
SEL += [(p, "provenance", "approval record") for p in sorted(cmembers) if p.startswith(C+"artifacts/approvals/") and p.endswith(".json")]
SEL += [(p, "provenance", "RQ1 decision record as archived") for p in sorted(cmembers) if p.startswith(C+"docs/decisions/") and p.endswith(".md")]
EXCLUDED_ON_PURPOSE = [p for p in cmembers if "KEY-DO-NOT-SHARE" in p]

for p, _, _ in SEL:
    assert p in cmembers, f"selected member missing from manifest: {p}"

# ---------------- 3. create workspace & copy ----------------
for d in ["inputs", "manifests", "src", "tests", "protocol", "results", "audits", "manuscript"]:
    (W / d).mkdir(parents=True, exist_ok=False)

copied = []
data_cache = {}
with tarfile.open(COMPLETE) as t:
    for member, cat, role in SEL:
        ti = t.getmember(member)
        assert ti.isfile(), member
        data = t.extractfile(ti).read()
        data_cache[member] = data
        actual = sha256_bytes(data)
        exp = cmembers[member]
        dest = W / "inputs" / member
        dest.parent.mkdir(parents=True, exist_ok=True)
        assert not dest.exists()
        with open(dest, "xb") as f:
            f.write(data)
        written = sha256_file(dest)
        os.chmod(dest, stat.S_IREAD)
        copied.append({
            "workspace_path": str(dest.relative_to(W)).replace("\\", "/"),
            "category": cat, "role": role,
            "evidence_class": "historical_rq1_evidence",
            "source_archive": archives["complete"]["path"],
            "source_archive_sha256": archives["complete"]["sha256"],
            "archive_member": member,
            "expected_member_sha256": exp["sha256"], "expected_member_size": exp["size"],
            "extracted_sha256": actual, "written_file_sha256": written, "size": len(data),
            "verified": actual == exp["sha256"] == written and len(data) == exp["size"],
        })

# on-disk RQ1 repo file: valid_seen tasks used by RQ1 feasibility/engineering runs
def git(*a):
    return subprocess.run(["git", "--no-optional-locks", f"--git-dir={GITDIR}", f"--work-tree={RQ1_REPO}", *a],
                          capture_output=True, text=True, check=True).stdout.strip()
head = git("rev-parse", "HEAD")
for rel, role in [("university-gpu/prospective/feasibility-200-candidate.json",
                   "6 valid_seen tasks consumed by RQ1 feasibility-200 and engineering-500 runs (leakage exclusion list)")]:
    src = RQ1_REPO / rel
    data = src.read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    head_blob = git("rev-parse", f"HEAD:{rel}")
    dest = W / "inputs" / f"rq1-repo-{head[:7]}" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "xb") as f:
        f.write(data)
    written = sha256_file(dest)
    os.chmod(dest, stat.S_IREAD)
    copied.append({
        "workspace_path": str(dest.relative_to(W)).replace("\\", "/"), "category": "task_manifest", "role": role,
        "evidence_class": "historical_rq1_evidence",
        "source_repository": str(RQ1_REPO.relative_to(ROOT)).replace("\\", "/"), "source_commit": head,
        "source_path": rel, "git_blob_sha1_head": head_blob, "git_blob_sha1_worktree": blob,
        "extracted_sha256": sha256_bytes(data), "written_file_sha256": written, "size": len(data),
        "verified": blob == head_blob and sha256_bytes(data) == written,
    })

# ---------------- 4. cross-archive & on-disk agreement ----------------
cross = []
def cmp(label, sha_a, sha_b, a, b):
    cross.append({"check": label, "a": a, "a_sha256": sha_a, "b": b, "b_sha256": sha_b, "equal": sha_a == sha_b})
with tarfile.open(ACQ180) as t180:
    n180 = set(t180.getnames())
    for a180, cm in [("rq1-acquisition-180-final-20260914/results/final/rq1-acquisition-gemma4-12b/skill_pool.json", C+"results/final/rq1-acquisition-gemma4-12b/skill_pool.json"),
                     ("rq1-acquisition-180-final-20260914/artifacts/task_manifests/frozen/acquisition-b64c383e0f335b90.json", C+"artifacts/task_manifests/frozen/acquisition-b64c383e0f335b90.json"),
                     ("rq1-acquisition-180-final-20260914/closeout/closeout-manifest.json", C+"artifacts/acquisition-closeout/rq1-acquisition-gemma4-12b/closeout-manifest.json")]:
        if a180 in n180:
            cmp("acquisition180 vs complete", sha256_bytes(t180.extractfile(a180).read()), cmembers[cm]["sha256"], a180, cm)
        else:
            cross.append({"check": "acquisition180 member missing", "a": a180})
E = "rq1-evaluation-360-final/repo/"
for sub in ["artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json", "artifacts/evaluation-matrix/c052e2cbdaa6/matrix.json",
            "artifacts/task_manifests/frozen_evaluation/evaluation-amended-b83a2ecacba19992.json",
            "artifacts/task_manifests/frozen_evaluation/controlled-failures-69e1d7e924db8991.json"]:
    cmp("evaluation360 manifest vs complete manifest", emembers[E+sub]["sha256"], cmembers[C+sub]["sha256"], E+sub, C+sub)
ondisk = {
 "copy paste/libraries-0030f89e76c6bc4c.json": C+"artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json",
 "experiment/university-friday-preparation-20261029/historical-inputs/evaluation-libraries.json": C+"artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json",
 "experiment/rq1-core-review/core-validation-fast.csv": C+"artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.template-c038293983eae11a.csv",
 "experiment/rq1-core-review/core-validation-fast.md": C+"artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.md",
}
for rel, cm in ondisk.items():
    p = ROOT / rel
    cmp("on-disk copy vs archive member", sha256_file(p) if p.exists() else None, cmembers[cm]["sha256"], rel, cm)

# ---------------- 5. skill verification ----------------
J = lambda m: json.loads(data_cache[m].decode("utf-8"))
final = J(C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/final-skill-pool-50.json")
ext = J(C+"results/final/rq1-acquisition-gemma4-12b-ext-181-240/skill_pool.json")
par = J(C+"results/final/rq1-acquisition-gemma4-12b/skill_pool.json")
lib = J(C+"artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json")
entries = final["entries"]
skills = [e["skill"] for e in entries]
def pool_skills(p):
    return p["skills"] if isinstance(p, dict) and "skills" in p else p
ext_sk, par_sk = pool_skills(ext), pool_skills(par)

checks = {}
ids = [s["skill_id"] for s in skills]
checks["entry_count"] = len(entries)
checks["unique_ids"] = len(set(ids))
checks["unique_text_sha256"] = len({s["text_sha256"] for s in skills})
checks["unique_titles"] = len({s["title"] for s in skills})
checks["pool_index_sequence_1_50"] = [e["pool_index"] for e in entries] == list(range(1, 51)) and [s["pool_index"] for s in skills] == list(range(1, 51))
bad = []
for s in skills:
    t_ok = sha256_bytes(s["text"].encode("utf-8")) == s["text_sha256"]
    r_ok = s["provenance"]["response_sha256"] == s["text_sha256"]
    compose_ok = s["text"] == f"TITLE: {s['title']}\nBODY: {s['body']}"
    id_ok = s["skill_id"] == "skill_" + sha256_bytes(f"{s['source_task_id']}\0{s['title']}\0{s['body']}".encode("utf-8"))[:16]
    train_ok = s["source_task_id"].startswith("train:")
    if not (t_ok and r_ok and compose_ok and id_ok and train_ok):
        bad.append({"skill_id": s["skill_id"], "text_hash": t_ok, "response_hash": r_ok, "compose": compose_ok, "id_derivation": id_ok, "train": train_ok})
checks["per_skill_failures"] = bad
checks["family_counts"] = {f: sum(1 for s in skills if s["task_family"] == f) for f in sorted({s["task_family"] for s in skills})}
checks["final_pool_hash"] = final["pool_hash"]
checks["extension_pool_hash"] = ext.get("pool_hash") if isinstance(ext, dict) else None
checks["final_pool_hash_equals_extension_pool_hash"] = checks["final_pool_hash"] == checks["extension_pool_hash"]
checks["final_vs_extension_skill_records_identical"] = [json.dumps(s, sort_keys=True) for s in skills] == [json.dumps(s, sort_keys=True) for s in ext_sk]
checks["parent_34_is_prefix_of_final"] = len(par_sk) == 34 and [json.dumps(s, sort_keys=True) for s in par_sk] == [json.dumps(s, sort_keys=True) for s in skills[:34]]
checks["authority_extension_snapshot_sha_matches"] = final["authority"]["extension_snapshot"]["sha256"] == cmembers[C+"results/final/rq1-acquisition-gemma4-12b-ext-181-240/skill_pool.json"]["sha256"]

# source episode logs referenced by every skill exist in the archive and contain the exact response
by_text = {s["text_sha256"]: s for s in skills}
log_ok = []
with tarfile.open(COMPLETE) as t:
    for e in entries:
        member = "rq1-complete-experiment-final/repo/" + e["source_episode_events_log"]
        present = member in cmembers
        found = False
        if present:
            for line in t.extractfile(member).read().decode("utf-8").splitlines():
                ev = json.loads(line)
                if ev.get("event") == "post_success_learning" and ev["payload"].get("response") == e["skill"]["text"]:
                    found = True
        log_ok.append({"skill_id": e["skill"]["skill_id"], "log_member_in_manifest": present, "response_found_in_log": found})
    checks["source_logs_present"] = sum(r["log_member_in_manifest"] for r in log_ok)
    checks["source_logs_containing_exact_response"] = sum(r["response_found_in_log"] for r in log_ok)

    # 51-TITLE investigation: scan every acquisition episode log for post_success_learning responses
    titles = []
    for m in cmembers:
        if re.search(r"results/final/rq1-acquisition-gemma4-12b(-ext-181-240)?/logs/acquisition/.+/episode/episode-events\.jsonl$", m):
            for line in t.extractfile(m).read().decode("utf-8").splitlines():
                ev = json.loads(line)
                if ev.get("event") == "post_success_learning":
                    r = ev["payload"].get("response", "")
                    if r.strip().startswith("TITLE:"):
                        titles.append({"log": m, "response": r, "sha256": sha256_bytes(r.encode("utf-8"))})
norm = lambda s: " ".join(unicodedata.normalize("NFKC", s).casefold().split())
unmatched = [x for x in titles if x["sha256"] not in by_text]
checks["title_responses_in_logs"] = len(titles)
checks["title_responses_matching_pool"] = len(titles) - len(unmatched)
for u in unmatched:
    u["normalized_equal_to"] = [s["skill_id"] for s in skills if norm(s["text"]) == norm(u["response"])]
checks["unmatched_title_responses"] = unmatched
yield240 = J(C+"artifacts/acquisition-closeout/rq1-acquisition-240-final/acquisition-yield-240.json")
checks["yield240_excerpt"] = {k: yield240[k] for k in yield240 if isinstance(yield240[k], (int, float, str)) or k in ("totals",)}

# libraries: subset & text hashes
lib_checks = {}
conds = lib.get("libraries") or lib.get("conditions") or lib
lib_checks["top_level_keys"] = list(lib.keys()) if isinstance(lib, dict) else None
checks["library_raw_keys"] = lib_checks

# core review CSV
import csv, io
core_rows = list(csv.DictReader(io.StringIO(data_cache[C+"artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.csv"].decode("utf-8-sig"))))
checks["core_review_rows"] = len(core_rows)
checks["core_review_columns"] = list(core_rows[0].keys()) if core_rows else []

# ---------------- 6. archive integrity (after) ----------------
for name, p in [("complete", COMPLETE), ("evaluation360", EVAL360), ("acquisition180", ACQ180), ("evaluation360_copy_paste", COPYPASTE_EVAL)]:
    archives[name]["sha256_after"] = sha256_file(p)
    archives[name]["unchanged"] = archives[name]["sha256_after"] == archives[name]["sha256"]

summary = {
    "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "archives": archives, "copied": copied, "cross_checks": cross, "skill_checks": checks,
    "source_log_checks": log_ok, "excluded_on_purpose": EXCLUDED_ON_PURPOSE, "rq1_repo_head": head,
}
OUT_JSON.write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
print(json.dumps({"copied": len(copied), "all_verified": all(c["verified"] for c in copied),
                  "archives_unchanged": all(a["unchanged"] for a in archives.values()),
                  "cross_all_equal": all(c.get("equal") for c in cross)}, indent=1))
