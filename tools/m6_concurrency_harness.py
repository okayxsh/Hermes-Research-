#!/usr/bin/env python3
"""RQ2 M6 concurrency harness (stages T1/T2/T3 of design-v3/gpu-audit/M6_CONCURRENCY_TEST_PLAN.md).

STATUS: WRITTEN, NOT EXECUTED. Nothing here has run on a GPU, with Ollama, with ALFWorld or with Hermes. Only the pure checks
(placement, canary, isolation scan, foreign-process, contention, stop rules, task rotation) have unit tests
(tools/test_m6_concurrency_harness.py). The real path is UNVERIFIED until the author runs it on the university machine after the
approvals of the runbook (section 5) and a passing G4.

What it does (valid_seen tasks only; FULL library; no held-out, no streams, no manifests/RQ2_APPROVALS.json edits):
  run      parent: for each stage N in --stages (default 1,2,4) start N child processes (one per worker of the workers config),
           sample the GPUs every --interval seconds, watch the stop conditions, collect results, write
           runtime/m6-concurrency/<run_id>/<stage>/ records and verdict.json. A stage runs only if the one before it passed.
  child    one worker: preflight, per-worker Hermes home, real ALFWorld bridge (valid_seen only), the six pilot tasks in a rotated
           order, the placement/context guard before every episode, one canary probe after every episode.
  dry-run  validate the inputs and print the plan. No network, no GPU, nothing written. (This is the only mode safe on a laptop.)
Differences from the M6 gates, on purpose: run_gate.py uses ONE fixed runtime dir and deletes it at start (RUNTIME, setup_runtime), so
it cannot run twice at once. Here every child patches those module globals to its own directory (per process) and reuses
run_gate's setup_runtime / hermes_stack / episode_specs unchanged. The per-episode guard is ProductionBackend.pre_episode_errors
(the parent class), because StageBackend's version demands a protocol freeze that does not exist at M6. This test is NOT confirmatory.
Server-side request counts and kernel Xid errors are NOT read by this script: the operator checks them by hand (listed in verdict.json).
"""
from __future__ import annotations

import argparse, hashlib, json, os, random, re, secrets, subprocess, sys, threading, time
from pathlib import Path

sys.dont_write_bytecode = True
WS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WS / "src"))

MIN_CTX = 65_536
INFRA = {"environment_start_error", "environment_error", "model_transport_error", "agent_runtime_error", "success_unobservable"}
LIMITS = {"episode_seconds": 900, "total_seconds": 4 * 3600, "min_free_mib": 4096, "rq1_delta_mib": 512, "max_infra_per_worker": 1}


# ================================================================== pure checks (unit-tested)
def rotate(tasks: list, i: int) -> list:
    k = i % len(tasks)
    return tasks[k:] + tasks[:k]


def make_nonce(worker: str) -> str:
    return f"CANARY-{worker}-{secrets.token_hex(6)}"


def check_placement(records: list, approved_digest: str, min_ctx: int = MIN_CTX) -> list:
    """P1: every episode: guard clean, served context >= min, fully in VRAM, approved digest, UUID and worker in the label."""
    out = []
    for r in records:
        tag = f"{r.get('worker')}:{r.get('task', '')[-24:]}"
        ps = r.get("ps") or {}
        if r.get("guard_errors"):
            out.append(f"{tag}: pre-episode guard errors {r['guard_errors'][:2]}")
        if not isinstance(ps.get("context_length"), int) or ps["context_length"] < min_ctx:
            out.append(f"{tag}: served context {ps.get('context_length')} < {min_ctx}")
        if not (isinstance(ps.get("size"), int) and isinstance(ps.get("size_vram"), int) and ps["size_vram"] >= ps["size"] > 0):
            out.append(f"{tag}: model not fully in VRAM")
        if ps.get("digest") != approved_digest:
            out.append(f"{tag}: digest differs from the approved digest")
        lab = str(r.get("model_label") or "")
        if f"worker {r.get('worker')} GPU {r.get('gpu_uuid')}" not in lab:
            out.append(f"{tag}: model_label does not name this worker and its GPU UUID")
    return out


def check_canary(records: list) -> list:
    """P2 (context): each canary reply contains its own nonce and no other worker's nonce."""
    nonces = {r["worker"]: r["canary"]["nonce"] for r in records if r.get("canary")}
    out = []
    for r in records:
        c = r.get("canary")
        if not c:
            out.append(f"{r.get('worker')}: no canary probe after episode {r.get('task', '')[-24:]}")
            continue
        if c["nonce"] not in str(c.get("reply") or ""):
            out.append(f"{r['worker']}: reply lacks its own nonce")
        for w, n in nonces.items():
            if w != r["worker"] and n in str(c.get("reply") or ""):
                out.append(f"{r['worker']}: reply contains the nonce of worker {w} (CROSS-TALK)")
    return out


def check_isolation(texts: dict, ident: dict) -> list:
    """P2 (state): no file of worker A names the endpoint or GPU UUID of worker B.
    texts: worker -> [(path, text)]; ident: worker -> [identity strings (endpoint URL, GPU UUID)]."""
    out = []
    for w, files in texts.items():
        for other, toks in ident.items():
            if other == w:
                continue
            for path, text in files:
                for t in toks:
                    if t and t in text:
                        out.append(f"{w}: {path} contains {t!r} that belongs to worker {other}")
    return out


def check_unique(records: list) -> list:
    """Episode ids and (worker, task) pairs unique across workers."""
    seen, out = {}, []
    for r in records:
        k = r.get("episode_id")
        if k in seen and seen[k] != r.get("worker"):
            out.append(f"episode id {k} appears under workers {seen[k]} and {r.get('worker')}")
        seen[k] = r.get("worker")
    return out


def check_samples(samples: list, assigned: dict, rq1: list, baseline: dict, lim: dict = LIMITS) -> list:
    """P3: sample = {"gpus": {uuid: {"used": MiB, "total": MiB}}, "apps": [{"pid", "gpu_uuid"}], "families": {worker: [pids]}}.
    assigned: worker -> uuid. rq1: RQ1 GPU UUIDs. baseline: uuid -> MiB used before the test."""
    out = []
    for i, s in enumerate(samples):
        fam_all = {p for ps in s.get("families", {}).values() for p in ps}
        for w, u in assigned.items():
            mine = set(s.get("families", {}).get(w, []))
            for a in s.get("apps", []):
                if a["gpu_uuid"] == u and a["pid"] not in mine:
                    out.append(f"sample {i}: foreign process {a['pid']} on {w}'s GPU")
            g = (s.get("gpus") or {}).get(u)
            if g and g["total"] - g["used"] < lim["min_free_mib"] and any(a["gpu_uuid"] == u for a in s.get("apps", [])):
                out.append(f"sample {i}: free VRAM on {w}'s GPU below {lim['min_free_mib']} MiB")
        for u in rq1:
            if any(a["gpu_uuid"] == u and a["pid"] in fam_all for a in s.get("apps", [])):
                out.append(f"sample {i}: an RQ2 process is on RQ1 GPU {u}")
            g = (s.get("gpus") or {}).get(u)
            if g and u in baseline and abs(g["used"] - baseline[u]) > lim["rq1_delta_mib"]:
                out.append(f"sample {i}: RQ1 GPU {u} memory moved {g['used'] - baseline[u]} MiB")
    return out


def stop_reasons(progress: dict, now: float, started: float, lim: dict = LIMITS) -> list:
    """Stop conditions 1, 5, 6, 7 that the parent can see from child progress files. progress: worker -> dict with
    halted(bool), infra(int), violation(bool), current_started(float|None), valid_unseen(bool)."""
    out = []
    if now - started > lim["total_seconds"]:
        out.append("total elapsed time above 4 hours")
    for w, p in progress.items():
        if p.get("halted"):
            out.append(f"{w}: WorkerHalt / guard failure")
        if p.get("infra", 0) > lim["max_infra_per_worker"]:
            out.append(f"{w}: more than {lim['max_infra_per_worker']} infrastructure outcomes")
        if p.get("violation"):
            out.append(f"{w}: protocol violation")
        if p.get("valid_unseen"):
            out.append(f"{w}: a valid_unseen id was seen")
        cs = p.get("current_started")
        if cs and now - cs > lim["episode_seconds"]:
            out.append(f"{w}: episode running over {lim['episode_seconds']} s")
    return out


def contention(seconds: dict, n: int, B: int = 4000, seed: int = 20261211) -> dict:
    """c(N) = mean over tasks of (mean seconds at N workers) / (mean seconds at 1 worker). seconds: {N: {task: [seconds...]}}."""
    base = {t: sum(v) / len(v) for t, v in seconds[1].items() if v}
    cur = {t: sum(v) / len(v) for t, v in seconds[n].items() if v and t in base}
    tasks = sorted(cur)
    if not tasks:
        return {"n": n, "c": None, "ci95": None, "tasks": 0}
    ratio = lambda ts: (sum(cur[t] for t in ts) / len(ts)) / (sum(base[t] for t in ts) / len(ts))  # noqa: E731
    rng = random.Random(seed)
    bs = sorted(ratio([rng.choice(tasks) for _ in tasks]) for _ in range(B))
    return {"n": n, "c": ratio(tasks), "ci95": [bs[int(0.025 * B)], bs[int(0.975 * B)]], "tasks": len(tasks)}


def marginal_ok(c_prev: float, n_prev: int, c_new: float, n_new: int, need: float = 0.25) -> bool:
    """Adding workers is worth it only if throughput n/c grows by at least `need` of one worker."""
    return (n_new / c_new) - (n_prev / c_prev) >= need


def verdict(stage: dict) -> dict:
    p = {"P1_placement": check_placement(stage["records"], stage["approved_digest"]),
         "P2_context_crosstalk": check_canary(stage["records"]) + check_unique(stage["records"]),
         "P2_state_crosstalk": check_isolation(stage.get("texts", {}), stage.get("identities", {})),
         "P3_foreign_processes": check_samples(stage.get("samples", []), stage["assigned"], stage.get("rq1", []), stage.get("baseline", {})),
         "P4_infrastructure": [f"{w}: {n} infrastructure outcomes" for w, n in stage.get("infra", {}).items()
                               if n > LIMITS["max_infra_per_worker"]]}
    return {"problems": p, "pass": not any(p.values()),
            "manual": ["server-side request count per Ollama log equals the worker's recorder count (tolerate the guard reload)",
                       "kernel log shows no NVIDIA Xid / ECC error (dmesg)", "RQ1's own job rate unchanged (ask the RQ1 owner)",
                       "T5 determinism (warm vs cold server, g0 vs g1) is not automated: see the plan, section 2g"]}


# ================================================================== real path (UNVERIFIED)
def _load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _inputs(a):
    from experiment import workers as W
    from pilot import isolation as ISO
    reg = ISO.load_json(WS / "manifests" / "RQ2_APPROVALS.json") or {"approvals": []}      # read only
    wc = W.load(WS, a.workers)
    errs = W.validate(wc, reg)
    deploy = {**_load_json(WS / a.deploy), "rq1_endpoints": wc["rq1"]["endpoints"]}
    pilot = _load_json(WS / a.pilot_config)
    tasks = pilot["pilot_tasks"]
    return wc, reg, errs, deploy, pilot, tasks


def cmd_dry_run(a):
    wc, reg, errs, deploy, pilot, tasks = _inputs(a)
    plan = {"run_id": a.run_id, "workers_config_errors": errs, "pilot_tasks": len(tasks),
            "stages": {str(n): {"workers": [w["worker_id"] for w in wc["workers"][:n]],
                                "task_order": {w["worker_id"]: [t[-18:] for t in rotate(tasks, i)] for i, w in enumerate(wc["workers"][:n])}}
                       for n in a.stages if n <= len(wc["workers"])},
            "stages_skipped_not_enough_workers": [n for n in a.stages if n > len(wc["workers"])],
            "episodes_total": sum(n * len(tasks) for n in a.stages if n <= len(wc["workers"])),
            "limits": LIMITS, "note": "dry run: nothing was started or written"}
    print(json.dumps(plan, indent=1))
    return 3 if errs else 0


def cmd_child(a):
    import importlib.util
    from experiment import workers as W
    from pilot import isolation as ISO
    from pilot.model_adapter import CallRecorder, NetworkPolicy
    from production.backends import ProductionBackend
    from production.stage_backend import StageBackend
    wc, reg, errs, deploy, pilot, tasks = _inputs(a)
    out = WS / "runtime" / "m6-concurrency" / a.run_id / f"stage-{a.n}" / a.worker
    out.relative_to(WS / "runtime")
    if out.exists():
        print(json.dumps({"refused": f"{out} exists: a new run id is needed"}))
        return 3
    if errs:
        print(json.dumps({"refused": errs[:3]}))
        return 3
    w = next(x for x in wc["workers"] if x["worker_id"] == a.worker)
    idx = [x["worker_id"] for x in wc["workers"]].index(a.worker)
    out.mkdir(parents=True)
    be = StageBackend(WS, w, deploy, reg, stage="valuation")
    prog = out / "progress.json"

    def progress(**k):
        cur = json.loads(prog.read_text()) if prog.exists() else {"infra": 0}
        cur.update(k)
        prog.write_text(json.dumps(cur), encoding="utf-8")
    pe = be.preflight_errors()
    if pe:
        progress(halted=True, errors=pe[:5])
        return 3
    spec = importlib.util.spec_from_file_location("run_gate_m6", WS / "scripts" / "pilot" / "run_gate.py")
    RG = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(RG)
    RG.RUNTIME = out / "rt"
    RG.HOME, RG.PARK, RG.CWD, RG.USER = (RG.RUNTIME / x for x in ("home", "parking", "cwd", "user"))
    cfg = {**pilot, "run_id": f"{a.run_id}-s{a.n}-{a.worker}"}
    RG.setup_runtime(cfg, be.endpoint)                      # run_gate's own, on this worker's private runtime
    u = ISO.parse_endpoint(w["endpoint"])
    NetworkPolicy([(u["host"], u["port"])], ISO.prohibited_socket_addresses({"isolation": {"prohibited_endpoints": wc["rq1"]["endpoints"]}})).install()
    st = RG.hermes_stack(out)
    bridge = be.bridge(out / "env-logs")
    b = pilot["budgets"]
    specs = RG.episode_specs(cfg, st, "M6C", rotate(tasks, idx), action_limit=b["g4_action_limit"], max_iterations=b["g4_max_iterations"], real=True)
    ckpt = st.DR.PilotCheckpoint(out / "checkpoint.json")
    post = be._post()
    with open(out / "records.jsonl", "a", encoding="utf-8") as rec:
        for sp in specs:
            if not sp.env_task_id.startswith("valid_seen:"):
                progress(valid_unseen=True)
                return 3
            perr = ProductionBackend.pre_episode_errors(be)           # parent-class guard: no freeze exists at M6
            ps = (be._snapshot().get("ps_entry")) or {}
            if perr:
                progress(halted=True, errors=perr[:3])
                rec.write(json.dumps({"worker": a.worker, "guard_errors": perr[:3], "ps": ps}) + "\n")
                return 4
            t0 = time.time()
            progress(current_started=t0)
            r = st.DR.run_pilot_episode(sp, bridge=bridge, conditions=st.cond, skill_usage=st.su, clock_cls=st.VirtualClock,
                                        out_dir=out / "episodes", ckpt=ckpt, cwd=str(RG.CWD), endpoint=be.endpoint,
                                        recorder=CallRecorder(), model_label=be.model_label, data_class=be.data_class,
                                        main_factory=None, skills_root=RG.HOME / "skills", library_guard=st.guard)
            secs = time.time() - t0
            term = r["verified_outcome"]["termination_reason"]
            nonce = make_nonce(a.worker)
            rep = post(w["endpoint"].rstrip("/") + "/chat/completions",
                       {"model": be.endpoint.model, "messages": [{"role": "user", "content": f"Repeat this token exactly and nothing else: {nonce}"}],
                        "max_tokens": 32, "temperature": 0.0, "stream": False}, 300)
            reply = ((rep.get("choices") or [{}])[0].get("message") or {}).get("content")
            rec.write(json.dumps({"worker": a.worker, "gpu_uuid": w["gpu_uuid"], "endpoint": w["endpoint"], "task": sp.env_task_id,
                                  "episode_id": f"{cfg['run_id']}:{sp.episode_id}", "seconds": secs, "termination": term, "guard_errors": [], "ps": ps,
                                  "model_label": be.model_label, "canary": {"nonce": nonce, "reply": reply}}) + "\n")
            rec.flush()
            cur = json.loads(prog.read_text())
            progress(current_started=None, infra=cur.get("infra", 0) + (term in INFRA),
                     violation=cur.get("violation", False) or term == "protocol_violation_skill_mutation")
    progress(done=True)
    return 0


def _sample(wc, rq1_ports):
    from pilot import isolation as ISO
    fam, apps, gpus = {}, [], {}
    for w in wc["workers"]:
        m = ISO.collect_measurements(ISO.parse_endpoint(w["endpoint"])["port"], rq1_ports)
        if not m.get("supported"):
            return None
        fam[w["worker_id"]] = m.get("rq2_process_family", [])
        apps = m["gpu_apps"]
        gpus = {g["uuid"]: {"used": int(g["memory_used_mib"]), "total": int(g["memory_total_mib"])} for g in m["gpus"]}
    return {"t": time.time(), "gpus": gpus, "apps": apps, "families": fam}


def cmd_run(a):
    wc, reg, errs, deploy, pilot, tasks = _inputs(a)
    if errs:
        print(json.dumps({"refused": errs[:3]}))
        return 3
    from pilot import isolation as ISO
    rq1 = wc["rq1"]["gpu_uuids"]
    rq1_ports = [ISO.parse_endpoint(e)["port"] for e in wc["rq1"]["endpoints"] if ISO.canonical_host(ISO.parse_endpoint(e)["host"]) == ISO.LOCAL]
    root = WS / "runtime" / "m6-concurrency" / a.run_id
    approved = deploy["model"]["approved_digest"]
    started = time.time()
    first = _sample(wc, rq1_ports)
    if first is None:
        print(json.dumps({"refused": "GPU/process state not measurable (needs Linux /proc and nvidia-smi)"}))
        return 3
    baseline = {u: first["gpus"][u]["used"] for u in rq1 if u in first["gpus"]}
    results, secs = {}, {}
    for n in a.stages:
        if n > len(wc["workers"]):
            results[n] = {"skipped": f"only {len(wc['workers'])} workers configured"}
            continue
        ws = wc["workers"][:n]
        procs = {w["worker_id"]: subprocess.Popen([sys.executable, "-E", "-B", str(Path(__file__).resolve()), "child", "--workers", a.workers,
                                                  "--deploy", a.deploy, "--pilot-config", a.pilot_config, "--run-id", a.run_id,
                                                  "--n", str(n), "--worker", w["worker_id"]]) for w in ws}
        samples, stop = [], []
        while any(p.poll() is None for p in procs.values()) and not stop:
            s = _sample(wc, rq1_ports)
            if s:
                samples.append(s)
            prog = {}
            for w in ws:
                pp = root / f"stage-{n}" / w["worker_id"] / "progress.json"
                prog[w["worker_id"]] = json.loads(pp.read_text()) if pp.exists() else {}
            stop = stop_reasons(prog, time.time(), started) + check_samples(samples[-1:], {w["worker_id"]: w["gpu_uuid"] for w in ws}, rq1, baseline)
            time.sleep(a.interval)
        if stop:
            for p in procs.values():                            # only the processes this script started
                if p.poll() is None:
                    p.terminate()
            results[n] = {"STOPPED": stop}
            break
        recs, texts, infra = [], {}, {}
        for w in ws:
            d = root / f"stage-{n}" / w["worker_id"]
            rl = [json.loads(x) for x in (d / "records.jsonl").read_text(encoding="utf-8").splitlines() if x] if (d / "records.jsonl").exists() else []
            recs += rl
            infra[w["worker_id"]] = sum(1 for r in rl if r.get("termination") in INFRA)
            texts[w["worker_id"]] = [(str(p.relative_to(d)), p.read_text(encoding="utf-8", errors="replace"))
                                     for p in d.rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl", ".yaml", ".txt", ".log") and p.stat().st_size < 5_000_000]
        for r in recs:
            secs.setdefault(n, {}).setdefault(r["task"], []).append(r["seconds"])
        st = {"records": recs, "approved_digest": approved, "texts": texts, "infra": infra, "samples": samples, "rq1": rq1, "baseline": baseline,
              "assigned": {w["worker_id"]: w["gpu_uuid"] for w in ws},
              "identities": {w["worker_id"]: [w["endpoint"], w["gpu_uuid"]] for w in ws}}
        results[n] = verdict(st)
        (root / f"stage-{n}" / "verdict.json").write_text(json.dumps(results[n], indent=1), encoding="utf-8")
        if not results[n]["pass"]:
            break
    c = {n: contention(secs, n) for n in secs if n != 1 and 1 in secs}
    (root / "SUMMARY.json").write_text(json.dumps({"stages": {str(k): v for k, v in results.items()}, "contention": {str(k): v for k, v in c.items()},
                                                   "limits": LIMITS, "run_id": a.run_id, "NOT_EXECUTED_BEFORE": True}, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"run_id": a.run_id, "stage_pass": {str(k): (v.get("pass") if isinstance(v, dict) else None) for k, v in results.items()},
                      "contention": {str(k): v for k, v in c.items()}}, indent=1))
    return 0 if all(isinstance(v, dict) and v.get("pass", True) and "STOPPED" not in v for v in results.values()) else 2


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "child", "dry-run"):
        s = sp.add_parser(name)
        s.add_argument("--workers", required=True, help="workers config (rq2-workers-config-v1), relative to the workspace")
        s.add_argument("--deploy", required=True)
        s.add_argument("--pilot-config", required=True, help="the filled university-pilot.json (budgets, hermes_zip, alfworld, pilot_tasks)")
        s.add_argument("--run-id", required=True)
        if name == "child":
            s.add_argument("--n", type=int, required=True)
            s.add_argument("--worker", required=True)
        else:
            s.add_argument("--stages", type=lambda x: [int(i) for i in x.split(",")], default=[1, 2, 4])
            s.add_argument("--interval", type=float, default=5.0)
    a = ap.parse_args(argv)
    return {"run": cmd_run, "child": cmd_child, "dry-run": cmd_dry_run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
