"""M5S tests for the read-only Phase A discovery utility (fake /proc, fake model store, fake nvidia-smi; no network)."""
import hashlib, json, os, tempfile, unittest
from pathlib import Path

import phase_a_discovery as D

WS = Path(os.environ["RQ2_WS"])
RESULTS = []
GA, GB = "GPU-11111111-2222-3333-4444-555555555555", "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SECRETS = ("hf_SECRETVALUE", "--secret-flag", "s3cr3t-password")


def check(tid, desc, ok, detail=None):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail})
    return ok


def build_tree(root: Path, listen_port9=False):
    proc, etc, store = root / "proc", root / "etc", root / "store"
    for pid, comm, uid, argv, env in (
            (1234, "ollama", "1001", [b"/usr/local/bin/ollama", b"serve", b"--secret-flag=s3cr3t-password"],
             [b"OLLAMA_HOST=127.0.0.1:11434", b"OLLAMA_MODELS=" + str(store).encode(), b"HF_TOKEN=hf_SECRETVALUE"]),
            (2222, "python3", "1002", [b"/usr/bin/python3", b"run_rq1.py", b"--token", b"hf_SECRETVALUE"], [b"PATH=/usr/bin"])):
        d = proc / str(pid)
        d.mkdir(parents=True)
        (d / "comm").write_text(comm + "\n")
        (d / "status").write_text(f"Name:\t{comm}\nPPid:\t1\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        (d / "cmdline").write_bytes(b"\0".join(argv) + b"\0")
        (d / "environ").write_bytes(b"\0".join(env) + b"\0")
    (proc / "net").mkdir()
    hdr = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    rows = ["   0: 0100007F:2CAA 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 5555 1\n",
            "   1: 0100007F:2D50 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 6666 1\n"]
    if listen_port9:
        rows.append("   2: 0100007F:0009 00000000:0000 0A 00000000:00000000 00:00000000 00000000  0        0 7777 1\n")
    (proc / "net" / "tcp").write_text(hdr + "".join(rows))
    (proc / "version").write_text("Linux version 5.15.0-generic\n")
    (proc / "meminfo").write_text("MemTotal:       65536000 kB\n")
    etc.mkdir()
    (etc / "os-release").write_text('PRETTY_NAME="Ubuntu 22.04.4 LTS"\n')
    weights = b"fake-gguf-weights"
    wd = hashlib.sha256(weights).hexdigest()
    (store / "blobs").mkdir(parents=True)
    (store / "blobs" / f"sha256-{wd}").write_bytes(weights)
    man = {"schemaVersion": 2, "config": {"mediaType": "application/vnd.docker.container.image.v1+json",
                                          "digest": "sha256:" + "c" * 64, "size": 99},
           "layers": [{"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + wd, "size": len(weights)}]}
    mp = store / "manifests" / "registry.ollama.ai" / "library" / "gemma4" / "12b"
    mp.parent.mkdir(parents=True)
    raw = json.dumps(man).encode()
    mp.write_bytes(raw)
    return proc, etc, store, hashlib.sha256(raw).hexdigest(), wd


def fake_runner(calls):
    def run(argv, env, timeout=30):
        calls.append((list(argv), dict(env)))
        exe = os.path.basename(argv[0])
        if exe == "nvidia-smi" and argv[1] == D.GPU_QUERY:
            return 0, f"0, {GA}, 00000000:01:00.0, NVIDIA RTX A6000, 49140, 9300, 40, Default\n" \
                      f"1, {GB}, 00000000:41:00.0, NVIDIA RTX A6000, 49140, 3, 0, Default\n", ""
        if exe == "nvidia-smi":
            return 0, f"2222, {GA}, 9000, /usr/bin/python3\n99999, {GA}, 200, /opt/hidden/bin/worker\n", ""
        if exe == "git":
            return 0, "git version 2.43.0\n", ""
        if exe.startswith("python"):
            return 0, json.dumps({"version": "3.11.9", "executable": argv[0], "packages": {"openai": None, "alfworld": "0.4.2"}}), ""
        if exe == "ollama":
            return 0, "", "Warning: could not connect to a running Ollama instance\nWarning: client version is 0.12.3\n"
        return 1, "", "unexpected"
    return run


def snapshot_tree(root: Path):
    return sorted((p.relative_to(root).as_posix(), p.stat().st_size) for p in root.rglob("*"))


class Discovery(unittest.TestCase):
    def _run(self, root, *extra, listen9=False):
        proc, etc, store, man_sha, wd = build_tree(root, listen9)
        calls = []
        ctx = D.Ctx(proc=str(proc), etc=str(etc), runner=fake_runner(calls), home=str(root / "home"))
        args = D.parser().parse_args(["--models-dir", str(store), "--python", "python3", "--rq2-workspace", str(WS)] + list(extra))
        before = snapshot_tree(root)
        rep = D.discover(args, ctx)
        txt = json.dumps(rep, default=str)
        return rep, txt, calls, man_sha, wd, before == snapshot_tree(root)

    def test_d01_manifest_digest(self):
        with tempfile.TemporaryDirectory() as d:
            rep, txt, calls, man_sha, wd, unchanged = self._run(Path(d), "--hash-model-blob")
        t = rep["target_model"]["found"]
        layer = [l for s in rep["model_stores"] for m in s["manifests"] for l in m["layers"] if l["digest"].endswith(wd)]
        ok = (len(t) == 1 and t[0]["manifest_sha256"] == man_sha and t[0]["all_blobs_present"] is False   # config blob absent
              and layer and layer[0]["blob_present"] and layer[0]["blob_size_matches"] and layer[0]["blob_hash_matches_digest"]
              and t[0]["matches_rq1_records"] == {})
        self.assertTrue(check("D01", "the target model's manifest SHA-256 is computed from the store without any server; blob "
                                     "presence/size are stat-checked and the weights hash only on request", ok, t))

    def test_d02_no_secrets_or_full_argv(self):
        with tempfile.TemporaryDirectory() as d:
            rep, txt, *_ = self._run(Path(d))
        leaked = [s for s in SECRETS if s in txt]
        olla = rep["ollama_processes"]
        ok = (not leaked and "run_rq1.py" not in txt and len(olla) == 1 and olla[0]["subcommand"] == "serve"
              and olla[0]["executable"] == "ollama" and set(olla[0]["environ_whitelisted"]) == {"OLLAMA_HOST", "OLLAMA_MODELS"})
        self.assertTrue(check("D02", "no secrets, non-whitelisted environment or full command lines are reported", ok,
                              {"leaked": leaked, "ollama": olla}))

    def test_d03_allow_list(self):
        ctx = D.Ctx(runner=fake_runner([]))
        bad = [["curl", "http://127.0.0.1:11434/api/tags"], ["ollama", "list"], ["ollama", "run", "gemma4:12b"],
               ["ollama", "ps"], ["ollama", "show", "gemma4:12b"], ["ollama", "serve"], ["nvidia-smi", "-r"],
               ["nvidia-smi", "--gpu-reset"], ["git", "-C", "/x", "status"], ["git", "fetch"],
               ["python3", "-c", "import os; os.remove('x')"], ["sh", "-c", "ls"]]
        refused = []
        for argv in bad:
            try:
                D.run(ctx, argv)
            except PermissionError:
                refused.append(argv[0] + " " + argv[1])
        ok = len(refused) == len(bad) and not ctx.calls
        self.assertTrue(check("D03", "every command outside the fixed read-only allow-list is refused before execution", ok, refused))

    def test_d04_no_model_calls_no_writes(self):
        with tempfile.TemporaryDirectory() as d:
            rep, txt, calls, *_, unchanged = self._run(Path(d))
        exes = sorted({os.path.basename(a[0]).lower().replace(".exe", "") for a, _ in calls})
        src = (WS / "scripts/m5s/phase_a_discovery.py").read_text(encoding="utf-8")
        code = src.split('"""', 2)[2]                                   # executable part (module docstring excluded)
        banned = [p for p in ("urlopen", "http.client", "import requests", "/api/", "chat/completions", "run_gate",
                              "import pilot", "from pilot", "RQ2_APPROVALS", ".write(", "write_text", "write_bytes",
                              "os.remove", "shutil.copy", "rmtree", "mkdir") if p in code]
        ok = (unchanged and rep["files_written"] == 0 and rep["network_attempts"] == [] and "ollama" not in exes
              and set(exes) <= {"nvidia-smi", "git", "python3"} and not banned
              and rep["ollama_client"].get("skipped", "").startswith("not requested")
              and code.index("block_network()") < code.index("parse_args(argv)"))
        self.assertTrue(check("D04", "discovery makes no model/HTTP calls, never runs ollama unless asked, writes nothing, "
                                     "blocks sockets before doing anything, and has no G0/approval/write code", ok,
                              {"executables": exes, "banned_tokens": banned, "tree_unchanged": unchanged}))

    def test_d05_annotations(self):
        with tempfile.TemporaryDirectory() as d:
            rep, *_ = self._run(Path(d))
        p11434 = [s for s in rep["listening_tcp"] if s["port"] == 11434]
        devs = {g["uuid"]: g for g in rep["gpus"]["devices"]}
        ok = (p11434 and "NEVER use for RQ2" in p11434[0]["note"] and devs[GB]["appears_idle"] and "NOT a reservation" in devs[GB]["note"]
              and not devs[GA]["appears_idle"] and "not visible" in rep["gpus"]["pid_visibility"]
              and next(a for a in rep["gpus"]["compute_apps"] if a["pid"] == 2222)["comm"] == "python3"
              and rep["identity"]["os_pretty_name"].startswith("Ubuntu"))
        self.assertTrue(check("D05", "port 11434 is flagged as never-RQ2; an idle GPU is reported as NOT a reservation; hidden "
                                     "PIDs are reported (process-mode placement may be impossible)", ok,
                              {"11434": p11434, "gpus": rep["gpus"]}))

    def test_d06_client_version_guard(self):
        orig = D.shutil.which
        D.shutil.which = lambda n: "/usr/bin/ollama" if n == "ollama" else None
        try:
            with tempfile.TemporaryDirectory() as d:
                rep, _, calls, *_ = self._run(Path(d), "--ollama-client-version")
            with tempfile.TemporaryDirectory() as d:
                rep9, _, calls9, *_ = self._run(Path(d), "--ollama-client-version", listen9=True)
        finally:
            D.shutil.which = orig
        oc = [(a, e) for a, e in calls if os.path.basename(a[0]) == "ollama"]
        ok = (len(oc) == 1 and oc[0][0][1:] == ["--version"] and oc[0][1].get("OLLAMA_HOST") == "127.0.0.1:9"
              and rep["ollama_client"]["client_version"] == "0.12.3"
              and "port 9" in rep9["ollama_client"].get("skipped", "")
              and not any(os.path.basename(a[0]) == "ollama" for a, _ in calls9))
        self.assertTrue(check("D06", "the optional client-version call is forced to an unreachable host and skipped if "
                                     "anything listens there", ok, {"calls": [(a, e.get("OLLAMA_HOST")) for a, e in oc]}))


if __name__ == "__main__":
    unittest.main()
