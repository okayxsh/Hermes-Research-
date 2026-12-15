"""M7E integration with GENUINE Hermes 0.22.5: the PRODUCTION live-stream lifecycle (StageBackend 'streams' +
LiveStreamRunnerE over the committed M7B StreamRunner) and the production evaluation wiring (BackendEvalRunnerE), all
with INJECTED transport/measurement/environment (structurally synthetic), the offline scripted client, no network.
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.
Run: scripts/m7e/run_tests.py <out> --hermes test_m7e_native"""
import hashlib, json, os, subprocess, sys, unittest
from pathlib import Path

from corpus import library_state as LS
from corpus.condition_builder import NativeHermes, StateBuilder
from evaluation import plan as P
from experiment.controller import ExperimentConfig
from experiment.controller_e import ExperimentE
from pilot.model_adapter import hermes_config_yaml
from production import synthetic_transport as ST
from production.backends import WorkerHalt
from production.eval_runner_e import BackendEvalRunnerE
from production.live_streams import LiveStreamRunnerE
from streams import stream_guard as G
from streams.episodes import InjectedInterruption
from streams.schedule import StreamConfig
from streams.stream_runner import StreamError

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7E_RUNTIME"])
ORIG_HERMES = Path(os.environ["RQ2_ORIG_HOME"]) / ".hermes"
RESULTS = []
CORPUS = LS.Corpus.load(WS)
REH = "scripts/m7e/configs/rehearsal"
EXP = json.loads((WS / REH / "experiment.json").read_text(encoding="utf-8"))
EXP = {**EXP, "experiment_id": "m7e-native"}
N = NativeHermes()
SCFG = LS.StateConfig.from_dict(json.loads((WS / EXP["configs"]["state"]).read_text(encoding="utf-8")), CORPUS)
M = StateBuilder(WS, RT / "m7a", CORPUS, SCFG, N)
BUDGETS = {"action_limit": 6, "max_iterations": 12}
S = {}


def check(tid, desc, ok, detail=None, kind="native-hermes"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def sconf(**k):
    d = json.loads((WS / REH / "stream.json").read_text(encoding="utf-8"))
    return StreamConfig({**d, "replicates": 1, **k})


def full_state():
    if "full" not in S:
        ex = ExperimentE(WS, RT, ExperimentConfig(EXP, {"approvals": []}), builder=M, native=N, corpus=CORPUS,
                         register={"approvals": []})
        ex.bind()
        ex.build_base_states()
        S["ex"] = ex
        S["full"] = M.store.load(ex._states("base_states")["FULL"])
    return S["full"]


def runner(name, state=None, worker="g0", **cfg):
    be, w, reg, st = ST.backend(WS, "streams", worker, RT / "workers" / name / worker, state)
    m, u = full_state()
    rn = LiveStreamRunnerE(WS, RT / "live" / name, CORPUS, sconf(**cfg), 0, N, m, u, backend=be, budgets=BUDGETS)
    return rn, be, st


def chain(rn):
    return [json.loads(p.read_bytes()) for p in sorted((rn.dir / "checkpoints").glob("ckpt-*.json"))]


class Native(unittest.TestCase):
    def test_e01_live_stream_lifecycle(self):
        rn, be, st = runner("e01")
        out = rn.run()
        ck = chain(rn)
        cfg_ok = (rn.home / "config.yaml").read_bytes() == hermes_config_yaml(be.endpoint, ("rq2-alfworld", "rq2-library-guard")).encode()
        bind = json.loads((rn.dir / "BINDING.json").read_bytes())
        tasks = [c for c in ck if c.get("kind") == "task"]
        passes = [c for c in ck if c.get("kind") == "pass"]
        views = []
        for c in ck:
            u = json.loads(c["usage_json"])
            views.append(sum(int(r.get("view_count") or 0) for r in u.values()))
        times = [c["t"] for c in ck]
        term = json.loads((rn.dir / "terminal-native-record.json").read_bytes())
        S["e01_terminal"] = (rn.dir / "terminal-native-record.json").read_bytes()
        ok = (out["status"] == "completed" and cfg_ok and b"ollama_num_ctx: 65536" in (rn.home / "config.yaml").read_bytes()
              and bind.get("home_config_sha256") == hashlib.sha256((rn.home / "config.yaml").read_bytes()).hexdigest()
              and len(tasks) >= 2 and passes and all(t["episode"]["mode"] == "agent-live" for t in tasks)
              and all(t["episode"]["selection"] == "scripted-mock (SYNTHETIC)" for t in tasks)
              and all(t["episode"]["backend"]["synthetic"] for t in tasks)
              and views == sorted(views) and views[-1] > 0 and times == sorted(times)
              and sum(term["provenance"]["native_view_events_by_skill"].values()) > 0 and st["posts"] == 1)
        self.assertTrue(check("E01", "production live stream (StageBackend streams + LiveStreamRunnerE over the committed "
                                     "M7B lifecycle) with injected transport: the stream home carries the evaluation homes' "
                                     "model/context keys (ollama_num_ctx 65536) bound by hash; genuine Hermes episodes per "
                                     "demand event in virtual-time order with native curator passes between them; native "
                                     "skill usage accumulates across episodes; every episode says agent-live and names its "
                                     "(synthetic) selection and backend", ok,
                              {"tasks": len(tasks), "passes": len(passes), "views": views[-3:], "posts": st["posts"]}))

    def test_e02_crash_recovery_preserves_committed_activity(self):
        rn, be, st = runner("e02")
        first_task = next(e for e in rn.sched["events"] if e["kind"] == "task")
        second = [e for e in rn.sched["events"] if e["kind"] == "task"][1]
        try:
            rn.run(fail={"point": "after-episode", "event_id": second["event_id"]})
            crashed = False
        except InjectedInterruption:
            crashed = True
        before = chain(rn)
        rn2, _, _ = runner("e02", worker="g1")
        out = rn2.run(recover_lock=True)
        after = chain(rn2)
        att = (rn2.dir / "attempts.jsonl").read_text(encoding="utf-8") if (rn2.dir / "attempts.jsonl").exists() else \
            "".join(p.read_text(encoding="utf-8") for p in sorted(rn2.dir.glob("attempts*")) if p.is_file())
        same = (rn2.dir / "terminal-native-record.json").read_bytes() == S.get("e01_terminal")
        ok = (crashed and first_task["event_id"] in {c.get("event_id") for c in before}
              and after[:len(before)] == before and out["status"] == "completed" and out["resume"]["aborted_attempts"]
              and "aborted" in json.dumps(out["attempts"]) and same)
        self.assertTrue(check("E02", "live-stream crash after an episode (before its commit): resume by another worker "
                                     "restores the last committed checkpoint, keeps every committed event byte-identical, "
                                     "records the interrupted attempt as aborted and reaches the same terminal record as the "
                                     "uninterrupted stream", ok, {"aborted": out["resume"].get("aborted_attempts"),
                                                                  "same_terminal": same}))

    def test_e03_tampering_stops_resume(self):
        rn, be, st = runner("e03")
        rn.run(stop_after_events=1)
        cfgp = rn.home / "config.yaml"
        orig = cfgp.read_bytes()
        cfgp.write_bytes(orig.replace(b"ollama_num_ctx: 65536", b"ollama_num_ctx: 4096"))
        try:
            runner("e03")[0].run()
            cfg_refused = False
        except StreamError as e:
            cfg_refused = "config.yaml" in str(e)
        cfgp.write_bytes(orig)
        ck = sorted((rn.dir / "checkpoints").glob("ckpt-*.json"))[-1]
        cb = ck.read_bytes()
        ck.write_bytes(cb.replace(b'"usage_sha256": "', b'"usage_sha256": "0'))
        try:
            runner("e03")[0].run()
            ckpt_refused = False
        except StreamError as e:
            ckpt_refused = "checkpoint" in str(e).lower()
        ck.write_bytes(cb)
        out = runner("e03")[0].run()
        ok = cfg_refused and ckpt_refused and out["status"] == "completed"
        self.assertTrue(check("E03", "a changed stream-home config (served context) or a corrupted checkpoint makes the resume "
                                     "refuse; after both are restored the stream resumes and completes", ok,
                              {"cfg_refused": cfg_refused, "ckpt_refused": ckpt_refused}))

    def test_e04_unauthorised_mutation_stops_stream(self):
        rn, be, st = runner("e04")

        def rogue(home, ev):
            p = sorted((Path(home) / "skills").glob("*/SKILL.md"))[0]
            p.write_text(p.read_text(encoding="utf-8") + "\nrogue edit\n", encoding="utf-8")
        try:
            rn.run(mutate=rogue)
            stopped = False
        except G.StreamViolation:
            stopped = (rn.dir / "STOPPED").exists()
        try:
            runner("e04")[0].run(recover_lock=True)
            restart_refused = False
        except StreamError as e:
            restart_refused = "STOPPED" in str(e)
        ok = stopped and restart_refused
        self.assertTrue(check("E04", "an unauthorised skill mutation during a live episode STOPS the stream (rolled back, "
                                     "never committed) and the stopped stream cannot be restarted", ok))

    def test_e05_gpu_loss_halts_then_another_worker_recovers(self):
        rn, be, st = runner("e05", state={"loaded": False, "gpu_present": True, "posts": 0, "vanish_at": 4})
        try:
            rn.run()
            halted = False
        except WorkerHalt:
            halted = not (rn.dir / "STREAM.lock").exists()
        committed = len(chain(rn))
        rn2, be2, st2 = runner("e05", worker="g1")
        out = rn2.run()
        ok = halted and committed >= 2 and out["status"] == "completed" and out["resume"]["aborted_attempts"]
        self.assertTrue(check("E05", "a GPU that disappears mid-stream halts the worker BEFORE the next episode (nothing "
                                     "committed for it, lock released, attempt left for the resume to abort); another "
                                     "approved worker resumes from the last checkpoint and completes the stream", ok,
                              {"committed_before_halt": committed, "aborted": out["resume"]["aborted_attempts"]}))

    def test_e06_production_eval_wiring(self):
        full_state()
        ex = S["ex"]
        vc = P.EvalConfig(json.loads((WS / EXP["configs"]["valuation"]).read_text(encoding="utf-8")))
        plan = P.build_plan(vc, P.synthetic_tasks("valuation", 1)[:1], ex.catalog("valuation"))
        be, w, reg, st = ST.backend(WS, "valuation", "g0", RT / "workers" / "e06" / "g0")
        rn = BackendEvalRunnerE(WS, RT / "e06-eval", plan, vc, M, N, "g0", backend=be, register=reg)
        s = rn.run()
        recs = list(rn.committed().values())
        wrong, *_ = ST.backend(WS, "streams", "g1", RT / "workers" / "e06" / "g1")
        g_wrong = BackendEvalRunnerE(WS, RT / "e06-wrong", plan, vc, M, N, "g1", backend=wrong, register=reg).gates()
        bad, *_ = ST.backend(WS, "valuation", "g2", RT / "workers" / "e06" / "g2", {"loaded": False, "gpu_present": True,
                                                                                    "posts": 0, "digest": "b" * 64})
        g_digest = BackendEvalRunnerE(WS, RT / "e06-digest", plan, vc, M, N, "g2", backend=bad, register=reg).gates()
        hp = {**plan, "kind": "heldout", "tasks": [{"task_id": "valid_unseen:pick_and_place_simple-A-None-B-1/trial_x",
                                                     "family": "pick_and_place", "template": "t", "floorplan": "FloorPlan1"}]}
        hbe, *_ = ST.backend(WS, "heldout", "g3", RT / "workers" / "e06" / "g3")
        hr = BackendEvalRunnerE(WS, RT / "e06-h", plan, vc, M, N, "g3", backend=hbe, register=reg)
        hr.plan = hp
        g_h = hr.gates()
        ok = (s["committed_total"] == 4 and all(r["provenance"]["backend"]["synthetic"] for r in recs)
              and any("does not match" in e for e in g_wrong) and any("digest" in e for e in g_digest)
              and any("non-injected production backend" in e for e in g_h)
              and any("no held-out authorisation" in e for e in g_h))
        self.assertTrue(check("E06", "production evaluation wiring (BackendEvalRunnerE + StageBackend valuation, injected): "
                                     "genuine episodes commit with synthetic provenance; a streams-stage backend on a "
                                     "valuation plan, a served digest different from the approved one, and a real held-out "
                                     "plan without a non-injected backend and an issued authorisation are all refused before "
                                     "any episode", ok, {"wrong_stage": g_wrong[:1], "digest": g_digest[:1], "heldout": g_h[:3]}))

    def test_e07_preservation(self):
        diff = subprocess.run(["git", "-C", str(WS), "diff", "--name-only", "HEAD"], capture_output=True, text=True).stdout.splitlines()
        import importlib.util
        spec = importlib.util.spec_from_file_location("b7e_e07", WS / "scripts" / "m7e" / "build_package_manifest.py")
        B7E = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(B7E)
        own = set(B7E.FILES) | {"README.md", "manifests/M7E_PACKAGE.json"}     # M7E is committed: its own files may change
        sys.path.insert(0, str(WS / "scripts" / "m7d"))
        import build_package_manifest as B7D
        m7d_ok = B7D.current()["identity_sha256"] == json.loads((WS / "manifests/M7D_PACKAGE.json").read_text(encoding="utf-8"))["identity_sha256"]
        from pilot import code_identity as CI
        bundle = json.loads((WS / "manifests/RQ1_BRIDGE_BUNDLE.json").read_text(encoding="utf-8"))
        rq1 = WS.parent / "experiment" / "rq1-protocol-migration" / "src"
        rq1_same = all(hashlib.sha256((rq1 / k).read_bytes()).hexdigest() == v for k, v in bundle["files"].items())
        reg = json.loads((WS / "manifests/RQ2_APPROVALS.json").read_text(encoding="utf-8"))
        ok = (all(f in own or f.startswith("docs/") for f in diff) and m7d_ok
              and CI.compare(CI.current_identity(WS), CI.load_manifest(WS)) == [] and rq1_same
              and reg["approvals"] == [] and not ORIG_HERMES.exists() and os.environ.get("RQ1_VALID_UNSEEN_ACCESS") is None)
        self.assertTrue(check("E07", "historical evidence intact: no tracked file differs from the last commit except M7E-owned "
                                     "files (its package list), documentation and the README; the M7D package and the pilot "
                                     "identity verify; RQ1 sources equal the bundle; the approvals register is empty; "
                                     "~/.hermes was never created; the RQ1 valid_unseen purpose variable is unset", ok,
                              {"diff": diff[:20]}))


if __name__ == "__main__":
    unittest.main()
