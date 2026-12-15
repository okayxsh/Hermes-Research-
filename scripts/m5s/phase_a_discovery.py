"""RQ2 university Phase A: READ-ONLY environment discovery (M5S). Prints one JSON report to stdout; writes NOTHING.

It is NOT part of the pilot: it never imports the pilot, never calls G0, never contacts any Ollama server (no HTTP at all;
outbound sockets are blocked inside this process), never loads a model, starts/stops a server, installs, copies or
edits anything, and never touches the approvals register.

What it reads (Linux): /etc/os-release, /proc (comm, status, net/tcp*, and - only where readable - fd links and a
WHITELISTED subset of environ), systemd unit files for ollama, Ollama model-store MANIFESTS (small JSON; blobs are
only stat()-ed unless --hash-model-blob is given), ALFWorld directory entries (stat only; valid_unseen is checked for
existence only, governance A9), and the RQ2 workspace's own JSON task lists.
Subprocesses (fixed allow-list, minimal environment): nvidia-smi queries; git --version; git -C <dir> rev-parse HEAD;
<python> -I -B -c <package-version snippet>; and, ONLY with --ollama-client-version and only if nothing listens on
127.0.0.1:9, `ollama --version` with OLLAMA_HOST=127.0.0.1:9 so the CLI cannot reach any real server.
Never printed: full command lines (only the executable name and a known subcommand), environment variables outside the
whitelist, file contents other than model manifests' layer lists.

Usage (as the pilot user, low priority):
  nice -n 19 python3 -I -B scripts/m5s/phase_a_discovery.py --rq2-workspace <ws> [--models-dir DIR ...]
      [--model gemma4:12b] [--alfworld-data DIR] [--hermes-src DIR] [--python EXE ...] [--candidate-dir DIR ...]
      [--ollama-client-version] [--hash-model-blob]  > ~/rq2-phase-a-<date>.json
"""
import argparse, hashlib, json, os, platform, re, shutil, socket, subprocess, sys, time

SCHEMA = "rq2-phase-a-discovery-v1"
ENV_WHITELIST = ("OLLAMA_HOST", "OLLAMA_MODELS", "OLLAMA_CONTEXT_LENGTH", "OLLAMA_NUM_PARALLEL", "OLLAMA_KEEP_ALIVE",
                 "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_FLASH_ATTENTION", "CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER")
PACKAGES = ("openai", "httpx", "PyYAML", "ruamel.yaml", "snowballstemmer", "alfworld", "textworld", "hermes-agent")
KNOWN_DIGESTS = {   # from RQ1 records; user-reported 2026-10-30, NOT verified (inputs/rq1-repo-275ae94/.../feasibility-200-candidate.json)
    "6114515d63c17436a7c0417d82820ac65ad643e2806c5a3c89cb62846436ed0b": "RQ1 prospective (university, user-reported)",
    "4eb23ef187e2c5462566d6a1d3bbbc2f1346d0b4327cbb66d58fffbcc9b2b05c": "RQ1 historical (RQ1 evaluation)"}
GPU_QUERY = "--query-gpu=index,uuid,pci.bus_id,name,memory.total,memory.used,utilization.gpu,compute_mode"
APP_QUERY = "--query-compute-apps=pid,gpu_uuid,used_memory,process_name"
SUBCOMMANDS = ("serve", "runner")
SNIPPET = ("import sys, json\ntry:\n import importlib.metadata as md\nexcept Exception:\n md = None\n"
           "o = {'version': sys.version.split()[0], 'executable': sys.executable, 'packages': {}}\n"
           f"for n in {list(PACKAGES)!r}:\n try:\n  o['packages'][n] = md.version(n)\n except Exception:\n  o['packages'][n] = None\n"
           "print(json.dumps(o))")
NET_ATTEMPTS = []


def block_network():
    def blocked(*a, **k):
        NET_ATTEMPTS.append(repr(a[1:2] if len(a) > 1 else a)[:100])
        raise OSError("Phase A discovery: network is blocked")
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked


class Ctx:
    """Injectable roots and runner (tests use a fake tree and a fake runner)."""
    def __init__(self, proc="/proc", etc="/etc", runner=None, home=None):
        self.proc, self.etc, self.home = proc, etc, home or os.path.expanduser("~")
        self.runner = runner or real_runner
        self.calls = []


def real_runner(argv, env, timeout=30):
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, p.stdout, p.stderr


def allowed(argv) -> bool:
    exe = os.path.basename(argv[0]) if argv else ""
    if exe == "nvidia-smi":
        return argv[1:] in ([GPU_QUERY, "--format=csv,noheader,nounits"], [APP_QUERY, "--format=csv,noheader,nounits"])
    if exe == "git":
        return argv[1:] == ["--version"] or (len(argv) == 5 and argv[1] == "-C" and argv[3:] == ["rev-parse", "HEAD"])
    if exe == "ollama":
        return argv[1:] == ["--version"]
    if re.match(r"^python[0-9.]*(\.exe)?$", exe, re.I):
        return argv[1:] == ["-I", "-B", "-c", SNIPPET]
    return False


def run(ctx, argv, extra_env=None):
    if not allowed(argv):
        raise PermissionError(f"command not on the Phase A allow-list: {argv[:2]}")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C", "LC_ALL": "C"}
    env.update(extra_env or {})
    ctx.calls.append({"argv0": os.path.basename(argv[0]), "args": argv[1:3], "env_keys": sorted(env)})
    try:
        return ctx.runner(argv, env)
    except (OSError, subprocess.SubprocessError) as e:
        return None, "", f"{type(e).__name__}: {e}"


def _read(path, binary=False, limit=1 << 20):
    try:
        with open(path, "rb") as f:
            b = f.read(limit)
        return b if binary else b.decode("utf-8", "replace")
    except OSError:
        return None


def _sha(path, chunk=1 << 20):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(chunk), b""):
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


# ------------------------------------------------------------------ identity
def identity(ctx, args):
    osr = _read(os.path.join(ctx.etc, "os-release")) or ""
    pretty = next((l.split("=", 1)[1].strip().strip('"') for l in osr.splitlines() if l.startswith("PRETTY_NAME=")), None)
    ver = _read(os.path.join(ctx.proc, "version")) or ""
    mem = next((l.split()[1] for l in (_read(os.path.join(ctx.proc, "meminfo")) or "").splitlines()
                if l.startswith("MemTotal:")), None)
    try:
        import getpass
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = None
    rc, out, _ = run(ctx, ["git", "--version"])
    return {"hostname": socket.gethostname(), "user": user, "uid": getattr(os, "getuid", lambda: None)(),
            "os_pretty_name": pretty, "kernel": platform.release(), "wsl": "microsoft" in ver.lower(),
            "cpu_count": os.cpu_count(), "mem_total_kib": int(mem) if mem and mem.isdigit() else None,
            "git_version": out.strip() if rc == 0 else None,
            "scheduler_commands_present": {c: bool(shutil.which(c)) for c in ("sbatch", "squeue", "qsub", "srun")},
            "slurm_job_env_present": any(k.startswith("SLURM_JOB") for k in os.environ),
            "disk_free_gib": {d: round(shutil.disk_usage(d).free / 2 ** 30, 1) for d in (args.candidate_dir or [ctx.home])
                              if os.path.isdir(d)}}


def pythons(ctx, args):
    cands = list(args.python or [])
    for n in ("python3", "python3.14", "python3.13", "python3.12", "python3.11", "python3.10"):
        w = shutil.which(n)
        if w and w not in cands:
            cands.append(w)
    out = []
    for exe in cands[:8]:
        try:
            rc, so, se = run(ctx, [exe, "-I", "-B", "-c", SNIPPET])
        except PermissionError as e:
            out.append({"interpreter": exe, "error": str(e)})
            continue
        try:
            out.append({"interpreter": exe, **json.loads(so.strip().splitlines()[-1])})
        except Exception:  # noqa: BLE001
            out.append({"interpreter": exe, "error": (se or "")[-200:]})
    return out


# ------------------------------------------------------------------ processes / ports
def _uid_name(uid):
    try:
        import pwd
        return pwd.getpwuid(int(uid)).pw_name
    except Exception:  # noqa: BLE001
        return None


def proc_info(ctx, pid):
    base = os.path.join(ctx.proc, str(pid))
    comm = (_read(os.path.join(base, "comm")) or "").strip() or None
    status = _read(os.path.join(base, "status")) or ""
    uid = next((l.split()[1] for l in status.splitlines() if l.startswith("Uid:")), None)
    ppid = next((l.split()[1] for l in status.splitlines() if l.startswith("PPid:")), None)
    raw = _read(os.path.join(base, "cmdline"), binary=True)
    argv = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a] if raw else []
    env_raw = _read(os.path.join(base, "environ"), binary=True)
    env = None
    if env_raw is not None:
        env = {}
        for e in env_raw.split(b"\0"):
            k, _, v = e.partition(b"=")
            k = k.decode("utf-8", "replace")
            if k in ENV_WHITELIST:
                env[k] = v.decode("utf-8", "replace")
    return {"pid": int(pid), "ppid": int(ppid) if ppid and ppid.isdigit() else None, "comm": comm, "uid": uid,
            "user": _uid_name(uid) if uid else None,
            "executable": os.path.basename(argv[0]) if argv else None,
            "subcommand": argv[1] if len(argv) > 1 and argv[1] in SUBCOMMANDS else None,
            "environ_whitelisted": env, "environ_readable": env is not None}


def pids(ctx):
    try:
        return sorted(int(d) for d in os.listdir(ctx.proc) if d.isdigit())
    except OSError:
        return []


def _addr(hexaddr):
    ip, port = hexaddr.rsplit(":", 1)
    if len(ip) == 8:
        a = ".".join(str(int(ip[i:i + 2], 16)) for i in (6, 4, 2, 0))
    else:
        words = [ip[i:i + 8] for i in range(0, 32, 8)]
        b = b"".join(bytes.fromhex(w)[::-1] for w in words)
        a = socket.inet_ntop(socket.AF_INET6, b) if hasattr(socket, "inet_ntop") else b.hex()
    return a, int(port, 16)


def listening(ctx):
    out = []
    for fn in ("tcp", "tcp6"):
        for line in (_read(os.path.join(ctx.proc, "net", fn)) or "").splitlines()[1:]:
            f = line.split()
            if len(f) > 9 and f[3] == "0A":
                a, p = _addr(f[1])
                out.append({"proto": fn, "address": a, "port": p, "inode": f[9]})
    return out


def fd_inodes(ctx, pid):
    d, found = os.path.join(ctx.proc, str(pid), "fd"), set()
    try:
        for n in os.listdir(d):
            try:
                link = os.readlink(os.path.join(d, n))
            except OSError:
                continue
            if link.startswith("socket:["):
                found.add(link[8:-1])
    except OSError:
        return None
    return found


def ollama_processes(ctx):
    procs = [proc_info(ctx, p) for p in pids(ctx)]
    olla = [p for p in procs if "ollama" in ((p["comm"] or "") + (p["executable"] or "")).lower()]
    socks = listening(ctx)
    for p in olla:
        inodes = fd_inodes(ctx, p["pid"])
        p["fd_readable"] = inodes is not None
        p["listening_ports"] = sorted({s["port"] for s in socks if inodes and s["inode"] in inodes})
    for s in socks:
        owner = next((p for p in olla if s["port"] in p.get("listening_ports", [])), None)
        s["owner_pid"] = owner["pid"] if owner else None
        s["note"] = ("Ollama default port: treat as RQ1/shared unless the supervisor confirms otherwise; NEVER use for RQ2"
                     if s["port"] == 11434 else ("owned by an Ollama process" if owner else None))
    return olla, socks, procs


def systemd_units(ctx):
    out = []
    for d in ("systemd/system", "../lib/systemd/system", "../usr/lib/systemd/system"):
        base = os.path.normpath(os.path.join(ctx.etc, d))
        for fn in ("ollama.service",):
            files = [os.path.join(base, fn)]
            dd = os.path.join(base, fn + ".d")
            if os.path.isdir(dd):
                files += [os.path.join(dd, x) for x in sorted(os.listdir(dd)) if x.endswith(".conf")]
            for f in files:
                txt = _read(f)
                if txt is None:
                    continue
                env, user = {}, None
                for l in txt.splitlines():
                    l = l.strip()
                    if l.startswith("User="):
                        user = l[5:]
                    if l.startswith("Environment="):
                        for kv in re.findall(r'"([^"]+)"|(\S+)', l[12:]):
                            k, _, v = (kv[0] or kv[1]).partition("=")
                            if k in ENV_WHITELIST:
                                env[k] = v
                out.append({"file": f, "user": user, "environment_whitelisted": env})
    return out


# ------------------------------------------------------------------ GPUs
def _csv(text):
    return [[c.strip() for c in l.split(",")] for l in (text or "").splitlines() if l.strip()]


def gpus(ctx, procs):
    rc, out, err = run(ctx, ["nvidia-smi", GPU_QUERY, "--format=csv,noheader,nounits"])
    if rc != 0:
        return {"available": False, "error": (err or "")[-300:]}
    keys = ("index", "uuid", "pci_bus_id", "name", "memory_total_mib", "memory_used_mib", "utilization_pct", "compute_mode")
    devs = [dict(zip(keys, r)) for r in _csv(out) if len(r) >= len(keys)]
    rc2, out2, err2 = run(ctx, ["nvidia-smi", APP_QUERY, "--format=csv,noheader,nounits"])
    by_pid = {p["pid"]: p for p in procs}
    apps = []
    for r in _csv(out2) if rc2 == 0 else []:
        if len(r) < 3:
            continue
        pid = int(r[0]) if r[0].isdigit() else None
        p = by_pid.get(pid)
        apps.append({"pid": pid, "gpu_uuid": r[1], "used_memory_mib": r[2],
                     "process_name": os.path.basename(r[3]) if len(r) > 3 else None,
                     "visible_in_this_pid_namespace": p is not None,
                     "user": p["user"] if p else None, "comm": p["comm"] if p else None})
    for d in devs:
        mine = [a for a in apps if a["gpu_uuid"] == d["uuid"]]
        used = int(d["memory_used_mib"]) if d["memory_used_mib"].isdigit() else None
        d["compute_processes"] = len(mine)
        d["appears_idle"] = (not mine) and used is not None and used < 1024
        d["note"] = "appears idle - NOT a reservation; ask the supervisor/scheduler" if d["appears_idle"] else None
    return {"available": True, "devices": devs, "compute_apps": apps,
            "apps_query_ok": rc2 == 0, "apps_error": None if rc2 == 0 else (err2 or "")[-300:],
            "pid_visibility": ("all listed PIDs visible" if apps and all(a["visible_in_this_pid_namespace"] for a in apps)
                               else "no compute processes listed" if not apps
                               else "some PIDs not visible (PID namespace or permissions): placement_mode 'process' may be impossible")}


# ------------------------------------------------------------------ model stores
def store_candidates(ctx, args, olla, units):
    c = list(args.models_dir or [])
    for p in olla:
        v = (p.get("environ_whitelisted") or {}).get("OLLAMA_MODELS")
        if v:
            c.append(v)
    for u in units:
        v = u["environment_whitelisted"].get("OLLAMA_MODELS")
        if v:
            c.append(v)
    c += [os.path.join(ctx.home, ".ollama", "models"), "/usr/share/ollama/.ollama/models", "/var/lib/ollama/.ollama/models"]
    seen, out = set(), []
    for d in c:
        n = os.path.normpath(d)
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def scan_store(store, model, hash_blob=False, max_files=500):
    res = {"path": store, "exists": os.path.isdir(store), "manifests": [], "truncated": False}
    mroot = os.path.join(store, "manifests")
    if not os.path.isdir(mroot):
        return res
    n = 0
    for dp, dns, fns in os.walk(mroot):
        if dp[len(mroot):].count(os.sep) >= 5:
            dns[:] = []
        for fn in sorted(fns):
            n += 1
            if n > max_files:
                res["truncated"] = True
                return res
            f = os.path.join(dp, fn)
            rel = os.path.relpath(f, mroot).replace(os.sep, "/")
            parts = rel.split("/")
            name = (("/".join(parts[1:-1]) if parts[0] == "registry.ollama.ai" else "/".join(parts[:-1])) + ":" + parts[-1])
            short = name[len("library/"):] if name.startswith("library/") else name
            raw = _read(f, binary=True, limit=1 << 20)
            entry = {"name": short, "manifest_relpath": rel, "manifest_bytes": len(raw) if raw else None,
                     "manifest_sha256": hashlib.sha256(raw).hexdigest() if raw else None, "layers": []}
            try:
                doc = json.loads(raw)
                for L in [doc.get("config") or {}] + list(doc.get("layers") or []):
                    dg = str(L.get("digest") or "")
                    blob = os.path.join(store, "blobs", dg.replace(":", "-"))
                    st = os.stat(blob) if os.path.exists(blob) else None
                    lay = {"mediaType": L.get("mediaType"), "digest": dg, "size": L.get("size"),
                           "blob_present": st is not None, "blob_size_matches": bool(st) and st.st_size == L.get("size")}
                    if hash_blob and short == model and str(L.get("mediaType", "")).endswith("image.model") and st:
                        lay["blob_sha256_recomputed"] = _sha(blob)
                        lay["blob_hash_matches_digest"] = dg == "sha256:" + str(lay["blob_sha256_recomputed"])
                    entry["layers"].append(lay)
            except Exception as e:  # noqa: BLE001
                entry["parse_error"] = type(e).__name__
            hexes = [entry["manifest_sha256"]] + [l["digest"].split(":")[-1] for l in entry["layers"]]
            entry["matches_rq1_records"] = {KNOWN_DIGESTS[h]: ("manifest" if h == entry["manifest_sha256"] else "layer")
                                            for h in hexes if h in KNOWN_DIGESTS}
            entry["is_target_model"] = short == model
            res["manifests"].append(entry)
    return res


# ------------------------------------------------------------------ ALFWorld / Hermes / workspace
def task_path(root, tid):
    split, rest = tid.split(":", 1)
    return os.path.join(root, "json_2.1.1", split, *rest.split("/"))


def alfworld(args, ws):
    roots = [r for r in (args.alfworld_data, os.environ.get("ALFWORLD_DATA"),
                         os.path.expanduser("~/.cache/alfworld")) if r]
    out = {"candidates": []}
    pools, pilot = {}, []
    if ws:
        doc = _json(os.path.join(ws, "results", "m5a", "task-pool-analysis.json")) or {}
        pools = {k: v.get("task_ids", []) for k, v in (doc.get("pools") or {}).items() if k in ("skill_value",)}
        pilot = (_json(os.path.join(ws, "scripts", "pilot", "configs", "university-pilot.TEMPLATE.json")) or {}).get("pilot_tasks", [])
    for r in roots:
        j = os.path.join(r, "json_2.1.1")
        c = {"root": r, "json_2.1.1_exists": os.path.isdir(j), "splits": {}}
        for s in ("train", "valid_seen"):
            p = os.path.join(j, s)
            try:
                c["splits"][s] = {"exists": True, "entries": len(os.listdir(p))}
            except OSError:
                c["splits"][s] = {"exists": False}
        c["splits"]["valid_unseen"] = {"exists": os.path.isdir(os.path.join(j, "valid_unseen")),
                                       "note": "existence only; contents not listed (A9 governance)"}
        if c["json_2.1.1_exists"]:
            for label, ids in (("pilot_P", pilot), ("value_V", pools.get("skill_value", []))):
                miss = [t for t in ids if not os.path.isfile(os.path.join(task_path(r, t), "game.tw-pddl"))]
                c[label] = {"tasks": len(ids), "game_files_present": len(ids) - len(miss), "missing_first": miss[:10]}
        out["candidates"].append(c)
    out["data_identity"] = "not computed here: G0 recomputes the pilot index identity (expected 41e62268...40e4)"
    return out


def _json(p):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def hermes(ctx, args, ws):
    out = {}
    if args.hermes_src:
        rc, so, _ = run(ctx, ["git", "-C", args.hermes_src, "rev-parse", "HEAD"])
        py = _read(os.path.join(args.hermes_src, "pyproject.toml")) or ""
        m = re.search(r'^version\s*=\s*"([^"]+)"', py, re.M)
        out["source"] = {"path": args.hermes_src, "head": so.strip() if rc == 0 else None,
                         "pyproject_version": m.group(1) if m else None,
                         "expected_commit": "bf0203a794a07aac3ff764972ab9087baa4e4f4e"}
    if ws:
        z = os.path.join(ws, ".cache", "hermes-bf0203a7.zip")
        man = _json(os.path.join(ws, "manifests", "M5S_PILOT_PACKAGE.json")) or {}
        exp = (man.get("files") or {}).get("hermes:.cache/hermes-bf0203a7.zip")
        got = _sha(z) if os.path.isfile(z) else None
        out["rq2_zip"] = {"present": got is not None, "sha256": got, "expected": exp, "matches": bool(got) and got == exp}
    return out


def ollama_client(ctx, args, socks):
    if not args.ollama_client_version:
        return {"skipped": "not requested (--ollama-client-version)"}
    if any(s["port"] == 9 for s in socks):
        return {"skipped": "something listens on port 9; refusing to run the CLI"}
    if not shutil.which("ollama"):
        return {"present": False}
    rc, so, se = run(ctx, [shutil.which("ollama"), "--version"], {"OLLAMA_HOST": "127.0.0.1:9"})
    txt = (so + "\n" + se)
    m = re.search(r"client version is\s+(\S+)", txt) or re.search(r"version is\s+(\S+)", txt)
    return {"present": True, "client_version": m.group(1) if m else None, "raw_tail": txt.strip()[-160:]}


def discover(args, ctx):
    t0 = time.time()
    ws = args.rq2_workspace
    olla, socks, procs = ollama_processes(ctx)
    units = systemd_units(ctx)
    stores = [scan_store(s, args.model, args.hash_model_blob) for s in store_candidates(ctx, args, olla, units)]
    target = [dict(m, store=s["path"]) for s in stores for m in s["manifests"] if m["is_target_model"]]
    return {"schema": SCHEMA, "data_class": "read-only environment facts (Phase A); no approval, no inference",
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "identity": identity(ctx, args), "pythons": pythons(ctx, args),
            "gpus": gpus(ctx, procs), "ollama_processes": olla, "listening_tcp": socks, "ollama_systemd_units": units,
            "model_stores": stores,
            "target_model": {"name": args.model, "found": [{"store": t["store"], "manifest_sha256": t["manifest_sha256"],
                                                           "matches_rq1_records": t["matches_rq1_records"],
                                                           "model_layer_digests": [l["digest"] for l in t["layers"]
                                                                                   if str(l.get("mediaType", "")).endswith("image.model")],
                                                           "all_blobs_present": all(l["blob_present"] for l in t["layers"])}
                                                          for t in target],
                             "note": ("manifest_sha256 is expected to equal the 'digest' that an Ollama server using this "
                                      "store lists for the model; confirm in Phase B before G0")},
            "alfworld": alfworld(args, ws), "hermes": hermes(ctx, args, ws), "ollama_client": ollama_client(ctx, args, socks),
            "subprocess_calls": ctx.calls, "network_attempts": NET_ATTEMPTS, "files_written": 0,
            "seconds": round(time.time() - t0, 2)}


def parser():
    ap = argparse.ArgumentParser(description="RQ2 Phase A read-only discovery (prints JSON to stdout)")
    ap.add_argument("--rq2-workspace")
    ap.add_argument("--models-dir", action="append")
    ap.add_argument("--model", default="gemma4:12b")
    ap.add_argument("--alfworld-data")
    ap.add_argument("--hermes-src")
    ap.add_argument("--python", action="append")
    ap.add_argument("--candidate-dir", action="append")
    ap.add_argument("--ollama-client-version", action="store_true")
    ap.add_argument("--hash-model-blob", action="store_true")
    return ap


def main(argv=None):
    block_network()
    args = parser().parse_args(argv)
    print(json.dumps(discover(args, Ctx()), indent=1, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
