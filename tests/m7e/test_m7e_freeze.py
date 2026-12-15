"""M7E release-hardening tests (CPU only, no model, no network; the verified Hermes source is on sys.path only because the
unchanged M7D runner imports the pilot driver before its pre-episode gate): mandatory protocol-freeze enforcement at every
confirmatory entry point, through the orchestration controller AND through direct runner / backend use, and the
integrity of the approvals register (missing, malformed, contradictory, stale, incorrectly bound and edited approvals).
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE. Every approval is an IN-MEMORY TEST FIXTURE inside a
temporary workspace under the test runtime directory; manifests/RQ2_APPROVALS.json is never written (its hash is
compared before and after). Run: scripts/m7e/run_tests.py <out> --hermes test_m7e_freeze"""
import hashlib, json, os, re, unittest
from pathlib import Path
from types import SimpleNamespace

import m7e_fixtures as FX
from experiment.controller import STAGES, ExperimentConfig, ExperimentError
from experiment.controller_e import ExperimentConfigE, ExperimentE
from production import heldout as HO
from production import protocol_freeze as PF

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7E_RUNTIME"])
RESULTS = []
REAL_REGISTER = WS / "manifests" / "RQ2_APPROVALS.json"
REAL_REGISTER_SHA = hashlib.sha256(REAL_REGISTER.read_bytes()).hexdigest()
ORDER = ["base_states", "valuation", "streams", "native_states", "random_k", "heldout"]


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def ap(aid, area, decision, date="2026-12-06", **extra):
    return {"id": aid, "area": area, "approver": "fixture approver", "role": "researcher", "date": date,
            "decision": decision, "evidence": "TEST FIXTURE (in memory)", **extra}


def raises(fn, exc=Exception):
    try:
        fn()
        return None
    except exc as e:          # noqa: BLE001
        return e


class FreezeWorld(FX.HeldoutWorld):
    """HeldoutWorld (fabricated pilot run, deploy record, H file) + the prespecified rules, configuration files, a
    fixture code-package manifest and a REAL ExperimentE controller object. The controller is built without its
    constructor; stage OUTPUTS are simulated by per-stage status hooks, while the freeze, stamp and gate logic under
    test is the real code."""
    ESHA, VSHA, HSHA, SSHA, LSHA = "9" * 64, "a1" * 32, "a2" * 32, "a3" * 32, "a4" * 32
    EXP = "exp-fixture"

    def __init__(self, root, designation="experimental"):
        self.designation = designation
        super().__init__(root)
        self._w(PF.RULES_FILE, b"# Prespecified adaptive rules (TEST FIXTURE)\n1. Stream waves follow the worker count.\n")
        self._w("cfg/analysis.json", json.dumps({"schema": "rq2-analysis-config-v1", "status": "APPROVED",
                                                 "designation": "experimental"}).encode())
        self._w("cfg/v.json", json.dumps({"tasks": []}).encode())
        self._w("cfg/valuation-config.json", b'{"fixture": "valuation config v1"}\n')
        self._w("manifests/M7E_PACKAGE.json", b'{"fixture": "code identity v1"}\n')

    def _ex(self):
        world = self
        ex = ExperimentE.__new__(ExperimentE)
        ex.cfg = SimpleNamespace(designation=self.designation, id=self.EXP, sha256=self.ESHA, R=3, D=1, concurrent=False,
                                 configs={"analysis": "cfg/analysis.json"}, raw={"protocol_freeze": "required"},
                                 tasks={"valuation": {"kind": "file", "file": "cfg/v.json"},
                                        "heldout": {"kind": "synthetic", "per_family": 1}})
        ex.ws, ex.register, ex.deploy = self.ws, self.register, self.deploy
        ex.dir = self.ws / "exp" / "experiments" / self.EXP
        ex.vcfg, ex.hcfg = SimpleNamespace(config_sha256=self.VSHA), SimpleNamespace(config_sha256=self.HSHA)
        ex.stream_cfg = SimpleNamespace(config_sha256=self.SSHA, pool={"kind": "synthetic"}, designation=self.designation,
                                        episode={"mode": "agent-scripted"})
        ex.scfg = SimpleNamespace(raw_sha256=self.LSHA)
        sha = lambda rel: hashlib.sha256((world.ws / rel).read_bytes()).hexdigest()   # noqa: E731
        ex.binding = lambda: {"configs": {"valuation": sha("cfg/valuation-config.json")},
                              "packages": {"manifests/M7D_PACKAGE.json": "2" * 64}, "pilot_identity_sha256": "3" * 64}
        self.raw = {s: "pending" for s in STAGES}
        for s in STAGES:
            setattr(ex, f"_st_{s}", (lambda s=s: {"status": world.raw[s]}))
        return ex

    def config_approvals(self):
        from analysis import rq2_analysis as RA
        asha = RA._sha(json.loads((self.ws / "cfg/analysis.json").read_text(encoding="utf-8")))
        return [ap("T-EXP", "experiment-config", f"TEST FIXTURE {self.ESHA}"),
                ap("T-EVAL", "evaluation-config", f"TEST FIXTURE V {self.VSHA} and H {self.HSHA}"),
                ap("T-STREAM", "stream-config", f"TEST FIXTURE {self.SSHA}"),
                ap("T-STATE", "library-state-config", f"TEST FIXTURE {self.LSHA}"),
                ap("T-AN", "analysis-config", f"TEST FIXTURE {asha}")]

    def freeze_hash(self):
        return HO.freeze_manifest(self.ex, self.deploy)["freeze_sha256"]

    def freeze(self, aid="T-FREEZE", date="2026-12-06", text=None):
        a = ap(aid, "protocol-freeze", text or f"TEST FIXTURE protocol freeze of experiment {self.EXP}: {self.freeze_hash()} "
                                               f"recorded {date}T10:00Z", date=date)
        self.register["approvals"].append(a)
        return a

    def approve(self):
        self.register["approvals"][:] = self.config_approvals()
        return self.freeze()

    def run_through(self, stages):
        """Pass the real confirmatory gate of each stage (stamping it), then simulate its outputs as complete."""
        for s in stages:
            self.ex._require(s)
            self.raw[s] = "complete"

    def ferrs(self, **kw):
        return PF.freeze_errors(self.ex, self.deploy, **kw)[0]


def world(name, **kw):
    return FreezeWorld(RT / "freeze-worlds" / name, **kw)


class Freeze(unittest.TestCase):
    # ------------------------------------------------------------------ F01 verification matrix
    def test_f01_freeze_verification_matrix(self):
        w = world("f01")
        before = w.ferrs()
        w.approve()
        after = w.ferrs()
        cases = {}

        def case(name, mutate, expect, **kw):
            ww = world(f"f01-{name}")
            ww.approve()
            r = mutate(ww)
            errs = PF.freeze_errors(ww.ex, r if isinstance(r, dict) else ww.deploy, **kw)[0]
            cases[name] = bool(errs) and any(re.search(expect, e, re.I) for e in errs)
        cases["no_deploy_record"] = any("deployment record" in e for e in PF.freeze_errors(w.ex, None)[0])
        case("rules_missing", lambda ww: (ww.ws / PF.RULES_FILE).unlink(), "does not exist")
        case("rules_empty", lambda ww: (ww.ws / PF.RULES_FILE).write_text("  \n"), "empty")
        case("rules_todo", lambda ww: (ww.ws / PF.RULES_FILE).write_text("# rules\nTODO decide waves\n"), "TODO")
        case("rules_edited_after_freeze", lambda ww: (ww.ws / PF.RULES_FILE).write_text("# rules v2\n"), "current freeze hash")
        case("protocol_edited", lambda ww: (ww.ws / "protocol/PROTOCOL.md").write_text("edited\n"), "current freeze hash")
        case("config_changed", lambda ww: (ww.ws / "cfg/valuation-config.json").write_text('{"v": 2}\n'), "current freeze hash")
        case("code_changed", lambda ww: (ww.ws / "manifests/M7E_PACKAGE.json").write_text('{"code": 2}\n'), "current freeze hash")
        case("task_file_changed", lambda ww: (ww.ws / "cfg/v.json").write_text('{"tasks": [1]}'), "current freeze hash")
        case("deploy_model_changed", lambda ww: {**ww.copy_deploy(), "model": {**ww.deploy["model"], "num_ctx": 32768}},
             "current freeze hash")
        case("pilot_invalid", lambda ww: (ww.ws / ww.run_rel / "G4" / "gate-report.json").write_text("{}"), "M6 pilot")
        case("worker_digest_differs", lambda ww: None, "frozen model digest", digest="b" * 64)
        for area in ("experiment-config", "evaluation-config", "stream-config", "library-state-config", "analysis-config"):
            case(f"no_{area}", lambda ww, area=area: ww.register["approvals"].__setitem__(
                slice(None), [a for a in ww.register["approvals"] if a["area"] != area]), area)
        case("analysis_config_edited", lambda ww: (ww.ws / "cfg/analysis.json").write_text(json.dumps(
            {"schema": "rq2-analysis-config-v1", "status": "APPROVED", "designation": "experimental", "alpha": 0.1})),
             "analysis-config")
        a9_free = after == [] and not any(a["area"] == HO.A9_AREA for a in w.register["approvals"])
        ok = (bool(before) and after == [] and a9_free and all(cases.values()) and len(cases) >= 18)
        self.assertTrue(check("F01", "the confirmatory protocol freeze verifies the CURRENT approved configuration, code and "
                                     "prespecified rules: it passes only with the rules file, the six configuration approvals, "
                                     "a valid M6 pilot and a standing freeze approval naming the recomputed hash (no A9 "
                                     "needed); it refuses without a deployment record, with missing/empty/TODO rules, after "
                                     "any edit to the rules, protocol, a configuration, the code identity, a task file or "
                                     "the model record, with an invalid pilot, a different worker digest, or any missing or "
                                     "stale configuration approval", ok, {"before": before[:3], "after": after, "cases": cases}))

    # ------------------------------------------------------------------ F02 orchestration entry points
    def test_f02_controller_entry_points(self):
        res = {}
        w = world("f02-positive")
        w.approve()
        w.run_through(ORDER)
        att = PF.require(w.ex, w.deploy).attestation
        stamps = {s: w.ex._stamp(s) for s in ORDER}
        res["every_stage_stamped_with_the_attestation"] = all(v == att for v in stamps.values())
        res["status_complete_when_stamped"] = all(w.ex.stage_status(s)["status"] == "complete" for s in ORDER)
        res["analysis_gate_passes"] = w.ex._verify_freeze("analysis") == att
        entries = {"base_states": lambda ex: ex.build_base_states(),
                   "valuation": lambda ex: ex.eval_runner("valuation", "g0", None),
                   "streams": lambda ex: ex.stream_queue(),
                   "native_states": lambda ex: ex.build_native_states(),
                   "random_k": lambda ex: ex.build_random_k(),
                   "heldout": lambda ex: ex.eval_runner("heldout", "g0", None),
                   "analysis": lambda ex: ex.export_results(SimpleNamespace(designation="experimental"))}
        refused = {}
        for stage, call in entries.items():
            ww = world(f"f02-{stage}")
            ww.approve()
            ww.run_through([s for s in ww.ex.ancestors(stage)])
            (ww.ws / "protocol/PROTOCOL.md").write_text("edited after the freeze\n", encoding="utf-8")
            e = raises(lambda: call(ww.ex), PF.FreezeRefused)
            refused[stage] = (e is not None and "does not verify" in str(e)
                              and (stage == "analysis" or ww.ex._stamp(stage) is None))
        res["every_entry_point_refuses_a_voided_freeze"] = all(refused.values()) and len(refused) == 7
        # no freeze recorded at all (fresh world): the first confirmatory stage cannot start
        w0 = world("f02-never-frozen")
        w0.register["approvals"][:] = w0.config_approvals()
        res["never_frozen_refused"] = isinstance(raises(w0.ex.build_base_states, PF.FreezeRefused), PF.FreezeRefused)
        # outputs produced outside the controller (no stamp) are reported unfrozen and cannot be adopted
        w1 = world("f02-unstamped")
        w1.approve()
        w1.run_through(["base_states"])
        w1.raw["valuation"] = "partial"
        res["unstamped_outputs_status_unfrozen"] = w1.ex.stage_status("valuation")["status"] == "unfrozen"
        e = raises(lambda: w1.ex._require("valuation"), PF.FreezeRefused)
        res["unstamped_outputs_never_adopted"] = e is not None and "without a protocol-freeze stamp" in str(e)
        # a deterministic plan without results (e.g. written by `heldout-check` before A9) is not an output
        w4 = world("f02-planned")
        w4.approve()
        w4.run_through(["base_states"])
        w4.raw["valuation"] = "planned"
        planned_shown = w4.ex.stage_status("valuation")["status"] == "planned"
        w4.ex._require("valuation")
        res["plan_only_stage_is_stamped_not_refused"] = planned_shown and w4.ex._stamp("valuation") == PF.require(w4.ex, w4.deploy).attestation
        # a stage started under another attestation cannot continue
        w2 = world("f02-other-stamp")
        w2.approve()
        w2.run_through(["base_states"])
        d = w2.ex._sdir("valuation")
        d.mkdir(parents=True, exist_ok=True)
        (d / PF.STAMP).write_text(json.dumps({**att, "experiment_id": w2.EXP, "approval_id": "T-OTHER"}), encoding="utf-8")
        e = raises(lambda: w2.ex._require("valuation"), PF.FreezeRefused)
        res["other_attestation_refused"] = e is not None and "different protocol freeze" in str(e)
        # a re-freeze (amendment) voids every stage that ran under the earlier freeze
        w3 = world("f02-refreeze")
        w3.approve()
        w3.run_through(["base_states"])
        (w3.ws / "cfg/valuation-config.json").write_text('{"amended": true}\n', encoding="utf-8")
        w3.freeze(aid="T-FREEZE-2", date="2026-12-07")
        res["refreeze_valid_alone"] = w3.ferrs() == []
        res["earlier_stage_unfrozen_after_refreeze"] = w3.ex.stage_status("base_states")["status"] == "unfrozen"
        res["downstream_refused_after_refreeze"] = isinstance(raises(lambda: w3.ex._require("valuation"), ExperimentError),
                                                             ExperimentError)
        e = raises(lambda: w3.ex._verify_freeze("valuation"), PF.FreezeRefused)
        res["predecessor_attestation_mismatch_named"] = e is not None and "base_states" in str(e)
        # synthetic-validation experiments: no freeze, no deploy, no approvals, no stamp
        ws_ = world("f02-synthetic", designation="synthetic-validation")
        ws_.ex.deploy = None
        ws_.run_through(ORDER)
        res["synthetic_needs_no_freeze"] = (all(ws_.ex._stamp(s) is None for s in ORDER)
                                            and PF.freeze_errors(ws_.ex, None) == ([], {"required": False}))
        ok = all(res.values())
        self.assertTrue(check("F02", "orchestration entry points (the real ExperimentE gate; stage outputs simulated): base "
                                     "states, valuation, streams, NATIVE, RANDOM-k, held-out and the analysis export each "
                                     "refuse when the freeze is void or was never recorded, and stamp their stage when it "
                                     "verifies; outputs without a stamp report `unfrozen` and are never adopted; a stage "
                                     "started under another attestation cannot continue; a re-freeze voids stages run under "
                                     "the earlier freeze; synthetic-validation experiments need no freeze", ok,
                              {"res": res, "refused": refused}))

    # ------------------------------------------------------------------ F03 direct runners / backends
    def test_f03_direct_runner_invocation_cannot_bypass(self):
        from evaluation.runner import EvalError
        from production import synthetic_transport as ST
        from production.backends import WorkerHalt
        from production.eval_runner import BackendEvalRunner
        from production.eval_runner_e import BackendEvalRunnerE
        from production.live_streams import LiveStreamRunnerE
        from production.stage_backend import StageBackend
        res = {}
        w = world("f03")
        w.approve()
        tok = PF.require(w.ex, w.deploy)
        wk, dep, reg = ST.fixture(WS, "g8", RT / "f03" / "real")
        real_v = StageBackend(WS, wk, dep, reg, stage="valuation")
        real_s = StageBackend(WS, wk, dep, reg, stage="streams")
        frz = "protocol-freeze verification"

        def runner_e(freeze, cfg_sha=FreezeWorld.VSHA, backend=real_v):
            r = BackendEvalRunnerE.__new__(BackendEvalRunnerE)
            r.plan = {"designation": "experimental", "kind": "valuation", "config_sha256": cfg_sha, "tasks": [], "catalog": {}}
            r.backend, r.freeze, r.register, r.ws, r.records = backend, freeze, reg, WS, {}
            r.cfg = SimpleNamespace(designation="experimental", status="APPROVED", config_sha256=cfg_sha,
                                    model={"kind": "ollama"}, environment={"kind": "alfworld-0.4.2"})
            r.b = SimpleNamespace(store=None)
            return r
        g = runner_e(None).gates()
        res["eval_runner_no_token"] = len(g) == 1 and frz in g[0]
        e = raises(lambda: runner_e(None).run(), EvalError)
        res["eval_runner_run_refused"] = e is not None and frz in str(e)
        forged = PF.FreezeVerification(*[getattr(tok, f) for f in tok.__dataclass_fields__])
        res["eval_runner_forged_token"] = frz in runner_e(forged).gates()[0]
        res["eval_runner_other_config"] = "different evaluation configuration" in runner_e(tok, cfg_sha="ff" * 32).gates()[0]
        g_ok = runner_e(tok).gates()
        res["eval_runner_token_passes_freeze_check_only"] = bool(g_ok) and not any("freeze" in x for x in g_ok)
        # the UNCHANGED M7D runner on a real StageBackend halts before any episode
        m = BackendEvalRunner.__new__(BackendEvalRunner)
        m.backend, m.worker = real_v, "g0"
        e = raises(lambda: m._episode({"unit_key": "u-x"}, "p:a1", {}), WorkerHalt)
        res["m7d_runner_halts_before_episode"] = e is not None and frz in str(e)
        res["real_backend_pre_episode"] = frz in real_v.pre_episode_errors()[0]
        real_v.freeze = forged
        res["real_backend_forged"] = frz in real_v.pre_episode_errors()[0]
        real_v.freeze = tok
        res["real_backend_other_digest"] = "frozen model digest" in real_v.pre_episode_errors()[0]
        res["preflight_needs_no_freeze"] = not any("freeze" in x for x in StageBackend(WS, wk, dep, reg, stage="valuation").preflight_errors())
        syn, *_ = ST.backend(WS, "valuation", "g7", RT / "f03" / "synthetic")
        res["synthetic_backend_needs_no_freeze"] = not any(frz in x for x in syn.pre_episode_errors())
        scfg = SimpleNamespace(designation="experimental", config_sha256=FreezeWorld.SSHA)
        args = (WS, RT / "f03-ls", None, scfg, 0, None, {}, b"")
        e = raises(lambda: LiveStreamRunnerE(*args, backend=real_s, budgets={}), PF.FreezeRefused)
        res["live_stream_no_token"] = e is not None and frz in str(e) and not (RT / "f03-ls").exists()
        e = raises(lambda: LiveStreamRunnerE(*args, backend=real_s, budgets={}, freeze=forged), PF.FreezeRefused)
        res["live_stream_forged"] = e is not None
        e = raises(lambda: LiveStreamRunnerE(WS, RT / "f03-ls", None, SimpleNamespace(designation="experimental",
                                             config_sha256="ff" * 32), 0, None, {}, b"", backend=real_s, budgets={}, freeze=tok),
                   PF.FreezeRefused)
        res["live_stream_other_config"] = e is not None and "different stream configuration" in str(e)
        e = raises(lambda: LiveStreamRunnerE(*args, backend=real_s, budgets={}, freeze=tok))
        res["live_stream_token_passes_freeze_check"] = not isinstance(e, PF.FreezeRefused)
        # the controller's stream factory refuses before stream_queue() verified the freeze
        res["stream_factory_requires_verified_freeze"] = isinstance(raises(lambda: w.ex.stream_runner_factory(real_s),
                                                                           PF.FreezeRefused), PF.FreezeRefused)
        ok = all(res.values())
        self.assertTrue(check("F03", "direct runner and backend use cannot bypass the freeze: BackendEvalRunnerE refuses "
                                     "(gates and run) without an issued verification, with a forged one or one for another "
                                     "configuration; the unchanged M7D BackendEvalRunner on a real StageBackend halts before "
                                     "the episode; a real StageBackend's pre-episode gate refuses a missing/forged token or "
                                     "another digest before any measurement; LiveStreamRunnerE refuses before writing "
                                     "anything; the worker preflight and injected (synthetic) backends need no freeze", ok, res))

    # ------------------------------------------------------------------ F04 configuration loading + non-confirmatory paths
    def test_f04_config_loading_and_unaffected_paths(self):
        from corpus.state_manifest import canonical_bytes, sha256_bytes
        res = {}
        base = json.loads((WS / "scripts/m7e/configs/rehearsal/experiment.json").read_text(encoding="utf-8"))
        exp = {**base, "designation": "experimental", "status": "APPROVED", "experiment_id": "x-confirmatory"}
        expk = {**exp, "protocol_freeze": "required"}

        def reg_for(d):
            return {"approvals": [ap("T-EXP", "experiment-config",
                                     sha256_bytes(canonical_bytes({k: v for k, v in d.items() if k != "_notes"})))]}
        res["m7d_config_rejects_confirmatory"] = "unknown experiment configuration keys" in str(
            raises(lambda: ExperimentConfig(expk, reg_for(expk)), ExperimentError))
        res["m7e_config_accepts_confirmatory"] = ExperimentConfigE(expk, reg_for(expk)).raw["protocol_freeze"] == "required"
        res["m7e_config_requires_key"] = "protocol_freeze" in str(raises(lambda: ExperimentConfigE(exp, reg_for(exp)), ExperimentError))
        res["m7e_config_rejects_other_value"] = isinstance(raises(lambda: ExperimentConfigE(
            {**expk, "protocol_freeze": "optional"}, reg_for(expk)), ExperimentError), ExperimentError)
        res["synthetic_config_unchanged"] = ExperimentConfigE(base, {"approvals": []}).designation == "synthetic-validation"
        plain = ExperimentConfig(exp, reg_for(exp))
        res["controller_rejects_unmarked_confirmatory"] = "protocol_freeze" in str(raises(lambda: ExperimentE(
            WS, RT / "f04", plain, builder=None, native=None, corpus=None), ExperimentError))
        tpl = json.loads((WS / "scripts/m7e/configs/experiment.production.TEMPLATE.json").read_text(encoding="utf-8"))
        res["production_template_marked"] = tpl.get("protocol_freeze") == "required" and "unknown" in str(
            raises(lambda: ExperimentConfig(tpl, {"approvals": []}), ExperimentError))
        pilot_src = "".join((WS / p).read_text(encoding="utf-8") for p in
                            ["scripts/pilot/run_gate.py"] + [f"src/pilot/{f.name}" for f in sorted((WS / "src/pilot").glob("*.py"))])
        res["m6_pilot_independent_of_freeze"] = ("protocol_freeze" not in pilot_src and "FREEZE.json" not in pilot_src
                                                 and "FreezeVerification" not in pilot_src)
        # A9 stays held-out specific: a verified freeze carries no A9; held-out still refuses without A9
        h = FX.HeldoutWorld(RT / "freeze-worlds" / "f04-a9")
        h.approve_all()
        h.register["approvals"][:] = [a for a in h.register["approvals"] if a["area"] != HO.A9_AREA]
        res["heldout_still_needs_a9"] = any("A9" in e for e in h.errors())
        w = world("f04-a9-free")
        w.approve()
        res["freeze_needs_no_a9"] = w.ferrs() == [] and not any(a["area"] == HO.A9_AREA for a in w.register["approvals"])
        ok = all(res.values())
        self.assertTrue(check("F04", "a confirmatory configuration must declare protocol_freeze: required, a key the M7D "
                                     "controller rejects (so scripts/m7d/rq2ctl.py cannot load it) and without which the M7E "
                                     "controller refuses; synthetic configurations are unchanged; the M6 pilot code never "
                                     "references the freeze; A9 is not part of the freeze and held-out still requires it", ok, res))

    # ------------------------------------------------------------------ F05 approvals register integrity
    def test_f05_approvals_register_integrity(self):
        res = {}
        d = RT / "f05-registers"
        d.mkdir(parents=True, exist_ok=True)

        def reg_file(name, text):
            p = d / name / "manifests"
            p.mkdir(parents=True, exist_ok=True)
            if text is not None:
                (p / "RQ2_APPROVALS.json").write_text(text, encoding="utf-8")
            return PF.read_register(d / name)
        res["file_missing"] = any("missing" in e for e in reg_file("missing", None)[1])
        res["file_not_json"] = any("not valid JSON" in e for e in reg_file("badjson", "{approvals: [")[1])
        res["file_is_list"] = any("not a JSON object" in e for e in reg_file("list", "[]")[1])
        res["approvals_not_list"] = any("no 'approvals' list" in e for e in reg_file("notlist", '{"approvals": {}}')[1])
        res["file_valid"] = reg_file("ok", json.dumps({"approvals": [ap("A-1", "thinking-mode", "x")]}))[1] == []
        entry_errs = PF.register_errors({"approvals": [
            "not an object", ap("A-2", "gpu-allocation", "x", approver="<name>"), ap("A-3", "gpu-allocation", "x", date="2026-13-40"),
            ap("A-4", "gpu-allocation", "x", date="29/11/2026"), {k: v for k, v in ap("A-5", "thinking-mode", "x").items() if k != "approver"},
            ap("A-6", "thinking-mode", "x"), ap("A-6", "thinking-mode", "y")]})
        res["malformed_entries_reported"] = (any("#1 is not an object" in e for e in entry_errs)
                                             and any("A-2" in e and "placeholder" in e for e in entry_errs)
                                             and any("A-3" in e and "real YYYY-MM-DD" in e for e in entry_errs)
                                             and any("A-4" in e for e in entry_errs) and any("A-5" in e for e in entry_errs)
                                             and any("A-6 appears 2 times" in e for e in entry_errs))
        w = world("f05")
        w.approve()
        fh = w.freeze_hash()
        res["baseline_valid"] = w.ferrs() == []

        def freeze_only(*apps):
            w.register["approvals"][:] = w.config_approvals() + list(apps)
            return w.ferrs()
        good = f"TEST FIXTURE protocol freeze of experiment {w.EXP}: {fh}"
        # malformed
        res["malformed_register_refuses"] = any(e.startswith("register:") for e in freeze_only(
            ap("T-FREEZE", "protocol-freeze", good), ap("BAD", "thinking-mode", "x", date="soon")))
        # incorrectly bound
        res["wrong_area"] = bool(freeze_only(ap("T-F", HO.A9_AREA, good)))
        res["hash_inside_longer_hex"] = bool(freeze_only(ap("T-F", "protocol-freeze", f"freeze of {w.EXP}: ab{fh}")))
        res["truncated_hash"] = bool(freeze_only(ap("T-F", "protocol-freeze", f"freeze of {w.EXP}: {fh[:12]}…")))
        res["uppercase_hash_still_exact"] = freeze_only(ap("T-F", "protocol-freeze", f"freeze of {w.EXP}: {fh.upper()}")) == []
        e = freeze_only(ap("T-F", "protocol-freeze", f"freeze: {fh}"))
        res["no_experiment_id"] = any("not bound to this experiment" in x for x in e)
        res["other_experiment_id"] = bool(freeze_only(ap("T-F", "protocol-freeze", f"freeze of {w.EXP}-2: {fh}")))
        res["placeholder_approver"] = bool(freeze_only(ap("T-F", "protocol-freeze", good, approver="<approver>")))
        w.register["approvals"][:] = [a if a["area"] != "stream-config" else ap("T-STREAM", "stream-config", f"TEST {w.VSHA}")
                                      for a in w.config_approvals()] + [ap("T-F", "protocol-freeze", good)]
        res["config_approval_swapped"] = any("stream-config" in x for x in w.ferrs())
        # stale and contradictory
        other = "b" * 64
        res["stale_older_freeze"] = any("stale or contradictory" in x for x in freeze_only(
            ap("T-F1", "protocol-freeze", good, date="2026-12-06"),
            ap("T-F2", "protocol-freeze", f"freeze of {w.EXP}: {other}", date="2026-12-08")))
        res["contradictory_same_day"] = any("stale or contradictory" in x for x in freeze_only(
            ap("T-F1", "protocol-freeze", good), ap("T-F2", "protocol-freeze", f"freeze of {w.EXP}: {other}")))
        res["superseded_current"] = any("superseded" in x for x in freeze_only(
            ap("T-F1", "protocol-freeze", good), ap("T-F2", "protocol-freeze", f"freeze of {w.EXP}: {other}; supersedes T-F1")))
        res["explicit_same_day_amendment_ok"] = freeze_only(
            ap("T-F1", "protocol-freeze", f"freeze of {w.EXP}: {other}"),
            ap("T-F2", "protocol-freeze", f"{good}; supersedes T-F1")) == []
        res["history_then_newer_ok"] = freeze_only(
            ap("T-F1", "protocol-freeze", f"freeze of {w.EXP}: {other}", date="2026-12-01"),
            ap("T-F2", "protocol-freeze", good, date="2026-12-06")) == []
        res["coauthor_duplicate_ok_stable"] = (freeze_only(ap("T-F1", "protocol-freeze", good),
                                                           ap("T-F0", "protocol-freeze", good, date="2026-12-09")) == []
                                               and PF.freeze_approval(w.register, w.EXP, fh)[1]["id"] == "T-F1")
        # edited register cannot authorise an incompatible configuration
        ww = world("f05-edit")
        ww.approve()
        ww.run_through(["base_states"])
        (ww.ws / "cfg/valuation-config.json").write_text('{"incompatible": true}\n', encoding="utf-8")
        ww.register["approvals"] += [ap("T-A9", HO.A9_AREA, f"plan {'c' * 64} tasks {'d' * 64} index {FX.IDENT}"),
                                     ap("T-NOISE", "gpu-allocation", f"freeze of {ww.EXP} {'e' * 64}")]
        for a in ww.register["approvals"]:
            if a["area"] == "protocol-freeze":
                a["date"] = "2026-12-10"
        res["unrelated_edits_do_not_authorise"] = any("current freeze hash" in x for x in ww.ferrs())
        fz = next(a for a in ww.register["approvals"] if a["area"] == "protocol-freeze")
        fz["decision"] = f"TEST FIXTURE protocol freeze of experiment {ww.EXP}: {ww.freeze_hash()}"   # in-place rewrite
        res["in_place_rewrite_detected_by_stamps"] = (ww.ex.stage_status("base_states")["status"] == "unfrozen"
                                                      and isinstance(raises(lambda: ww.ex._require("valuation"), ExperimentError),
                                                                     ExperimentError))
        w2 = world("f05-evidence-edit")
        w2.approve()
        w2.run_through(["base_states"])
        next(a for a in w2.register["approvals"] if a["area"] == "protocol-freeze")["evidence"] = "edited later"
        res["edited_stamped_approval_unfrozen"] = "edited after this stage ran" in w2.ex.stage_status("base_states").get("detail", "")
        w2.register["approvals"][:] = [a for a in w2.register["approvals"] if a["area"] != "protocol-freeze"]
        res["removed_stamped_approval_unfrozen"] = "no longer in the register" in w2.ex.stage_status("base_states").get("detail", "")
        # the archive excludes the register from code integrity; that grants it no power over code or hashes
        m7e = json.loads((WS / "manifests/M7E_PACKAGE.json").read_text(encoding="utf-8"))["files"]
        fm_text = json.dumps(HO.freeze_manifest(w.ex, w.deploy))
        hostile = {"approvals": [ap("__import__('os').system('x')", "protocol-freeze", f"freeze of {w.EXP} {'0' * 64}")],
                   "__class__": "x", "eval": "print(1)"}
        w.register.clear()
        w.register.update(hostile)
        res["register_is_data_only"] = (PF.REGISTER not in m7e and "RQ2_APPROVALS" not in fm_text
                                        and bool(w.ferrs()) and PF.register_errors(hostile) == [])
        ok = all(res.values())
        self.assertTrue(check("F05", "approvals-register integrity: a missing, non-JSON, non-object or list-less register and "
                                     "malformed entries (non-object, placeholder, impossible or non-ISO dates, missing "
                                     "fields, duplicate ids) are reported and refuse; incorrectly bound approvals (wrong area, "
                                     "hash inside a longer hex string, truncated hash, no or another experiment id, "
                                     "placeholder approver, swapped configuration hash) do not count; stale and "
                                     "contradictory freezes refuse unless superseded explicitly; unrelated edits never "
                                     "authorise a changed configuration; an approval edited or removed after a stage ran "
                                     "under it voids that stage; the register is data only (no code identity, not in the "
                                     "freeze hash). Approvals are NOT cryptographically authenticated", ok, res))

    def test_z_real_register_untouched(self):
        now = hashlib.sha256(REAL_REGISTER.read_bytes()).hexdigest()
        reg = json.loads(REAL_REGISTER.read_text(encoding="utf-8"))
        ok = now == REAL_REGISTER_SHA          # on the AIPC it may already hold real approvals: only "unchanged" is required
        self.assertTrue(check("F06", "the real approvals register was never written by these tests (hash unchanged during "
                                     "the run)", ok, {"sha256": now, "entries": len(reg.get("approvals") or [])}))


if __name__ == "__main__":
    unittest.main()
