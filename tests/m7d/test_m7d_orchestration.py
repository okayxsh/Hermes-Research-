"""M7D scheduling, worker isolation, recovery evidence, budgeting and production-backend gating (pure; simulated workers
are threads in this one process; no Hermes, no network, no GPU). SYNTHETIC — ENGINEERING VALIDATION ONLY."""
import copy, json, os, subprocess, sys, threading, time, unittest
from pathlib import Path

from experiment import budget as BU
from experiment import scheduler as SC
from experiment import workers as W
from experiment.controller import ExperimentConfig, ExperimentError
from production.backends import ProductionBackend

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7D_RUNTIME"])
RESULTS = []
G = ["GPU-11111111-2222-3333-4444-55555555555%d" % i for i in range(5)]
RQ1_GPU = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
RESOLVE = lambda h: {"10.0.0.5"} if h == "gpu-node" else {h}          # noqa: E731
LOCAL = {"127.0.0.1", "::1"}


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def wcfg(n=2, **over):
    ws = [{"worker_id": f"g{i}", "gpu_uuid": G[i], "endpoint": f"http://127.0.0.1:{11601 + i}/v1",
           "models_dir": f"/srv/rq2/models-g{i}", "runtime_root": f"runtime/workers/g{i}",
           "isolation_evidence": f"results/pilot/isolation-evidence-g{i}.json"} for i in range(n)]
    c = {"schema": W.SCHEMA, "status": "PROPOSED", "workers": ws,
         "rq1": {"gpu_uuids": [RQ1_GPU], "endpoints": ["http://127.0.0.1:11500/v1"], "models_dirs": ["/srv/rq1/models"]}}
    c.update(over)
    return c


def alloc_register(cfg):
    dec = "; ".join(f"{w['worker_id']} {w['gpu_uuid']} {w['endpoint']}" for w in cfg["workers"])
    return {"approvals": [{"id": "TEST-FIXTURE-ALLOC", "area": "gpu-allocation", "approver": "fixture", "date": "2026-11-28",
                           "decision": dec}]}


class Orchestration(unittest.TestCase):
    def test_o01_worker_configuration(self):
        v = lambda c, reg=None, **k: W.validate(c, alloc_register(c) if reg is None else reg, local_addrs=LOCAL, **k)  # noqa: E731
        ok_counts = {n: v(wcfg(n)) for n in (1, 2, 3, 4)}
        c5 = wcfg(4)
        c5["workers"].append({**c5["workers"][0], "worker_id": "g4", "gpu_uuid": G[4], "endpoint": "http://127.0.0.1:11605/v1",
                              "models_dir": "/srv/rq2/m4", "runtime_root": "runtime/workers/g4"})
        bad = {}
        bad["five_workers"] = v(c5)
        c = wcfg(2)
        c["workers"][1]["gpu_uuid"] = G[0]
        bad["duplicate_gpu"] = v(c)
        c = wcfg(2)
        c["workers"][1]["endpoint"] = "http://localhost:11601/v1"
        bad["two_workers_same_server"] = v(c)
        c = wcfg(1)
        c["workers"][0]["gpu_uuid"] = RQ1_GPU
        bad["rq1_gpu"] = v(c)
        c = wcfg(1)
        c["workers"][0]["endpoint"] = "http://localhost:11500/v1"
        bad["rq1_endpoint"] = v(c)
        c = wcfg(1)
        c["workers"][0]["endpoint"] = "http://127.0.0.1:11434/v1"
        bad["default_port"] = v(c)
        c = wcfg(1)
        c["workers"][0]["models_dir"] = "/srv/rq1/models/copy"
        bad["rq1_model_store"] = v(c)
        c = wcfg(2)
        c["workers"][1]["models_dir"] = "/srv/rq2/models-g0/sub"
        bad["nested_model_stores"] = v(c)
        c = wcfg(1)
        c["workers"][0]["gpu_uuid"] = "0"
        bad["gpu_index"] = v(c)
        bad["unapproved_worker"] = v(wcfg(2), reg={"approvals": []})
        bad["gpu_not_available_now"] = v(wcfg(2), available_gpus=[G[0]])
        bad["rq1_not_listed"] = v(wcfg(1, rq1={"gpu_uuids": [], "endpoints": [], "models_dirs": []}))
        c = wcfg(1)
        c["workers"][0]["runtime_root"] = "/tmp/x"
        bad["runtime_outside"] = v(c)
        ok = all(e == [] for e in ok_counts.values()) and all(bad.values())
        self.assertTrue(check("O01", "1, 2, 3 or 4 workers validate only with an approved GPU UUID, a dedicated endpoint and "
                                     "model store each; refused: 5 workers, shared GPU/server/store (incl. nested), any RQ1 "
                                     "GPU/endpoint/store, port 11434, GPU indices, unapproved workers, a GPU no longer "
                                     "available, RQ1 resources not listed, runtime outside runtime/", ok,
                              {k: v_[:1] for k, v_ in bad.items()}))

    def test_o02_concurrent_claims_no_duplicates(self):
        q = SC.WorkQueue(RT / "q-race", [f"unit-{i:02d}" for i in range(24)])
        got = {f"w{i}": [] for i in range(4)}
        barrier = threading.Barrier(4)

        def worker(wid):
            me = {"worker": wid, "host": "sim", "pid": 1000 + int(wid[1]), "start": 1}
            barrier.wait()
            while True:
                it = q.next_for(me)
                if it is None:
                    return
                got[wid].append(it)
                q.done(it, me, "0" * 64)
        ts = [threading.Thread(target=worker, args=(w,)) for w in got]
        [t.start() for t in ts]
        [t.join() for t in ts]
        allg = [i for v in got.values() for i in v]
        decisions = list((q.root / "schedule").glob("*.json"))
        ok = (sorted(allg) == sorted(q.items) and len(allg) == len(set(allg)) and len(list((q.root / "done").glob("*.json"))) == 24
              and len(decisions) == 48 and not list((q.root / "claims").glob("*.json")))
        self.assertTrue(check("O02", "4 simulated workers racing on one queue: every item executed exactly once (O_EXCL claims), "
                                     "every claim/done decision recorded as its own file, no claim left behind", ok,
                              {"per_worker": {k: len(v) for k, v in got.items()}, "decisions": len(decisions)}))

    def test_o03_streams_sequential(self):
        streams = {f"stream:r{r}": [f"e{j}" for j in range(6)] for r in range(3)}
        q = SC.WorkQueue(RT / "q-streams", list(streams))
        log, lock = [], threading.Lock()

        def worker(wid):
            me = {"worker": wid, "host": "sim", "pid": 2000 + int(wid[1]), "start": 1}
            while True:
                it = q.next_for(me)
                if it is None:
                    return
                for e in streams[it]:                          # a stream's episodes run inside ONE claim, in order
                    t0 = time.perf_counter()
                    time.sleep(0.002)
                    with lock:
                        log.append((it, e, wid, t0, time.perf_counter()))
                q.done(it, me, "1" * 64)
        ts = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        ok = True
        for s, evs in streams.items():
            mine = sorted((x for x in log if x[0] == s), key=lambda x: x[3])
            ok &= [x[1] for x in mine] == evs and len({x[2] for x in mine}) == 1
            ok &= all(mine[i][4] <= mine[i + 1][3] for i in range(len(mine) - 1))
        self.assertTrue(check("O03", "longitudinal streams: one claim covers a whole replicate, so its episodes run strictly "
                                     "in order, never overlapping and on one worker, while different streams run concurrently", ok,
                              {"events": len(log)}))

    def test_o04_release_requires_evidence(self):
        probe = SC.LocalProbe()
        q = SC.WorkQueue(RT / "q-release", ["stream:r0", "stream:r1", "stream:r2"])
        alive = {"worker": "wA", **probe.me()}
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        dead = {"worker": "wB", "host": probe.host, "pid": p.pid, "start": 123}
        remote = {"worker": "wC", "host": "other-node", "pid": 4242, "start": 9}
        q.claim("stream:r0", alive)
        q.claim("stream:r1", dead)
        q.claim("stream:r2", remote)
        res = {}

        def tryrel(item, ev):
            try:
                q.release(item, ev, probe, "operator")
                return "released"
            except SC.ReleaseRefused as e:
                return "refused: " + str(e)[:60]
        res["heartbeat_expired"] = tryrel("stream:r1", {"kind": "heartbeat-expired"})
        res["alive_process_gone"] = tryrel("stream:r0", {"kind": "process-gone"})
        res["alive_attested"] = tryrel("stream:r0", {"kind": "operator-attestation", "operator": "op", "utc": "now",
                                                     "statement": f"{alive['host']} {alive['pid']} gone"})
        res["remote_process_gone"] = tryrel("stream:r2", {"kind": "process-gone"})
        res["remote_attested_vague"] = tryrel("stream:r2", {"kind": "operator-attestation", "operator": "op", "utc": "now",
                                                            "statement": "it crashed"})
        res["dead_process_gone"] = tryrel("stream:r1", {"kind": "process-gone"})
        res["remote_attested"] = tryrel("stream:r2", {"kind": "operator-attestation", "operator": "op", "utc": "2026-12-08T10:00Z",
                                                      "statement": "node other-node rebooted; pid 4242 no longer exists"})
        reclaim = q.claim("stream:r1", {"worker": "wD", **probe.me()})
        kept = sorted(x.name for x in (q.root / "released").glob("*.json"))
        ok = (all(v.startswith("refused") for k, v in res.items() if k not in ("dead_process_gone", "remote_attested"))
              and res["dead_process_gone"] == "released" and res["remote_attested"] == "released" and reclaim
              and len(kept) == 2 and q.claim_of("stream:r0")["worker"] == "wA")
        self.assertTrue(check("O04", "stale-claim recovery needs reliable evidence: an expired heartbeat is never enough; a live "
                                     "process cannot be released (probe or attestation); a remote claim needs a named "
                                     "operator attestation naming host and pid; a verified dead process is released; the "
                                     "released claim is preserved with its evidence and the item becomes claimable", ok, res))

    def test_o05_eval_unit_release(self):
        from streams.checkpoints import AttemptLog
        run = RT / "eval-release"
        pid = "ep-fixture"
        d = run / "eval-runs" / pid
        (d / "claims").mkdir(parents=True)
        log = AttemptLog(d, pid)
        a_dead = log.start("u-dead", {"worker": "wdead"})
        a_other = log.start("u-other", {"worker": "wlive"})
        (d / "claims" / "u-dead.lock").write_text("wdead", encoding="utf-8")
        SC.register_worker(run, pid, "wdead", {"host": "node-x", "pid": 77, "start": 1}, G[0], "http://127.0.0.1:11601/v1")
        out = SC.release_eval_unit(run, pid, "u-dead", {"kind": "operator-attestation", "operator": "op", "utc": "t",
                                                        "statement": "node-x pid 77 terminated by OOM killer"}, SC.LocalProbe(), "op")
        unfinished = log.unfinished()
        ok = (out["closed_attempts"] == [a_dead] and a_other in unfinished and a_dead not in unfinished
              and not (d / "claims" / "u-dead.lock").exists() and (d / "claims" / "u-dead.lock.released-1").exists()
              and (d / "attempts" / "u-dead.a1.started.json").exists())
        self.assertTrue(check("O05", "releasing a dead worker's M7C unit claim moves the claim aside with its evidence and "
                                     "closes only THAT worker's open attempt as aborted; another worker's in-flight attempt "
                                     "and every attempt record stay untouched", ok, out))

    def test_o06_budget(self):
        pl = BU.pools(WS)
        m1 = BU.episodes(pl, lam=1, R=3, D=1, s=1)
        s_add = BU.episodes(pl, lam=1, R=3, D=1, s=1, addons=BU.ADDONS)
        hyp = BU.hypothetical_throughput(300, rho=0.0)
        gh = m1["total"] * 300 / 3600
        res4 = [{"gpu_uuid": g, "start_utc": "2026-12-05T00:00:00+00:00", "end_utc": "2026-12-17T00:00:00+00:00", "efficiency": 1.0}
                for g in G[:4]]
        fit = BU.plan(WS, now_utc="2026-12-05T00:00:00+00:00", deadline_utc="2026-12-19T23:59:00+00:00",
                      analysis_reserve_hours=48, reservations=res4, throughput=hyp, program="stronger")
        one = BU.plan(WS, now_utc="2026-12-05T00:00:00+00:00", deadline_utc="2026-12-19T23:59:00+00:00",
                      analysis_reserve_hours=48, reservations=res4[:1], throughput=BU.hypothetical_throughput(900, 0.1))
        none = BU.plan(WS, now_utc="2026-12-05T00:00:00+00:00", deadline_utc="2026-12-19T23:59:00+00:00",
                       analysis_reserve_hours=48, reservations=[], throughput=hyp)
        meas = BU.measured_throughput([200, 220, 240, 210, 230, 260], 0.0)
        sch1 = BU.schedule(m1, hyp, {G[0]: 1e6}, review_gap_hours=0, concurrent=False)
        sch4 = BU.schedule(m1, hyp, {g: 1e6 for g in G[:4]}, review_gap_hours=0, concurrent=False)
        ok = (m1["total"] == 1558 and s_add["total"] == 3547 and abs(gh - 129.83) < 0.01
              and fit["chosen_lambda"] is not None and fit["throughput"]["source"] == "HYPOTHETICAL"
              and fit["addons_included"] + fit["addons_deferred"] == list(BU.ADDONS)
              and one["chosen_lambda"] is None and "DOES NOT FIT" in one["verdict"] and none["chosen_lambda"] is None
              and meas["source"] == "measured" and meas["t_plan"] > meas["mean"]
              and abs(sch4["critical_path_hours"]["streams"] - sch1["single_stream_hours"]) < 1e-9
              and sch1["critical_path_hours"]["streams"] == 3 * sch1["single_stream_hours"]
              and sch4["elapsed_hours"] > sch1["elapsed_hours"] / 4)
        self.assertTrue(check("O06", "budget: program M = 1,558 and S = 3,547 episodes at lambda=1 (M5S figures), 129.8 GPU-h "
                                     "at a HYPOTHETICAL 300 s; measured vs hypothetical throughput are labelled; streams are a "
                                     "sequential critical path (4 GPUs run the 3 replicates in one wave, 1 GPU needs 3); no "
                                     "perfect scaling; add-ons deferred by the predeclared order; 'DOES NOT FIT' is reported "
                                     "explicitly (e.g. 1 GPU at 900 s, or no recorded reservation)", ok,
                              {"fit": {k: fit[k] for k in ("chosen_lambda", "addons_included", "addons_deferred", "verdict")},
                               "one_gpu_900s": one["verdict"], "sch1": sch1, "sch4": sch4}))

    def test_o07_experiment_config_gates(self):
        base = {"schema": "rq2-experiment-config-v1", "status": "PROPOSED", "designation": "synthetic-validation",
                "experiment_id": "exp-1", "program": {"name": "minimum", "replicates": 2, "random_draws": 1},
                "configs": {}, "tasks": {}}
        out = {}
        for name, d in {"concurrent_unapproved": {**base, "schedule": {"valuation_concurrent_with_streams": True}},
                        "experimental_unapproved": {**base, "designation": "experimental", "status": "APPROVED"},
                        "bad_replicates": {**base, "program": {"replicates": 0, "random_draws": 1}}}.items():
            try:
                ExperimentConfig(d, {"approvals": []})
                out[name] = "accepted"
            except ExperimentError as e:
                out[name] = "refused"
        ok = all(v == "refused" for v in out.values()) and ExperimentConfig(base, {"approvals": []}).concurrent is False
        self.assertTrue(check("O07", "experiment configuration fails closed: valuation concurrently with streams only if a "
                                     "recorded approval of the scientific plan permits it; experimental designation needs an "
                                     "approval naming the configuration hash; replicate counts are bounded", ok, out))

    def test_o08_production_backend_gating(self):
        sys.path.insert(0, str(WS / "tests" / "m5s"))
        import test_m5s_placement as T5
        uuid, model, digest = T5.RQ2, T5.MODEL, "a" * 64
        ev_rel = "runtime/m7d/" + RT.name + "/evidence-g0.json"
        ev = T5.evidence()
        ev["rq2_ollama"]["models_dir"] = "/srv/rq2/models"
        ev["rq2_ollama"]["port"] = 11600
        (WS / ev_rel).write_text(json.dumps(ev), encoding="utf-8")
        worker = {"worker_id": "g0", "gpu_uuid": uuid, "endpoint": "http://127.0.0.1:11600/v1", "models_dir": "/srv/rq2/models",
                  "runtime_root": "runtime/workers/g0", "isolation_evidence": ev_rel}
        deploy = {"model": {"name": model, "approved_digest": digest, "num_ctx": 65536},
                  "alfworld": {"data_dir": "/srv/alfworld", "expected_data_identity": "x"},
                  "approvals": {a: f"TEST-{a}" for a in ("model-identity-and-context", "hermes-source-and-packaging",
                                                         "thinking-mode", "rq1-safe-isolation")},
                  "rq1_endpoints": ["http://127.0.0.1:11500/v1"]}
        reg = {"approvals": [{"id": f"TEST-{a}", "area": a, "approver": "fixture", "date": "2026-11-28",
                              "decision": f"TEST FIXTURE {uuid} {worker['endpoint']}"} for a in deploy["approvals"]]}
        state = {"loaded": False, "gpu_present": True, "posts": 0}

        def measure(port, rq1):
            m = T5.measured(rq2_mem="8500" if state["loaded"] else "300",
                            apps=copy.deepcopy(T5.LOADED_APPS) if state["loaded"] else None)
            if not state["gpu_present"]:
                m["gpus"] = [g for g in m["gpus"] if g["uuid"] != uuid]
            return m

        def http(url, timeout=15):
            if url.endswith("/api/tags"):
                return {"models": [{"name": model, "digest": digest}]}
            if url.endswith("/api/version"):
                return {"version": "0.0-test"}
            if url.endswith("/api/ps"):
                return T5.ps(state["loaded"]) | {"models": [m | {"digest": digest} for m in T5.ps(state["loaded"])["models"]]}
            raise AssertionError(url)

        def post(url, payload, timeout=600):
            state["posts"] += 1
            state["loaded"] = True
            return {"choices": []}
        http.post = post
        env = lambda log_root, probe_only=False: None                 # noqa: E731
        mk = lambda **k: ProductionBackend(WS, worker, deploy, reg, http=http, measure=measure, env=env, clock=lambda: "t", **k)  # noqa: E731
        res = {}
        be = mk()
        res["preflight_ok"] = be.preflight_errors()
        res["first_episode_loads_and_verifies"] = be.pre_episode_errors()
        res["second_episode_recheck"] = be.pre_episode_errors()
        state["gpu_present"] = False
        res["gpu_disappeared"] = be.pre_episode_errors()
        state["gpu_present"] = True
        res["unapproved_register"] = ProductionBackend(WS, worker, deploy, {"approvals": []}, http=http, measure=measure,
                                                       env=env).preflight_errors()
        bad_digest = copy.deepcopy(deploy)
        bad_digest["model"]["approved_digest"] = "b" * 64
        res["digest_mismatch"] = ProductionBackend(WS, worker, bad_digest, reg, http=http, measure=measure, env=env).preflight_errors()
        rq1w = {**worker, "endpoint": "http://localhost:11500/v1"}
        res["rq1_endpoint"] = ProductionBackend(WS, rq1w, deploy, reg, http=http, measure=measure, env=env).preflight_errors()
        other = {**worker, "gpu_uuid": T5.OTHER}
        res["evidence_names_other_gpu"] = ProductionBackend(WS, other, deploy, reg, http=http, measure=measure, env=env).preflight_errors()
        real = ProductionBackend(WS, worker, deploy, reg)              # nothing injected: real path, refused on this laptop
        res["real_path_on_laptop"] = real.preflight_errors()
        ok = (res["preflight_ok"] == [] and res["first_episode_loads_and_verifies"] == [] and state["posts"] == 1
              and res["second_episode_recheck"] == [] and res["gpu_disappeared"] != []
              and all(res[k] for k in ("unapproved_register", "digest_mismatch", "rq1_endpoint", "evidence_names_other_gpu",
                                       "real_path_on_laptop"))
              and be.synthetic and not real.synthetic and "injected" in be.token_source and "endpoint-reported" in real.token_source)
        self.assertTrue(check("O08", "production backend (mocked transport/measurement/environment = structurally synthetic): "
                                     "the full preflight passes only with approvals naming the worker's GPU and endpoint, "
                                     "evidence matching the measured server and the approved digest; the first episode "
                                     "triggers ONE warm-up load whose GPU placement is positively verified, later episodes "
                                     "re-check it, a GPU that disappears halts the worker; unapproved registers, a wrong "
                                     "digest, an RQ1 endpoint and mismatched evidence are refused; the real (non-injected) "
                                     "path is refused on this laptop", ok, {k: (v[:2] if isinstance(v, list) else v) for k, v in res.items()}))


if __name__ == "__main__":
    unittest.main()
