#!/usr/bin/env python3
"""RQ2 read-only preflight for the university WSL machine (also runs, partly, on the laptop).

Never installs, deletes, edits, loads a model, starts a server or sends anything except GET on the RQ2 Ollama endpoint's
/api/version, /api/tags and /api/ps. Port 11434 is refused. It never contacts an RQ1 endpoint and never edits the approvals register.
Writes ONE JSON report with PASS / FAIL / UNVERIFIED per item; exit code 0 = no FAIL, 2 = at least one FAIL.
FAIL means "not ready yet", not "something broke" (for example, an empty approvals register is a FAIL until a human signs).
Usage: python3 tools/preflight_wsl.py --clone . --extracted ~/rq2/rq2-workspace --archive ~/rq2-deploy-3666e4e24796.zip \
         --expect-commit <40-hex> --rq2-endpoint http://127.0.0.1:<PORT> --alfworld-data <dir> --rq2-python ~/rq2-venv/bin/python --out ~/rq2-preflight.json
"""
import argparse, datetime, hashlib, json, os, platform, re, shutil, subprocess, sys, urllib.request
from urllib.parse import urlparse

RECORDED_ARCHIVE_SHA = "48cff5963b5660c5b9ae7edd16420bbf0267f7b8d6c45e8d49c97d540c0ae9e4"
RECORDED_HERMES_ZIP_SHA = "1577fbf33dead6912895e2bdb1b85ea72b11179647be77160de55f98d4678016"
RECORDED_CORPUS_HASH = "7fb4b72df6f197bd097e79ae346e5ad6498efc24ed6aa6b30c63408daf1196ba"
MODEL = "gemma4:12b"
MIN_CTX, TARGET_CTX = 64_000, 65_536
MUTABLE = {"manifests/RQ2_APPROVALS.json"}
KNOWN_EOL_ONLY = {"results/m2/run-A-1/home/skills/.usage.json", "results/m5a/task-pool-analysis.json",
                  "results/m5a/toolcall-gate-tests.log", "results/m5p/design-review-numbers.json"}
POST_ARCHIVE = {".gitignore"}      # extended after the archive was built (publishing hygiene); not code, not read by rq2ctl
AREAS = ("model-identity-and-context", "hermes-source-and-packaging", "thinking-mode", "rq1-safe-isolation")
ITEMS = []


def add(iid, status, detail, **ev):
    ITEMS.append({"id": iid, "status": status, "detail": detail, **({"evidence": ev} if ev else {})})


def run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:  # missing binary, timeout, permission
        return None, "", f"{type(e).__name__}: {e}"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def get_json(base, path):
    assert path in ("/api/version", "/api/tags", "/api/ps")
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def check_repo(a):
    if not a.clone:
        return add("A1.commit", "UNVERIFIED", "no --clone given")
    rc, head, err = run(["git", "-C", a.clone, "rev-parse", "HEAD"])
    if rc != 0:
        return add("A1.commit", "UNVERIFIED", f"not a git checkout or git missing: {err}")
    if not a.expect_commit:
        add("A1.commit", "UNVERIFIED", "HEAD is " + head + "; pass --expect-commit to compare")
    else:
        add("A1.commit", "PASS" if head == a.expect_commit else "FAIL", f"HEAD {head} vs expected {a.expect_commit}")
    rc, out, _ = run(["git", "-C", a.clone, "status", "--porcelain"])
    add("A2.clean_tree", "PASS" if rc == 0 and not out else "FAIL" if rc == 0 else "UNVERIFIED",
        "working tree clean" if rc == 0 and not out else f"{len(out.splitlines())} changed/untracked paths" if rc == 0 else "git status failed")
    rc, out, _ = run(["git", "-C", a.clone, "remote", "get-url", "origin"])
    if rc == 0:
        add("A3.remote_no_credentials", "FAIL" if re.search(r"://[^/@\s]+:[^/@\s]+@|ghp_|github_pat_", out) else "PASS",
            "origin URL checked for embedded credentials (value not printed)")


def check_archive(a):
    if not a.archive or not os.path.isfile(a.archive):
        add("B1.archive_sha", "UNVERIFIED", "archive not found/not given")
    else:
        s = sha256(a.archive)
        want = a.expect_archive_sha or RECORDED_ARCHIVE_SHA
        add("B1.archive_sha", "PASS" if s == want else "FAIL", f"sha256 {s}; expected {want}", size=os.path.getsize(a.archive))
        side = a.archive + ".sha256"
        if os.path.isfile(side):
            txt = open(side, encoding="utf-8").read().split()
            add("B1b.sidecar_sha", "PASS" if txt and txt[0] == s else "FAIL", "matches the .sha256 file next to the archive")
    if not a.extracted:
        return add("B2.extracted_files", "UNVERIFIED", "no --extracted directory given")
    df = os.path.join(a.extracted, "DEPLOY_FILES.json")
    if not os.path.isfile(df):
        return add("B2.extracted_files", "FAIL", "DEPLOY_FILES.json missing in extracted directory")
    files = json.load(open(df, encoding="utf-8"))["files"]
    bad = [r for r, h in files.items() if r not in MUTABLE and (not os.path.isfile(os.path.join(a.extracted, r)) or sha256(os.path.join(a.extracted, r)) != h)]
    add("B2.extracted_files", "PASS" if not bad else "FAIL", f"{len(files)} listed files; {len(bad)} missing or changed", examples=bad[:10])
    hz = os.path.join(a.extracted, ".cache", "hermes-bf0203a7.zip")
    add("B3.hermes_zip", "PASS" if os.path.isfile(hz) and sha256(hz) == RECORDED_HERMES_ZIP_SHA else "FAIL", "Hermes zip sha256 vs recorded 1577fbf3...")
    if a.clone and os.path.isdir(a.clone):
        diff = [r for r, h in files.items() if r not in MUTABLE and r != ".cache/hermes-bf0203a7.zip"
                and (not os.path.isfile(os.path.join(a.clone, r)) or sha256(os.path.join(a.clone, r)) != h)]
        unexpected = [r for r in diff if r not in KNOWN_EOL_ONLY and r not in POST_ARCHIVE]
        add("B4.clone_vs_archive", "PASS" if not unexpected else "FAIL",
            f"{len(diff)} listed files differ in the clone; expected only the 4 known line-ending files and .gitignore; unexpected: {len(unexpected)}",
            known_eol_only_present=sorted(set(diff) & KNOWN_EOL_ONLY), unexpected=unexpected[:10])
    man = os.path.join(a.extracted, "manifests", "RQ2_INPUT_MANIFEST.json")
    if os.path.isfile(man):
        sc = json.load(open(man, encoding="utf-8")).get("skill_corpus", {})
        add("B5.corpus_hash_recorded", "PASS" if sc.get("pool_hash") == RECORDED_CORPUS_HASH else "FAIL", "manifest pool_hash vs recorded 7fb4b72d...")
        pf = os.path.join(a.extracted, sc.get("authoritative_file", ""))
        if os.path.isfile(pf):
            pool = json.load(open(pf, encoding="utf-8"))
            sk = [e.get("skill", {}) for e in pool.get("entries", [])]
            ok = [s for s in sk if "text" in s and "text_sha256" in s and hashlib.sha256(s["text"].encode("utf-8")).hexdigest() == s["text_sha256"]]
            add("B6.skill_text_hashes", "PASS" if len(sk) == 50 and len(ok) == 50 and pool.get("pool_hash") == RECORDED_CORPUS_HASH else "FAIL",
                f"{len(ok)} of {len(sk)} skills: sha256(text) == text_sha256; pool file's own pool_hash equals the recorded value: {pool.get('pool_hash') == RECORDED_CORPUS_HASH} (partial check)")
        add("B7.corpus_hash_recomputed", "UNVERIFIED", "the pool hash is a canonical-JSON hash of PoolSkill.identity(); recomputed by the G0 data-identity check, not here")
    reg = os.path.join(a.extracted, "manifests", "RQ2_APPROVALS.json")
    if os.path.isfile(reg):
        ap = json.load(open(reg, encoding="utf-8")).get("approvals", [])
        have = {x.get("area") for x in ap if isinstance(x, dict) and x.get("approver") and x.get("date") and x.get("decision") and "<" not in str(x.get("decision"))}
        miss = [x for x in AREAS if x not in have]
        add("E1.approvals_register", "PASS" if not miss else "FAIL", f"{len(ap)} entries; missing areas: {miss or 'none'}. Read-only; a human adds entries.")


def check_python(a):
    py = a.rq2_python or shutil.which("python3.14")
    if not py:
        return add("C1.python314", "FAIL" if sys.platform != "win32" else "UNVERIFIED", "python3.14 / --rq2-python not found")
    rc, out, err = run([py, "--version"])
    add("C1.python314", "PASS" if (out or err).startswith("Python 3.14") else "FAIL", out or err)
    if a.rq2_python:
        rc, out, err = run([a.rq2_python, "-c", "import openai,sys;print(openai.__version__)"])
        add("C2.openai_pinned", "PASS" if rc == 0 and out == "2.24.0" else "FAIL", f"openai {out or err} (expected 2.24.0)")
    else:
        add("C2.openai_pinned", "UNVERIFIED", "no --rq2-python venv given; `rq2ctl deps` must print verdict OK after the approved install")
    for tool in ("gcc", "g++", "cmake", "make"):
        add(f"C3.{tool}", "PASS" if shutil.which(tool) else "FAIL" if sys.platform != "win32" else "UNVERIFIED", "needed to build fast-downward-textworld and jericho from source")


def check_machine(a):
    rel = ""
    try:
        rel = open("/proc/version", encoding="utf-8").read()
    except Exception:
        pass
    add("D0.platform", "PASS" if "microsoft" in rel.lower() or sys.platform.startswith("linux") else "UNVERIFIED",
        f"{platform.platform()}; WSL={'yes' if 'microsoft' in rel.lower() else 'no/unknown'}")
    try:
        free = shutil.disk_usage(a.clone or ".").free / 2**30
        add("D1.disk", "PASS" if free >= 10 else "FAIL", f"{free:.1f} GiB free (heuristic minimum 10 GiB for the workspace; the model store needs its own check)")
    except Exception as e:
        add("D1.disk", "UNVERIFIED", str(e))
    rc, out, err = run(["nvidia-smi", "--query-gpu=index,uuid,pci.bus_id,name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"])
    if rc != 0:
        add("D2.gpus", "UNVERIFIED", f"nvidia-smi unavailable: {err[:120]}")
    else:
        g = [[x.strip() for x in l.split(",")] for l in out.splitlines()]
        free_g = [x for x in g if float(x[4]) <= 1024]
        add("D2.gpus", "PASS" if free_g else "FAIL", f"{len(g)} GPUs; {len(free_g)} with <= 1024 MiB in use (candidate RQ2 GPUs; reservation still needs the university's written OK)",
            gpus=[{"index": x[0], "uuid": x[1], "pci_bus": x[2], "name": x[3], "used_mib": x[4], "total_mib": x[5], "util_pct": x[6]} for x in g])
        rc, out, _ = run(["nvidia-smi", "--query-compute-apps=pid,gpu_uuid,used_memory", "--format=csv,noheader,nounits"])
        add("D3.gpu_processes", "PASS" if rc == 0 else "UNVERIFIED", "compute processes per GPU (pid, uuid, MiB); PIDs from other namespaces may be invisible", processes=out.splitlines()[:40])
    rc, out, _ = run(["ps", "-eo", "pid,user,etime,args"])
    ol = [l for l in out.splitlines() if re.search(r"ollama", l, re.I) and "grep" not in l] if rc == 0 else None
    if ol is None:
        add("D4.ollama_processes", "UNVERIFIED", "ps unavailable")
    else:
        envs = {}
        for l in ol:
            pid = l.split()[0]
            try:
                raw = open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
                envs[pid] = [x.decode() for x in raw if x.startswith((b"CUDA_VISIBLE_DEVICES", b"OLLAMA_"))]
            except Exception:
                envs[pid] = "unreadable (not your process)"
        add("D4.ollama_processes", "PASS", f"{len(ol)} ollama-related processes (read-only listing)", processes=ol[:10], env=envs)
    rc, out, _ = run(["ss", "-ltnp"])
    add("D5.listening_ports", "PASS" if rc == 0 else "UNVERIFIED", "listening sockets; RQ1's Ollama port must not be used by RQ2", ollama_like=[l for l in out.splitlines() if "ollama" in l or ":11434" in l][:10] if rc == 0 else [])


def check_ollama(a):
    if not a.rq2_endpoint:
        return add("F0.rq2_endpoint", "UNVERIFIED", "no --rq2-endpoint; start the dedicated RQ2 server first (runbook step 4)")
    u = urlparse(a.rq2_endpoint)
    if u.port in (None, 11434) or u.hostname not in ("127.0.0.1", "localhost", "::1"):
        return add("F0.rq2_endpoint", "FAIL", "endpoint must be a local, explicit, non-11434 port; refused without any request")
    try:
        v = get_json(a.rq2_endpoint, "/api/version")
        add("F1.version", "PASS", f"Ollama {v.get('version')}")
        tags = get_json(a.rq2_endpoint, "/api/tags").get("models", [])
        m = next((x for x in tags if x.get("name") == MODEL or x.get("model") == MODEL), None)
        if not m:
            add("F2.model_present", "FAIL", f"{MODEL} not in the RQ2 model store ({[x.get('name') for x in tags][:6]})")
        else:
            d = str(m.get("digest", "")).replace("sha256:", "")
            add("F2.model_present", "PASS" if re.fullmatch(r"[0-9a-f]{64}", d) else "FAIL", f"{MODEL} digest {d} (the approval must name this full value)", digest=d)
        ps = get_json(a.rq2_endpoint, "/api/ps").get("models", [])
        mm = next((x for x in ps if x.get("name") == MODEL or x.get("model") == MODEL), None)
        if not mm:
            add("F3.served_context", "UNVERIFIED", "model not loaded (no manual load allowed); G2 measures served context, VRAM and CPU offload")
        else:
            cl = mm.get("context_length")
            st = "UNVERIFIED" if cl is None else "PASS" if cl >= MIN_CTX else "FAIL"
            add("F3.served_context", st, f"context_length {cl}; minimum {MIN_CTX}, target {TARGET_CTX}" + ("; below target" if cl and cl < TARGET_CTX else ""))
            add("F4.no_cpu_offload", "PASS" if mm.get("size_vram", 0) >= mm.get("size", 1) else "FAIL", f"size_vram {mm.get('size_vram')} vs size {mm.get('size')}")
    except Exception as e:
        add("F1.version", "FAIL", f"RQ2 endpoint not reachable: {type(e).__name__}")


def check_alfworld(a):
    d = a.alfworld_data or os.environ.get("ALFWORLD_DATA")
    if not d:
        return add("G1.alfworld_data", "UNVERIFIED", "no --alfworld-data / ALFWORLD_DATA")
    add("G1.alfworld_data", "PASS" if os.path.isdir(d) else "FAIL", f"{d} exists={os.path.isdir(d)}; identity and the six pilot tasks are verified by G0")
    add("G2.alfworld_version", "UNVERIFIED", "ALFWorld 0.4.2 on Python 3.14 has never been run; G0 checks the version")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ("clone", "extracted", "archive", "expect_commit", "expect_archive_sha", "rq2_endpoint", "alfworld_data", "rq2_python", "out"):
        ap.add_argument("--" + k.replace("_", "-"), dest=k)
    a = ap.parse_args()
    for fn in (check_repo, check_archive, check_python, check_machine, check_ollama, check_alfworld):
        try:
            fn(a)
        except Exception as e:  # a failing check must not hide the others
            add(fn.__name__, "UNVERIFIED", f"check crashed: {type(e).__name__}: {e}")
    cnt = {s: sum(1 for i in ITEMS if i["status"] == s) for s in ("PASS", "FAIL", "UNVERIFIED")}
    rep = {"schema": "rq2-preflight-v1", "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "read_only": True, "counts": cnt, "items": ITEMS}
    out = a.out or f"rq2-preflight-{datetime.date.today()}.json"
    json.dump(rep, open(out, "w", encoding="utf-8"), indent=1)
    for i in ITEMS:
        print(f"{i['status']:<10} {i['id']:<28} {i['detail'][:110]}")
    print(f"\n{cnt}  report: {out}")
    sys.exit(2 if cnt["FAIL"] else 0)


if __name__ == "__main__":
    main()
