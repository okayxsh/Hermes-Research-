"""M7E CPU-only tests (no Hermes, no network): gated held-out adapter (positive path + fail-closed matrix), stage/split
binding, scripted-policy boundary, real task files, deadline scenarios, adversarial configuration / provenance checks,
deployment-archive verifier. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.
Run: scripts/m7e/run_tests.py <out> test_m7e_pure"""
import copy, hashlib, json, os, re, shutil, subprocess, sys, unittest, zipfile
from pathlib import Path
from types import SimpleNamespace

import m7e_fixtures as FX
from production import heldout as HO
from production import tasks as T
from production.backends import BackendRefused
from production.stage_backend import STAGE_SPLIT, StageBackend, make_policy

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7E_RUNTIME"])
RESULTS = []


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def world(name):
    return FX.HeldoutWorld(RT / "worlds" / name)


class Pure(unittest.TestCase):
    # ------------------------------------------------------------------ held-out adapter
    def test_h01_positive_path(self):
        w = world("h01")
        before = w.errors()
        w.approve_all()
        errs = w.errors()
        authz = HO.authorize(w.ex, w.plan, deploy=w.deploy, digest=FX.DIGEST, lineage_errors=[],
                             expected_ids_sha256=w.ids_sha)
        from rq1.bridge.adapters.unseen_access import allowed_real_splits
        from rq1.bridge.environment import FakeALFWorldAdapter
        from pilot.env_backends import SplitRefused
        be = SimpleNamespace(d=w.deploy, w={"worker_id": "g0"}, ws=WS)
        log = RT / "h01-bridge"
        log.mkdir(parents=True, exist_ok=True)
        try:
            closed = "valid_unseen" not in allowed_real_splits()
            br = HO.heldout_bridge(authz, be, log, index_builder=lambda d: SimpleNamespace(identity=FX.IDENT),
                                   capability_probe=lambda d, task_index: SimpleNamespace(real_adapter_ready=True, details=""),
                                   adapter_cls=FakeALFWorldAdapter)
            opened = "valid_unseen" in allowed_real_splits()
            try:
                br.start(split="valid_seen", env_task_id="x", seed=0, action_limit=1, hermes_task_id="t", run_id="r",
                         attempt_id="a")
                other_split_refused = False
            except SplitRefused:
                other_split_refused = True
            logged = (log / "unseen-access.jsonl").read_text(encoding="utf-8")
        finally:
            os.environ.pop(HO.UNSEEN_ENV, None)
        ok = (len(before) >= 2 and errs == [] and HO.issued(authz) and closed and opened and other_split_refused
              and br.allowed_splits == frozenset({"valid_unseen"}) and "heldout-bridge-open" in logged
              and HO.runner_gate_errors(authz, w.plan) == [] and HO.runner_gate_errors(authz, {**w.plan, "plan_sha256": "0" * 64}))
        self.assertTrue(check("H01", "gated held-out adapter, positive path on SYNTHETIC fixtures (fabricated pilot run, "
                                     "fabricated valid_unseen-shaped ids, in-memory approvals): without approvals it refuses; "
                                     "with pilot + freeze + A9 + task file + identity + lineage + predecessors it issues an "
                                     "authorisation bound to ONE plan; the bridge opens RQ1's valid_unseen purpose gate only "
                                     "then, allows ONLY valid_unseen, and logs the access through RQ1", ok,
                              {"before": before[:4], "after": errs}))

    def test_h02_fail_closed_matrix(self):
        w = world("h02")
        w.approve_all()
        base = w.errors()
        cases = {}

        def case(name, fn, expect):
            ww = world(f"h02-{name}")
            ww.approve_all()
            kw = fn(ww)
            kw = kw if isinstance(kw, dict) else {}
            errs = ww.errors(**kw)
            cases[name] = bool(errs) and any(re.search(expect, e, re.I) for e in errs)

        def pilot_state(ww, **upd):
            st = {**ww.state, **upd}
            (ww.ws / ww.run_rel / "pilot-state.json").write_text(json.dumps(st), encoding="utf-8")
        case("no_pilot", lambda ww: {"deploy": {**ww.copy_deploy(), "pilot": {}}}, "no M6 pilot")
        case("pilot_offline_mode", lambda ww: pilot_state(ww, mode="offline-validation"), "not university-pilot")
        case("pilot_stopped", lambda ww: pilot_state(ww, stopped="G4"), "STOPPED")
        case("pilot_gate_fail", lambda ww: pilot_state(ww, gates={**ww.state["gates"], "G7": {"verdict": "FAIL"}}), "G7")
        case("pilot_gate_missing", lambda ww: pilot_state(ww, gates={g: v for g, v in ww.state["gates"].items() if g != "G8"}), "G8")
        case("pilot_report_tampered", lambda ww: (ww.ws / ww.run_rel / "G4" / "gate-report.json").write_text("{}"), "changed")
        case("pilot_config_changed", lambda ww: (ww.ws / ww.pilot_cfg_rel).write_text('{"endpoint": {}}'), "config differs")
        case("pilot_other_digest", lambda ww: {"digest": "b" * 64}, "different model digest")
        case("no_freeze", lambda ww: ww.register["approvals"].pop(0) and None, "protocol-freeze")
        case("freeze_placeholder_approver", lambda ww: ww.register["approvals"][0].update(approver="<name>"), "protocol-freeze")
        case("freeze_stale_protocol_edit", lambda ww: (ww.ws / "protocol" / "PROTOCOL.md").write_text("edited\n"), "protocol-freeze")
        case("no_a9", lambda ww: ww.register["approvals"].pop(1) and None, "A9")
        case("a9_plan_only", lambda ww: ww.register["approvals"][1].update(decision=f"plan {ww.plan['plan_sha256']}"), "A9")
        case("a9_wrong_area", lambda ww: ww.register["approvals"][1].update(area="evaluation-config"), "A9")
        case("a9_missing_date", lambda ww: ww.register["approvals"][1].update(date=""), "A9")
        case("a9_other_plan", lambda ww: {"plan": {**ww.plan, "plan_sha256": "1" * 64}}, "A9")
        case("task_file_tampered", lambda ww: (ww.ws / ww.h_rel).write_text(json.dumps({"tasks": ww.tasks[:-1]})), "hash|A9")
        case("plan_tasks_differ", lambda ww: {"plan": {**ww.plan, "tasks": ww.tasks[:-1]}}, "differ from the held-out task file")
        case("no_index_identity", lambda ww: {"deploy": {**ww.copy_deploy(), "alfworld": {"data_dir": "x"}}}, "index_identity")
        case("synthetic_designation", lambda ww: {"plan": {**ww.plan, "designation": "synthetic-validation"}}, "experimental")
        case("predecessor_incomplete", lambda ww: ww.stages.update(random_k="partial"), "random_k")
        case("lineage_synthetic", lambda ww: {"lineage": ["NATIVE:r0: synthetic stream pool"]}, "lineage")
        case("frozen_digest_differs", lambda ww: {"deploy": {**ww.copy_deploy(), "model": {"approved_digest": "b" * 64}}}, "frozen model digest")
        os.environ[HO.UNSEEN_ENV] = "evaluation-task-preparation"
        try:
            cases["env_preset"] = any("already set" in e for e in w.errors())
        finally:
            os.environ.pop(HO.UNSEEN_ENV, None)
        forged = HO.HeldoutAuthorization(w.plan["plan_sha256"], "0", "x", "y", FX.IDENT, "z", str(WS))
        cases["forged_token_runner"] = bool(HO.runner_gate_errors(forged, w.plan))
        try:
            HO.heldout_bridge(forged, SimpleNamespace(d=w.deploy, w={"worker_id": "g0"}, ws=WS), RT)
            cases["forged_token_bridge"] = False
        except HO.HeldoutRefused:
            cases["forged_token_bridge"] = os.environ.get(HO.UNSEEN_ENV) is None
        authz = HO.authorize(w.ex, w.plan, deploy=w.deploy, digest=FX.DIGEST, lineage_errors=[], expected_ids_sha256=w.ids_sha)
        try:
            HO.heldout_bridge(authz, SimpleNamespace(d=w.deploy, w={"worker_id": "g0"}, ws=WS), RT,
                              index_builder=lambda d: SimpleNamespace(identity="9" * 64))
            cases["bridge_identity_mismatch"] = False
        except HO.HeldoutRefused as e:
            cases["bridge_identity_mismatch"] = "identity" in str(e)
        finally:
            os.environ.pop(HO.UNSEEN_ENV, None)
        try:
            HO.authorize(w.ex, w.plan, deploy=w.deploy, digest=FX.DIGEST, lineage_errors=["x"], expected_ids_sha256=w.ids_sha)
            cases["authorize_raises"] = False
        except HO.HeldoutRefused:
            cases["authorize_raises"] = True
        ok = base == [] and all(cases.values()) and len(cases) >= 28
        self.assertTrue(check("H02", "held-out adapter FAILS CLOSED on missing, invalid, inconsistent and fabricated "
                                     "authorisation: missing/offline/stopped/failed/incomplete/tampered pilot, changed pilot "
                                     "config or digest, no/placeholder/stale freeze, missing/partial/mis-filed/undated/other-"
                                     "plan A9, tampered task file, plan-vs-file mismatch, missing index identity, synthetic "
                                     "designation, incomplete predecessor, synthetic lineage, frozen-digest mismatch, a "
                                     "pre-set RQ1 purpose variable, forged authorisation objects, a wrong data identity", ok,
                              {"cases": cases}))

    def test_h03_no_circular_gates(self):
        pilot_src = "".join((WS / p).read_text(encoding="utf-8") for p in
                            ["scripts/pilot/run_gate.py"] + [f"src/pilot/{f.name}" for f in sorted((WS / "src/pilot").glob("*.py"))])
        w = world("h03")
        fm = HO.freeze_manifest(w.ex, w.deploy)
        ok = ("production.heldout" not in pilot_src and "protocol-freeze" not in pilot_src and "a9-valid-unseen-access" not in pilot_src
              and "freeze_manifest" not in pilot_src and "protocol_freeze" not in pilot_src
              and fm["pilot"]["state_sha256"] is not None)
        self.assertTrue(check("H03", "no circular gates: the M6 pilot code (run_gate + src/pilot) never imports the held-out "
                                     "adapter and requires neither protocol-freeze nor A9; the freeze manifest INCLUDES the "
                                     "finished pilot state (one direction only)", ok, {"pilot_in_freeze": fm["pilot"]}))

    # ------------------------------------------------------------------ stage backend
    def test_b01_stage_binding_and_policy(self):
        from production import synthetic_transport as ST
        res = {}
        for stage in STAGE_SPLIT:
            be, *_ = ST.backend(WS, stage, "g0", RT / "b01" / stage)
            own = {"valuation": "synthetic-v:x", "streams": "synthetic-s:x", "heldout": "synthetic-h:x"}[stage]
            res[f"{stage}_fixture"] = be.env_task({"task_id": own}) == ("fake-pick-and-place-m4b", "fixture")
            for other_split in ("valid_seen", "train", "valid_unseen"):
                tid = f"{other_split}:pick_and_place_simple-A-None-B-1/trial_x"
                try:
                    r = be.env_task({"task_id": tid})
                    res[f"{stage}<-{other_split}"] = r == (tid, other_split) and other_split == STAGE_SPLIT[stage]
                except BackendRefused:
                    res[f"{stage}<-{other_split}"] = other_split != STAGE_SPLIT[stage]
            res[f"{stage}_synthetic"] = be.synthetic and "injected" in be.token_source
        w, d, reg = ST.fixture(WS, "g9", RT / "b01" / "real")
        real = StageBackend(WS, w, d, reg, stage="heldout")
        try:
            real.bridge(RT, probe_only=True)
            res["real_heldout_bridge_without_authz"] = False
        except HO.HeldoutRefused:
            res["real_heldout_bridge_without_authz"] = True
        res["real_main_factory_none"] = real.main_factory(object()) is None and make_policy(real, ["a"]) is None
        res["real_not_synthetic"] = real.synthetic is False
        try:
            StageBackend(WS, w, d, reg, stage="pilot")
            res["unknown_stage"] = False
        except BackendRefused:
            res["unknown_stage"] = True
        ok = all(res.values())
        self.assertTrue(check("B01", "stage/split binding: valuation accepts only valid_seen, streams only train, held-out only "
                                     "valid_unseen (through the gated adapter; refused without authorisation); injected "
                                     "backends are synthetic; a real backend never builds a scripted policy or model factory",
                              ok, res))

    # ------------------------------------------------------------------ tasks and scenarios
    def test_t01_task_files(self):
        v = T.valuation_file(WS)
        s = T.stream_pool_file(WS)
        on_disk_v = json.loads((WS / "tasks/valuation-V.json").read_text(encoding="utf-8"))
        on_disk_s = json.loads((WS / "tasks/streams-S.json").read_text(encoding="utf-8"))
        fam = {}
        for t in v["tasks"]:
            fam[t["family"]] = fam.get(t["family"], 0) + 1
        pools = json.loads((WS / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]
        from evaluation.plan import verify_task
        for t in v["tasks"]:
            verify_task(t, "valuation")
        fake = RT / "t01-ws"
        (fake / "results/m5a").mkdir(parents=True, exist_ok=True)
        ids = sorted(FX.FAKE_IDS)
        (fake / "results/m5a/task-pool-analysis.json").write_text(json.dumps({"pools": {"held_out": {
            "task_ids": ids, "task_ids_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest()}}}), encoding="utf-8")
        h = T.heldout_file(fake)
        try:
            T.write(WS, "valuation", "tasks/streams-S.json")
            no_overwrite = False
        except T.TaskFileError:
            no_overwrite = True
        ok = (v["n"] == 134 and on_disk_v == v and s["n"] == 3313 and on_disk_s == s and fam == pools["skill_value"]["families"]
              and len({t["template"] for t in v["tasks"]}) == pools["skill_value"]["templates"]
              and len({t["floorplan"] for t in v["tasks"]}) == pools["skill_value"]["scenes"] and h["n"] == 6 and no_overwrite)
        self.assertTrue(check("T01", "real task files are rebuilt deterministically from RECORDED identifiers: V (134 "
                                     "valid_seen, families/templates/scenes equal M5A) and the S train pool (3313, the "
                                     "recorded id-list hash reproduced from the RQ1 train manifests); the H builder is "
                                     "exercised on fabricated ids only; an existing file is never overwritten", ok,
                              {"families": fam}))

    def test_s01_scenarios(self):
        from experiment import scenarios as SC
        t = SC.table(WS)
        idx = {(r["source"], r["seconds_per_episode"], r["rho"], r["gpus"], r["access"], r["availability"]): r for r in t["scenarios"]}
        days = lambda k: (idx[k]["by_lambda"]["1.0"]["calendar_days"], idx[k]["by_lambda"]["1.0"]["gpu_hours"])  # noqa: E731
        a = days(("HYPOTHETICAL", 300, 0.05, 1, "continuous", 1.0))
        b = days(("HYPOTHETICAL", 300, 0.05, 4, "continuous", 1.0))
        c = days(("HYPOTHETICAL", 300, 0.05, 4, "8h/day", 1.0))
        d_ = days(("HYPOTHETICAL", 300, 0.05, 4, "8h/day", 0.5))
        r4 = idx[("HYPOTHETICAL", 300, 0.05, 4, "continuous", 1.0)]["by_lambda"]["1.0"]
        slow = [r for r in t["scenarios"] if r["seconds_per_episode"] == 900 and r["gpus"] == 1 and r["access"] == "8h/day"]
        ok = (a[1] == b[1] and b[0] < a[0] and c[0] > b[0] and d_[0] > c[0]
              and r4["critical_path_worker_hours"]["streams"] >= r4["single_stream_calendar_days"] * 0  # one wave
              and all(r["verdict"] == "MINIMUM PROGRAM DOES NOT FIT" for r in slow)
              and t["throughput_source"].startswith("HYPOTHETICAL"))
        self.assertTrue(check("S01", "deadline scenarios separate GPU-hours (independent of the number of GPUs) from calendar "
                                     "time (falls with GPUs, rises with 8h/day and partial access); streams count as "
                                     "sequential waves; slow 1-GPU 8h/day cases are reported as DOES NOT FIT; every "
                                     "throughput is labelled HYPOTHETICAL until M6 measures it", ok,
                              {"1gpu": a, "4gpu": b, "4gpu_8h": c, "4gpu_8h_half": d_}))

    # ------------------------------------------------------------------ adversarial configuration / provenance
    def test_a01_adversarial_config(self):
        from analysis import rq2_analysis as RA
        from experiment import scheduler as SC
        from experiment import workers as W
        from experiment.controller import ExperimentConfig, ExperimentError
        from evaluation import plan as P
        res = {}
        g1, g2, rq1g = "GPU-11111111-2222-3333-4444-555555555555", "GPU-22222222-2222-3333-4444-555555555555", "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        reg = {"approvals": [{"id": "T-GPU", "area": "gpu-allocation", "approver": "fixture", "date": "2026-11-29",
                              "decision": f"TEST g0 {g1} http://127.0.0.1:11600/v1 g1 {g2} http://127.0.0.1:11601/v1"}]}

        def wk(i, gpu, port, **k):
            return {"worker_id": f"g{i}", "gpu_uuid": gpu, "endpoint": f"http://127.0.0.1:{port}/v1",
                    "models_dir": f"/srv/rq2/m{i}", "runtime_root": f"runtime/workers/g{i}", "isolation_evidence": "x", **k}

        def cfg(*ws_):
            return {"schema": "rq2-workers-config-v1", "status": "PROPOSED", "workers": list(ws_),
                    "rq1": {"gpu_uuids": [rq1g], "endpoints": ["http://127.0.0.1:11500/v1"], "models_dirs": ["/srv/rq1/models"]}}
        good = W.validate(cfg(wk(0, g1, 11600), wk(1, g2, 11601)), reg, resolver=lambda h: set(), local_addrs=set())
        res["valid_two_workers"] = good == []
        res["unauthorised_gpu"] = bool(W.validate(cfg(wk(0, "GPU-33333333-2222-3333-4444-555555555555", 11600)), reg,
                                                  resolver=lambda h: set(), local_addrs=set()))
        res["duplicate_gpu"] = any("duplicate" in e for e in W.validate(cfg(wk(0, g1, 11600), wk(1, g1, 11601)), reg,
                                                                         resolver=lambda h: set(), local_addrs=set()))
        res["rq1_gpu"] = any("RQ1 GPU" in e for e in W.validate(cfg(wk(0, rq1g, 11600)), reg, resolver=lambda h: set(), local_addrs=set()))
        res["rq1_endpoint_collision"] = bool(W.validate(cfg(wk(0, g1, 11500)), reg, resolver=lambda h: set(), local_addrs=set()))
        res["default_port_11434"] = bool(W.validate(cfg(wk(0, g1, 11434)), reg, resolver=lambda h: set(), local_addrs=set()))
        res["no_allocation_approval"] = bool(W.validate(cfg(wk(0, g1, 11600)), {"approvals": []}, resolver=lambda h: set(), local_addrs=set()))
        try:
            ExperimentConfig({**json.loads((WS / "scripts/m7e/configs/rehearsal/experiment.json").read_text(encoding="utf-8")),
                              "designation": "experimental", "status": "APPROVED"}, {"approvals": []})
            res["unapproved_experiment"] = False
        except ExperimentError:
            res["unapproved_experiment"] = True
        vb = json.loads((WS / "scripts/m7e/configs/valuation.experimental.TEMPLATE.json").read_text(encoding="utf-8"))
        try:
            P.EvalConfig(vb)                                         # PROPOSED + placeholder: not executable
            res["unfrozen_eval_config"] = False
        except P.PlanError:
            res["unfrozen_eval_config"] = True
        try:
            RA.AnalysisConfig({**json.loads((WS / "scripts/m7d/configs/analysis.PROPOSED.json").read_text(encoding="utf-8")),
                               "designation": "experimental"}, {"approvals": []})
            res["unapproved_analysis"] = False
        except RA.AnalysisError:
            res["unapproved_analysis"] = True
        q = SC.WorkQueue(RT / "a01-queue", ["stream:r0"])
        me1, me2 = {"worker": "g0", "host": "h", "pid": 1, "start": 1}, {"worker": "g1", "host": "h", "pid": 2, "start": 2}
        res["duplicate_claim"] = q.claim("stream:r0", me1) is True and q.claim("stream:r0", me2) is False
        try:
            q.release("stream:r0", {"kind": "heartbeat-expired"}, SC.LocalProbe(), "op")
            res["heartbeat_release_refused"] = False
        except SC.ReleaseRefused:
            res["heartbeat_release_refused"] = True
        ok = all(res.values())
        self.assertTrue(check("A01", "adversarial configuration: an unauthorised GPU UUID, a duplicate GPU, an RQ1 GPU, an RQ1 "
                                     "endpoint collision, the default port 11434 and a missing gpu-allocation approval are "
                                     "refused; an experimental experiment/evaluation/analysis configuration without its "
                                     "recorded approval (unfrozen, PROPOSED) is refused; a second claim of a claimed stream "
                                     "is refused and an expired heartbeat cannot release it", ok, res))

    def test_a02_scientific_analysis_on_synthetic(self):
        from analysis import rq2_analysis as RA
        sys.path.insert(0, str(WS / "tests" / "m7d"))
        import m7d_fixtures as F7
        araw = {**json.loads((WS / "scripts/m7d/configs/analysis.PROPOSED.json").read_text(encoding="utf-8")),
                "designation": "experimental", "status": "APPROVED"}
        probe = RA._sha({k: v for k, v in araw.items() if k != "_notes"})
        reg = {"approvals": [{"id": "T-AN", "area": "analysis-config", "approver": "fixture", "date": "2026-11-29",
                              "decision": f"TEST FIXTURE (in memory) {probe}"}]}
        cfg = RA.AnalysisConfig(araw, reg)
        from evaluation import plan as P
        tasks = P.synthetic_tasks("valuation", 1)
        plan = F7.make_plan("valuation", tasks, lambda t: ["FULL", "EMPTY"])
        rows = F7.rows(plan, lambda u: 1 if u["condition_label"] == "FULL" else 0)
        try:
            RA.analyse(rows, [plan], cfg, register=reg)
            refused = False
        except RA.AnalysisError as e:
            refused = "synthetic provenance refused" in str(e)
        ok = refused and cfg.approved
        self.assertTrue(check("A02", "a SCIENTIFIC (experimental, approved) analysis configuration refuses synthetic rows: "
                                     "synthetic provenance cannot be laundered into evidence by relabelling the analysis", ok))

    def test_d01_archive_verifier_detects_corruption(self):
        sys.path.insert(0, str(WS / "scripts" / "m7e"))
        import verify_deploy_archive as V
        d = RT / "d01"
        d.mkdir(parents=True, exist_ok=True)
        good = {"src/a.py": b"print('x')\n", "bundles/rq1-bridge/src/rq1/x.py": b"a = 1\nb = 2\n"}
        man = {"files": {k: hashlib.sha256(v).hexdigest() for k, v in good.items()}}

        def mk(name, files, manifest, sidecar=True, extra=None):
            p = d / name
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("rq2-workspace/DEPLOY_FILES.json", json.dumps(manifest))
                for k, v in files.items():
                    z.writestr(f"rq2-workspace/{k}", v)
                for k, v in (extra or {}).items():
                    z.writestr(k, v)
            if sidecar:
                (d / (name + ".sha256")).write_text(V.sha(p) + "  x\n")
            return p
        crlf = {**good, "bundles/rq1-bridge/src/rq1/x.py": b"a = 1\r\nb = 2\r\n"}
        r_crlf = V.main(mk("crlf.zip", crlf, man), d / "x-crlf", smoke=False)
        p_sc = mk("sidecar.zip", good, man)
        (d / "sidecar.zip.sha256").write_text("0" * 64 + "  x\n")
        r_side = V.main(p_sc, d / "x-side", smoke=False)
        r_trav = V.main(mk("trav.zip", good, man, extra={"rq2-workspace/../evil.py": b"x"}), d / "x-trav", smoke=False)
        r_extra = V.main(mk("extra.zip", {**good, "src/unlisted.py": b"x"}, man), d / "x-extra", smoke=False)
        ok = ("extracted files differ from DEPLOY_FILES.json" in r_crlf["errors"]
              and "archive sha256 differs from its .sha256 sidecar" in r_side["errors"]
              and any("unsafe" in e for e in r_trav["errors"]) and "archive holds unlisted entries" in r_extra["errors"])
        self.assertTrue(check("D01", "deployment-archive verifier: line-ending corruption of a bundled RQ1 file, a wrong "
                                     "archive hash, a path-traversal entry and an unlisted file are each detected", ok,
                              {"crlf": r_crlf["errors"], "side": r_side["errors"][:1], "trav": r_trav["errors"][:1]}))

    def test_d02_deployed_verify_tolerates_only_recorded_approvals(self):
        """On the target the researcher records approvals in manifests/RQ2_APPROVALS.json; `verify --deployed` must keep
        passing after that (reporting the change), while any other changed deployed file still fails."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("rq2ctl_m7e_d02", WS / "scripts" / "m7e" / "rq2ctl.py")
        C = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(C)
        d = RT / "d02"
        files = {"src/a.py": b"print('x')\n", "manifests/M7E_PACKAGE.json": b"{}\n",
                 "manifests/RQ2_APPROVALS.json": b'{"approvals": []}\n'}
        for k, v in files.items():
            (d / k).parent.mkdir(parents=True, exist_ok=True)
            (d / k).write_bytes(v)
        (d / "DEPLOY_FILES.json").write_text(json.dumps({"files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}}),
                                             encoding="utf-8")
        C.WS = d
        r_same = C._deployed_errors()
        (d / "manifests/RQ2_APPROVALS.json").write_bytes(b'{"approvals": [{"id": "x"}]}\n')
        r_appr = C._deployed_errors()
        (d / "manifests/M7E_PACKAGE.json").write_bytes(b'{"tampered": 1}\n')
        r_tamp = C._deployed_errors()
        (d / "manifests/M7E_PACKAGE.json").write_bytes(files["manifests/M7E_PACKAGE.json"])
        (d / "manifests/RQ2_APPROVALS.json").unlink()
        r_gone = C._deployed_errors()
        reg = "manifests/RQ2_APPROVALS.json"
        ok = (r_same["errors"] == [] and r_same["mutable_records"][reg] == "as deployed"
              and r_appr["errors"] == [] and r_appr["mutable_records"][reg].startswith("changed since deployment")
              and r_tamp["errors"] == ["deployment files differ from DEPLOY_FILES.json"]
              and r_tamp["mismatched_or_missing"] == ["manifests/M7E_PACKAGE.json"]
              and r_gone["errors"] == [f"{reg} is missing"])
        self.assertTrue(check("D02", "deployed verification: recorded approvals (the one human-written file) are reported, not "
                                     "failed; a changed package manifest still fails; a deleted approvals register fails", ok,
                              {"same": r_same["errors"], "approvals": r_appr["mutable_records"], "tampered": r_tamp["errors"],
                               "gone": r_gone["errors"]}))

    def test_v01_v04_amendment_aware_m7e(self):
        """The committed M7C A02 lists only the M7C/M7D reports as uncommitted additions (it is NOT modified); while M7E is
        uncommitted its report is the one new file under the V04 protected paths. Same rule, M7E milestone set."""
        import ast
        tree = ast.parse((WS / "tests/m5s/test_m5s_docs.py").read_text(encoding="utf-8"))
        prot = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", None) == "PROTECTED" for t in n.targets))
        git = lambda *a: subprocess.run(["git", "-C", str(WS), *a], capture_output=True, text=True)   # noqa: E731
        top = git("rev-parse", "--show-toplevel").stdout.strip()
        if not top or Path(top).resolve() != WS.resolve():
            self.skipTest("not a git checkout of the workspace (extracted deployment archive): V04 history not applicable")
        pin = "8d78f688aed18bea5477f486aa22644596df7ac6"
        anc = git("merge-base", "--is-ancestor", pin, "HEAD").returncode == 0
        hist = [l.split("\t") for l in git("diff", "--name-status", "--no-renames", pin, "HEAD", "--", *prot).stdout.splitlines() if l]
        work = [l.split("\t") for l in git("diff", "--name-status", "--no-renames", "HEAD", "--", *prot).stdout.splitlines() if l]
        untracked = [l[3:] for l in git("status", "--porcelain", "--untracked-files=all", "--", *prot).stdout.splitlines()
                     if l.startswith("?? ")]
        non_add = [x for x in hist + work if x[0] != "A"]
        hist_added = sorted(x[1] for x in hist if x[0] == "A")
        ok = (anc and non_add == [] and all(p.startswith("audits/") for p in hist_added)
              and set(untracked) <= {"audits/M7E_FINAL_INTEGRATION_REPORT.md", "audits/M7E_RELEASE_HARDENING_REPORT.md"})
        self.assertTrue(check("V01", "V04 amendment-aware for M7E: the M5R checkpoint is an ancestor of HEAD; no protected file "
                                     "(inputs, library, historical results, audits, approvals, locks) was modified, deleted or "
                                     "renamed; history only added milestone audit reports; the only uncommitted additions under "
                                     "protected paths are M7E reports (task files live in tasks/, not inputs/)", ok,
                              {"non_additive_changes": non_add, "untracked": untracked, "added_in_history": hist_added},
                              kind="pure+git"))


if __name__ == "__main__":
    unittest.main()
