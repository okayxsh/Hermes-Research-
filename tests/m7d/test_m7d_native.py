"""M7D integration with GENUINE Hermes 0.22.5 (commit zip): the experiment controller drives M7A states, M7C evaluation
(through the M7D backend runner), M7B streams, NATIVE/RANDOM-k construction and the M7D analysis end to end; the
production backend runs real Hermes episodes with INJECTED transport/measurement/environment (structurally synthetic);
live streams; worker halt and evidence-based recovery by a different worker; historical-evidence preservation.
Offline mock model only (no inference), FakeALFWorld fixture, no network, no GPU.
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.
Run: scripts/m7d/run_tests.py <out> --hermes test_m7d_native"""
import copy, hashlib, json, os, subprocess, sys, unittest
from pathlib import Path

from analysis import archival as AR
from analysis import rq2_analysis as RA
from corpus import library_state as LS
from corpus.condition_builder import NativeHermes, StateBuilder
from corpus.state_manifest import FAMILIES
from evaluation import export as EX
from evaluation import plan as P
from experiment import scheduler as SC
from experiment.controller import Experiment, ExperimentConfig, ExperimentError
from production.backends import MockBackend, ProductionBackend, WorkerHalt
from production.eval_runner import BackendEvalRunner
from streams.schedule import StreamConfig
from streams.stream_runner import StreamRunner

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7D_RUNTIME"])
OUT = Path(os.environ["RQ2_M7D_OUT"])
ORIG_HERMES = Path(os.environ["RQ2_ORIG_HOME"]) / ".hermes"
sys.path.insert(0, str(WS / "tests" / "m5s"))
import test_m5s_placement as T5          # noqa: E402  (M5S placement fixtures only; its tests are not run here)

RESULTS = []
CORPUS = LS.Corpus.load(WS)
SCFG_PATH = "scripts/m7a/configs/library-state.PROPOSED.json"
SCFG = LS.StateConfig.from_dict(json.loads((WS / SCFG_PATH).read_text(encoding="utf-8")), CORPUS)
N = NativeHermes()
M = StateBuilder(WS, RT / "m7a", CORPUS, SCFG, N)
REG = {"approvals": []}
S = {}


def check(tid, desc, ok, detail=None, kind="native-hermes"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def rel(p):
    return str(Path(p).relative_to(WS)).replace("\\", "/")


def wjson(name, obj):
    p = RT / "cfg" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1), encoding="utf-8", newline="\n")
    return rel(p)


def jload(rel_):
    return json.loads((WS / rel_).read_text(encoding="utf-8"))


SB = jload("scripts/m7b/configs/stream.PROPOSED.json")
VB = {**jload("scripts/m7c/configs/valuation.PROPOSED.json"), "budgets": {"action_limit": 6, "max_iterations": 12}}
HB = {**jload("scripts/m7c/configs/heldout.PROPOSED.json"), "budgets": {"action_limit": 6, "max_iterations": 12}}
AB = {**jload("scripts/m7d/configs/analysis.PROPOSED.json"), "bootstrap": {"B": 300, "seed": 1}, "sign_flip": {"n_mc": 2000, "seed": 1}}
CFGS = {"state": SCFG_PATH,
        "stream": wjson("stream.json", {**SB, "horizon_days": 21, "arrival_rate_per_day": 0.4,
                                        "task_pool": {"kind": "synthetic", "per_family": 50},
                                        "episode": {"mode": "native-tools", "selection_policy": "family-oracle-first-n", "n": 1}}),
        "valuation": wjson("valuation.json", VB), "heldout": wjson("heldout.json", HB), "analysis": wjson("analysis.json", AB),
        "workers": None}
EXP = {"schema": "rq2-experiment-config-v1", "status": "PROPOSED", "designation": "synthetic-validation",
       "experiment_id": "exp-n01", "program": {"name": "minimum", "replicates": 2, "random_draws": 1}, "configs": CFGS,
       "tasks": {"valuation": {"kind": "synthetic", "per_family": 1}, "heldout": {"kind": "synthetic", "per_family": 1, "limit": 2}},
       "schedule": {"valuation_concurrent_with_streams": False}}


def experiment():
    return Experiment(WS, RT, ExperimentConfig(EXP, REG), builder=M, native=N, corpus=CORPUS, register=REG)


# ------------------------------------------------------------------ injected production backend (wiring tests)
EV_REL = wjson("evidence-g0.json", {**T5.evidence(), "rq2_ollama": {"port": 11600, "models_dir": "/srv/rq2/models", "num_parallel": 1}})
WORKER = {"worker_id": "g0", "gpu_uuid": T5.RQ2, "endpoint": "http://127.0.0.1:11600/v1", "models_dir": "/srv/rq2/models",
          "runtime_root": "runtime/workers/g0", "isolation_evidence": EV_REL}
AREAS = ("model-identity-and-context", "hermes-source-and-packaging", "thinking-mode", "rq1-safe-isolation")
DEPLOY = {"model": {"name": T5.MODEL, "approved_digest": "a" * 64, "num_ctx": 65536},
          "alfworld": {"data_dir": "/srv/alfworld", "expected_data_identity": "x"},
          "approvals": {a: f"TEST-{a}" for a in AREAS}, "rq1_endpoints": ["http://127.0.0.1:11500/v1"]}
PREG = {"approvals": [{"id": f"TEST-{a}", "area": a, "approver": "fixture", "date": "2026-11-28",
                       "decision": f"TEST FIXTURE (in memory, never written) {T5.RQ2} {WORKER['endpoint']}"} for a in AREAS]}


def injected(worker=None, state=None):
    from pilot import env_backends as EBK
    from pilot import mock_endpoint as MK
    st = state if state is not None else {"loaded": False, "gpu_present": True, "posts": 0}

    def measure(port, rq1):
        st["calls"] = st.get("calls", 0) + 1
        if st.get("vanish_at") and st["calls"] >= st["vanish_at"]:
            st["gpu_present"] = False                              # the GPU disappears mid-run
        m = T5.measured(rq2_mem="8500" if st["loaded"] else "300", apps=copy.deepcopy(T5.LOADED_APPS) if st["loaded"] else None)
        if not st["gpu_present"]:
            m["gpus"] = [g for g in m["gpus"] if g["uuid"] != T5.RQ2]
        return m

    def http(url, timeout=15):
        if url.endswith("/api/tags"):
            return {"models": [{"name": T5.MODEL, "digest": "a" * 64}]}
        if url.endswith("/api/version"):
            return {"version": "0.0-test"}
        if url.endswith("/api/ps"):
            return T5.ps(st["loaded"])
        raise AssertionError(url)

    def post(url, payload, timeout=600):
        st["posts"] += 1
        st["loaded"] = True
        return {}
    http.post = post
    env = lambda log_root, probe_only=False: None if probe_only else EBK.fake_bridge(log_root)   # noqa: E731
    be = ProductionBackend(WS, worker or WORKER, DEPLOY, PREG, http=http, measure=measure, env=env,
                           client=lambda policy: MK.factory(policy), clock=lambda: "2026-11-28T00:00:00Z")
    return be, st


class Native(unittest.TestCase):
    def test_n01_experiment_end_to_end(self):
        ex = experiment()
        st0 = ex.status()
        refused = {}

        def refuses(name, fn):
            try:
                fn()
                refused[name] = False
            except ExperimentError:
                refused[name] = True
        refuses("valuation_before_base_states", lambda: ex.eval_runner("valuation", "w1", MockBackend()))
        ex.bind()
        ex.build_base_states()
        refuses("streams_before_valuation", ex.stream_queue)
        refuses("base_states_twice", ex.build_base_states)
        part = ex.eval_runner("valuation", "w1", MockBackend()).run(max_units=10)
        mid = ex.status()
        rest = ex.eval_runner("valuation", "w2", MockBackend()).run()
        try:
            ex.eval_runner("heldout", "w1", MockBackend())
            refused["heldout_before_streams"] = False
        except ExperimentError:
            refused["heldout_before_streams"] = True
        q = ex.stream_queue()
        probe = SC.LocalProbe()
        for w in ("sA", "sB"):
            me = {"worker": w, **probe.me()}
            it = q.next_for(me)
            ex.run_stream_item(q, it, me, StreamRunner)
        ex.build_native_states()
        ex.build_random_k()
        h = ex.eval_runner("heldout", "w1", MockBackend()).run()
        pre_analysis = ex.status()
        cfg = RA.AnalysisConfig(jload(CFGS["analysis"]), REG)
        plans, rows = [], []
        from analysis.rq2_analysis import load_committed
        for kind in ("valuation", "heldout"):
            plan = json.loads((ex._sdir(kind) / "plan.json").read_bytes())
            com = {r["unit_key"]: r for r in load_committed(ex._sdir(kind) / "run", plan)}
            plans.append(plan)
            rows += EX.rows(plan, com)["rows"]
        rep = RA.analyse(rows, plans, cfg, register=REG)
        rep["inputs_sha256"] = ex.analysis_inputs_sha256()
        (ex._sdir("analysis")).mkdir(parents=True, exist_ok=True)
        (ex._sdir("analysis") / "report.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
        final = ex.status()
        nat = {r: M.store.load(ex._states("native_states")[f"NATIVE:r{r}"])[0] for r in range(2)}
        rnd = {(r, 0): M.store.load(ex._states("random_k")[f"RANDOM:r{r}:d0"])[0] for r in range(2)}
        fams = {f: CORPUS.members(f) for f in FAMILIES}
        values = AR.family_values(rows, list(FAMILIES), cfg, B=200, seed=2)
        arch = AR.report(full=M.store.load(ex._states("base_states")["FULL"])[0], natives=nat, randoms=rnd, groups=fams,
                         family_groups=fams, values=values, records={f"r{r}": ex.records()[f"NATIVE:r{r}"] for r in range(2)},
                         family_of=CORPUS.family, draws=2000, seed=3)
        (OUT / "example-experiment-analysis.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8", newline="\n")
        (OUT / "example-archival-report.json").write_text(json.dumps(arch, indent=1, default=str), encoding="utf-8", newline="\n")
        same_plan = ex.plan("valuation")["plan_sha256"] == json.loads((ex._sdir("valuation") / "plan.json").read_bytes())["plan_sha256"]
        ap = WS / CFGS["analysis"]
        orig = ap.read_bytes()
        ap.write_bytes(orig + b"\n")
        try:
            experiment().bind()
            binding_refused = False
        except ExperimentError as e:
            binding_refused = "binding changed" in str(e)
        ap.write_bytes(orig)
        S["ex"] = ex
        ok = (not st0["complete"] and st0["current_stage"] == "base_states" and all(refused.values())
              and mid["stages"]["valuation"]["status"] == "partial" and not mid["complete"]
              and part["executed"] == 10 and rest["executed"] == 14 and h["committed_total"] == 12
              and pre_analysis["stages"]["analysis"]["status"] == "pending" and not pre_analysis["complete"]
              and final["complete"] and same_plan and binding_refused
              and "NATIVE-RANDOM_K:H" in rep["contrasts"] and rep["banner"] == RA.BANNER
              and "q1" in arch and set(arch["final_state"]) == {"r0", "r1"})
        self.assertTrue(check("N01", "experiment controller end to end (genuine Hermes episodes, offline mock): stages run only "
                                     "after their dependencies VERIFY complete (valuation before base states, streams before "
                                     "valuation, held-out before streams/states are refused); two workers split valuation; "
                                     "two stream replicates via the claim queue; NATIVE + matched RANDOM-k; held-out; analysis "
                                     "and archival reports; a partially executed experiment is never reported complete; "
                                     "planning is deterministic; a changed configuration refuses to resume", ok,
                              {"refused": refused, "final": {k: v["status"] for k, v in final["stages"].items()},
                               "missing_approvals": final["missing_approvals"][:6]}))

    def test_n02_production_backend_injected(self):
        ex = S["ex"]
        vc = P.EvalConfig(VB)
        plan = P.build_plan(vc, P.synthetic_tasks("valuation", 1)[:1], ex.catalog("valuation"))
        be, st = injected()
        rn = BackendEvalRunner(WS, RT / "prod-eval", plan, vc, M, N, "g0", backend=be, register=PREG)
        s = rn.run()
        com = rn.committed()
        recs = list(com.values())
        real = ProductionBackend(WS, WORKER, DEPLOY, PREG)
        try:
            BackendEvalRunner(WS, RT / "prod-eval-real", plan, vc, M, N, "g0", backend=real, register=PREG).run()
            synthetic_on_real = False
        except Exception as e:  # noqa: BLE001
            synthetic_on_real = "never runs on a real production backend" in str(e)
        ok = (s["committed_total"] == 4 and st["posts"] == 1 and be.placement_log[0]["kind"] == "reload-reverified"
              and all(r["provenance"]["backend"]["synthetic"] and r["provenance"]["backend"]["kind"] == "production" for r in recs)
              and all(r["measurements"]["token_usage"]["source"].startswith("injected test transport") for r in recs)
              and all("model_call_latency" in r["measurements"] for r in recs) and synthetic_on_real
              and (rn.wdir / "verified-placement.json").exists())
        self.assertTrue(check("N02", "production backend wiring through genuine Hermes episodes with INJECTED transport, "
                                     "measurement and environment: full preflight, one verified warm-up load (GPU placement "
                                     "PASS) then per-episode re-checks; records are labelled synthetic with injected-token "
                                     "provenance and per-call latency; a synthetic plan is refused on a real backend", ok,
                              {"summary": s, "placement": be.placement_log[:3]}))

    def test_n03_live_stream(self):
        be, st = injected()
        sc = StreamConfig({**SB, "horizon_days": 14, "arrival_rate_per_day": 0.5, "replicates": 1,
                           "task_pool": {"kind": "synthetic", "per_family": 50},
                           "episode": {"mode": "agent-scripted", "selection_policy": "none"}})
        full = M.store.load(S["ex"]._states("base_states")["FULL"])
        from production.streams import LiveStreamRunner
        rn = LiveStreamRunner(WS, RT / "live", CORPUS, sc, 0, N, full[0], full[1], backend=be,
                              budgets={"action_limit": 6, "max_iterations": 12})
        out = rn.run()
        txt = "".join(p.read_text(encoding="utf-8") for p in sorted((rn.dir / "checkpoints").glob("ckpt-*.json")))
        tasks = txt.count('"kind": "task"') or txt.count('"kind":"task"')
        live = txt.count('"agent-live"')
        calls = list((rn.dir / "episodes").glob("*.model-calls.jsonl"))
        ok = ((rn.dir / "terminal-native-record.json").exists() and live >= 1 and live == len(calls) and st["posts"] == 1
              and "injected test transport" in txt)
        self.assertTrue(check("N03", "live-model streams: the committed M7B StreamRunner with a backend-driven executor runs a "
                                     "genuine Hermes episode per demand event (sequentially, curator passes in between), "
                                     "every episode recorded as mode agent-live with its backend and token provenance; the "
                                     "stream reaches a verified terminal record", ok,
                              {"live_episodes": live, "model_call_files": len(calls), "tasks_text": tasks}))

    def test_n04_worker_halt_and_recovery(self):
        ex = S["ex"]
        vc = P.EvalConfig(VB)
        plan = P.build_plan(vc, P.synthetic_tasks("valuation", 1)[1:2], ex.catalog("valuation"))
        root = RT / "halt"
        # measure calls: 1 preflight, 2-3 first episode (before/after the verified load), 4 = second episode's re-check
        be0, st0 = injected(state={"loaded": False, "gpu_present": True, "posts": 0, "vanish_at": 4})
        r0 = BackendEvalRunner(WS, root, plan, vc, M, N, "g0", backend=be0, register=PREG)
        SC.register_worker(root, plan["plan_id"], "g0", {"host": "node-z", "pid": 99, "start": 5}, T5.RQ2, WORKER["endpoint"])
        try:
            r0.run()
            halted = False
        except WorkerHalt:
            halted = True
        d = root / "eval-runs" / plan["plan_id"]
        first = {"executed": len(list((d / "commits").glob("*.json")))}
        try:                                                           # restarting while the GPU is still gone
            BackendEvalRunner(WS, root, plan, vc, M, N, "g0", backend=be0, register=PREG).run(recover=True)
            restart_refused = False
        except Exception as e:  # noqa: BLE001
            restart_refused = "not present" in str(e)
        held = [c.stem for c in (d / "claims").glob("*.lock")]
        committed_mid = len(list((d / "commits").glob("*.json")))
        try:
            SC.release_eval_unit(root, plan["plan_id"], held[0], {"kind": "heartbeat-expired"}, SC.LocalProbe(), "op")
            hb_refused = False
        except SC.ReleaseRefused:
            hb_refused = True
        rel_ = SC.release_eval_unit(root, plan["plan_id"], held[0],
                                    {"kind": "operator-attestation", "operator": "op", "utc": "2026-11-28T12:00Z",
                                     "statement": "worker g0 on node-z (pid 99) lost its GPU and was stopped"}, SC.LocalProbe(), "op")
        be1, _ = injected()
        r1 = BackendEvalRunner(WS, root, plan, vc, M, N, "g1", backend=be1, register=PREG)
        done = r1.run()
        com = r1.committed()
        aborted = list((d / "attempts").glob("*.aborted.json"))
        ok = (first["executed"] == 1 and halted and restart_refused and committed_mid == 1 and len(held) == 1 and hb_refused
              and len(rel_["closed_attempts"]) == 1 and done["committed_total"] == 4 and len(com) == 4
              and {v["worker"] for v in com.values()} == {"g0", "g1"} and len(aborted) == 1
              and (d / "claims" / f"{held[0]}.lock.released-1").exists())
        self.assertTrue(check("N04", "worker failure: a GPU that disappears halts the worker BEFORE the next episode (nothing "
                                     "committed for that unit, claim kept); an expired heartbeat cannot release it; an "
                                     "operator attestation naming host and pid releases it, closing only the dead worker's "
                                     "attempt; a different approved worker (same model, worker-independent binding) resumes "
                                     "and completes the plan exactly once", ok,
                              {"first": first, "released": rel_, "resume": done}))

    def test_n05_preservation(self):
        diff = subprocess.run(["git", "-C", str(WS), "diff", "--name-only", "HEAD"], capture_output=True, text=True).stdout.split()
        allowed = ("src/analysis/rq2_analysis.py", "src/analysis/archival.py", "src/experiment/", "src/production/",
                   "scripts/m7d/", "tests/m7d/", "results/m7d/", "results/m7c/postcommit-native/",
                   "protocol/RQ2_ORCHESTRATION_AND_ANALYSIS_SPEC.md", "audits/M7D_ANALYSIS_ORCHESTRATION_REPORT.md",
                   "manifests/M7D_PACKAGE.json", "docs/RQ2_M7E_RUNBOOK.md")
        untracked = [l[3:] for l in subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--untracked-files=all"],
                                                   capture_output=True, text=True).stdout.splitlines() if l.startswith("?? ")]
        outside = [u for u in untracked if not u.startswith(allowed)]
        sys.path.insert(0, str(WS / "scripts" / "m7c"))
        import build_package_manifest as B7C
        m7c_ok = B7C.current()["identity_sha256"] == jload("manifests/M7C_PACKAGE.json")["identity_sha256"]
        from pilot import code_identity as CI
        bundle = jload("manifests/RQ1_BRIDGE_BUNDLE.json")
        rq1 = WS.parent / "experiment" / "rq1-protocol-migration" / "src"
        rq1_same = all(hashlib.sha256((rq1 / k).read_bytes()).hexdigest() == v for k, v in bundle["files"].items())
        reg_blob = subprocess.run(["git", "-C", str(WS), "rev-parse", "HEAD:manifests/RQ2_APPROVALS.json"], capture_output=True,
                                  text=True).stdout.strip()
        reg_now = subprocess.run(["git", "-C", str(WS), "hash-object", "--no-filters", str(WS / "manifests/RQ2_APPROVALS.json")],
                                 capture_output=True, text=True).stdout.strip()
        ok = (diff == [] and outside == [] and m7c_ok and CI.compare(CI.current_identity(WS), CI.load_manifest(WS)) == []
              and rq1_same and not ORIG_HERMES.exists() and jload("manifests/RQ2_APPROVALS.json")["approvals"] == []
              and reg_blob == reg_now)
        self.assertTrue(check("N05", "historical evidence intact: no tracked file differs from the M7C commit (M7D only adds "
                                     "files, all in M7D locations); the committed M7C package and the amended pilot identity "
                                     "verify; RQ1 sources equal the bundle; the approvals register is still empty; the real "
                                     "~/.hermes was never created", ok, {"diff": diff[:10], "outside": outside[:10]}))


if __name__ == "__main__":
    unittest.main()
