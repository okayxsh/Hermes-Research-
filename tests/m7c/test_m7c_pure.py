"""M7C pure tests (NO Hermes): configuration, paired plans, catalog validation, provenance laundering, held-out gates,
export. Manifests here come from M7A's pure assembly with SIMULATED discovery data (no native claim).
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE."""
import copy, json, os, unittest
from pathlib import Path

from corpus import library_state as LS
from corpus import state_manifest as SM
from corpus.condition_builder import StateStore, assemble_manifest
from evaluation import export as EX
from evaluation import plan as P
from evaluation import provenance as PV

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7C_RUNTIME"])
RESULTS = []
CORPUS = LS.Corpus.load(WS)
SCFG_D = json.loads((WS / "scripts/m7a/configs/library-state.PROPOSED.json").read_text(encoding="utf-8"))
SCFG = LS.StateConfig.from_dict(SCFG_D, CORPUS)
H = {"hermes_commit": "bf0203a794a07aac3ff764972ab9087baa4e4f4e", "hermes_zip": ".cache/hermes-bf0203a7.zip", "hermes_zip_sha256": "0" * 64}
VCFG_D = json.loads((WS / "scripts/m7c/configs/valuation.PROPOSED.json").read_text(encoding="utf-8"))
HCFG_D = json.loads((WS / "scripts/m7c/configs/heldout.PROPOSED.json").read_text(encoding="utf-8"))
POOLS = json.loads((WS / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]
STORE = StateStore(WS, RT / "pure-store", CORPUS)
TEST_FIXTURE_NOTE = "TEST FIXTURE register (in memory only; never written; not an approval)"


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    return False


def man(plan, cfg=SCFG, usage=None, commit=True):
    usage = usage or json.dumps({s: {"state": "archived" if s in plan.archived else "active", "pinned": False}
                                 for s in CORPUS.slugs}).encode()
    obs = {s: {"location": "archived" if s in plan.archived else "live", **CORPUS.record(s, plan.variant)} for s in CORPUS.slugs}
    av = [s for s in CORPUS.slugs if s not in plan.archived]
    m = assemble_manifest(plan, CORPUS, cfg, obs, usage, {"prompt": "\n".join(av), "indexed": av, "listed": av, "viewable": av},
                          {"epoch": "2026-01-01T00:00:00+00:00"}, H)
    if commit:
        STORE.commit(STORE.new_staging(), m, usage)
    return m


def record(r, archived, designation="synthetic-validation", pool_kind="synthetic", root="ls-root"):
    usage = {s: {"state": "archived" if s in archived else "active", "pinned": False} for s in CORPUS.slugs}
    return {"schema": "rq2-native-state-record-v1", "kind": "m7b-stream", "terminal_virtual_time": "2026-02-05T00:00:00+00:00",
            "archived": sorted(archived), "usage_json": json.dumps(usage), "hermes_commit": H["hermes_commit"],
            "provenance": {"stream_id": f"st-x-r{r}", "replicate": r, "designation": designation, "pool_kind": pool_kind,
                           "config_sha256": f"{r}" * 64, "root_state_id": root}}


def catalog(kind):
    full = man(LS.plan_full(CORPUS, SCFG))
    cat = {"FULL": full, "EMPTY": man(LS.plan_empty(CORPUS, SCFG))}
    recs = {}
    if kind == "valuation":
        cat["BLANKED"] = man(LS.plan_blanked(CORPUS, SCFG))
        for f in SM.FAMILIES:
            cat[f"FAMILY_REMOVED:{f}"] = man(LS.plan_family_removed(CORPUS, SCFG, f))
    else:
        for r, arch in ((0, CORPUS.slugs[1::2]), (1, CORPUS.slugs[::3])):
            recs[f"NATIVE:r{r}"] = record(r, arch, root=full["state_id"])
            cat[f"NATIVE:r{r}"] = nat = man(LS.plan_native(CORPUS, SCFG, recs[f"NATIVE:r{r}"]), usage=recs[f"NATIVE:r{r}"]["usage_json"].encode())
            for d in ((0, 1) if r == 0 else (0,)):
                cat[f"RANDOM:r{r}:d{d}"] = man(LS.plan_random_k(CORPUS, SCFG, nat, d))
    return cat, recs


VCAT, _ = catalog("valuation")
HCAT, HRECS = catalog("heldout")


class Config(unittest.TestCase):
    def test_c01_config_fail_closed(self):
        bad = {"unknown_key": {**VCFG_D, "gpu": 1}, "synthetic_with_real_model": {**VCFG_D, "model": {"kind": "ollama"}},
               "synthetic_with_real_env": {**VCFG_D, "environment": {"kind": "alfworld-0.4.2"}},
               "synthetic_with_pool": {**VCFG_D, "task_source": {"kind": "pool"}},
               "experimental_unapproved": {**VCFG_D, "designation": "experimental"},
               "experimental_with_mock": {**VCFG_D, "designation": "experimental", "status": "APPROVED", "approvals": ["X"],
                                          "task_source": {"kind": "pool"}},
               "dup_seeds": {**VCFG_D, "seeds": [1, 1]}, "retries_6": {**VCFG_D, "retry": {"infrastructure_max_retries": 6}},
               "zero_budget": {**VCFG_D, "budgets": {"action_limit": 0, "max_iterations": 5}}, "kind": {**VCFG_D, "kind": "pilot"}}
        got = {k: raises(lambda v=v: P.EvalConfig(v), P.PlanError) for k, v in bad.items()}
        c = P.EvalConfig(VCFG_D)
        ok = all(got.values()) and c.status == "PROPOSED" and c.retry["infrastructure_max_retries"] == 2
        self.assertTrue(check("C01", "evaluation configuration fails closed; synthetic validation is locked to synthetic tasks + "
                                     "offline mock + fixture environment and experiments are locked away from all three; shipped "
                                     "budgets/retries/seeds are PROPOSED", ok, got))


class Plans(unittest.TestCase):
    def test_c02_paired_plans(self):
        vc = P.EvalConfig({**VCFG_D, "seeds": [0, 1]})
        tasks = P.synthetic_tasks("valuation", 2)
        p1, p2 = P.build_plan(vc, tasks, VCAT), P.build_plan(vc, tasks, VCAT)
        pairs = {}
        for u in p1["units"]:
            pairs.setdefault(u["pair_id"], []).append(u)
        labels_ok = all(sorted(u["condition_label"] for u in us) == sorted(["FULL", "EMPTY", "BLANKED", f"FAMILY_REMOVED:{us[0]['family']}"])
                        for us in pairs.values())
        orders = {tuple(u["condition_label"].split(":")[0] for u in us) for us in pairs.values()}
        hc = P.EvalConfig(HCFG_D)
        hp = P.build_plan(hc, P.synthetic_tasks("heldout", 1), HCAT, HRECS)
        hl = sorted({u["condition_label"] for u in hp["units"]})
        ok = (p1 == p2 and len(p1["units"]) == 12 * 2 * 4 and len(pairs) == 24 and labels_ok and len(orders) > 1
              and len({u["unit_id"] for u in p1["units"]}) == len(p1["units"]) and len({u["unit_key"] for u in p1["units"]}) == len(p1["units"])
              and hl == ["EMPTY", "FULL", "NATIVE:r0", "NATIVE:r1", "RANDOM:r0:d0", "RANDOM:r0:d1", "RANDOM:r1:d0"]
              and len(hp["units"]) == 6 * 7 and hp["catalog"]["RANDOM:r0:d1"]["replicate"] == 0
              and hp["catalog"]["NATIVE:r1"]["stream_id"] == "st-x-r1")
        self.assertTrue(check("C02", "plans are deterministic and paired: every (task, seed) block holds exactly its conditions "
                                     "(valuation: FULL/EMPTY/BLANKED/own FAMILY_REMOVED; held-out: FULL/EMPTY/NATIVE per "
                                     "replicate/RANDOM per draw) in a seeded per-block order; ids are unique; stream "
                                     "provenance is carried", ok, {"valuation_units": len(p1["units"]), "distinct_orders": len(orders),
                                                                   "heldout_labels": hl}))

    def test_c03_catalog_validation(self):
        hc = P.EvalConfig(HCFG_D)
        t = P.synthetic_tasks("heldout", 1)
        bad = {}
        c = dict(HCAT)
        c["RANDOM:r0:d0"] = HCAT["RANDOM:r1:d0"]
        bad["random_matched_to_wrong_native"] = c
        c = dict(HCAT)
        c["NATIVE:r1"] = HCAT["NATIVE:r0"]
        bad["native_replicate_mismatch"] = c
        c = dict(HCAT)
        del c["EMPTY"]
        bad["missing_condition"] = c
        got = {k: raises(lambda v=v: P.build_plan(hc, t, v, HRECS), P.PlanError) for k, v in bad.items()}
        got["wrong_stream_record"] = raises(lambda: P.build_plan(hc, t, HCAT, {**HRECS, "NATIVE:r0": record(0, CORPUS.slugs[:3])}), P.PlanError)
        vc = P.EvalConfig(VCFG_D)
        c = dict(VCAT)
        c["FAMILY_REMOVED:cool_and_place"] = VCAT["FAMILY_REMOVED:heat_and_place"]
        got["family_state_of_wrong_family"] = raises(lambda: P.build_plan(vc, P.synthetic_tasks("valuation", 1), c), P.PlanError)
        tt = copy.deepcopy(P.synthetic_tasks("valuation", 1))
        tt[0]["family"] = "heat_and_place" if tt[0]["family"] != "heat_and_place" else "look_at_object"
        got["task_family_mismatch"] = raises(lambda: P.build_plan(vc, tt, VCAT), P.PlanError)
        got["heldout_ids_in_valuation"] = raises(lambda: P.verify_task({"task_id": POOLS["held_out"]["task_ids"][0], "family": "look_at_object",
                                                                        "template": "x", "floorplan": "y"}, "valuation"), P.PlanError)
        ok = all(got.values())
        self.assertTrue(check("C03", "catalogs and tasks fail closed: RANDOM-k matched to the wrong NATIVE, replicate mismatch, "
                                     "missing condition, a stream record that is not the one hashed into the NATIVE state, a "
                                     "family state of the wrong family, wrong task families and pool/role mix-ups", ok, got))


class Provenance(unittest.TestCase):
    def _exp_cfg(self, kind="valuation"):
        return P.EvalConfig({**(VCFG_D if kind == "valuation" else HCFG_D), "designation": "experimental", "status": "APPROVED",
                             "approvals": ["FIXTURE-1"], "task_source": {"kind": "pool"}, "model": {"kind": "ollama"},
                             "environment": {"kind": "alfworld-0.4.2"}})

    def _real_tasks(self, pool, n=1):
        out = []
        for tid in POOLS[pool]["task_ids"][:n]:
            m = P.REAL_RE.match(tid)
            out.append({"task_id": tid, "family": P.TYPE_FAMILY[m.group("type")], "template": m.group("template"),
                        "floorplan": m.group("scene"), "split": m.group("split")})
        return out

    def test_c04_laundering_refused(self):
        cfg = self._exp_cfg()
        plan = P.build_plan(cfg, self._real_tasks("skill_value"), VCAT)
        empty = PV.load_register(WS)
        out = {"synthetic_states_real_register": len(PV.require_experimental_lineage(plan=plan, cfg=cfg, store=STORE, records={}, register=empty))}
        laundered = {}
        for label, m in VCAT.items():
            x = json.loads(json.dumps(m))
            x["designation"] = "experimental"
            x["config"]["status"] = "APPROVED"
            x = SM.finalize(x)
            STORE.commit(STORE.new_staging(), x, STORE.load(m["state_id"])[1])
            laundered[label] = x
        lplan = P.build_plan(cfg, self._real_tasks("skill_value"), laundered)
        m7a_guard_alone = all(not raises(lambda m=m: LS.require_experimental(m), LS.SyntheticStateRefused) for m in laundered.values())
        lerr = PV.require_experimental_lineage(plan=lplan, cfg=cfg, store=STORE, records={}, register=empty)
        out["relabelled_states_m7a_guard_alone_passes"] = m7a_guard_alone
        out["relabelled_states_lineage_errors"] = len(lerr)
        fixture = {"note": TEST_FIXTURE_NOTE, "approvals": [
            {"area": PV.AREAS["state"], "decision": f"cfg {SCFG.raw_sha256}", "approver": "fixture", "date": "2026-01-01"},
            {"area": PV.AREAS["evaluation"], "decision": f"cfg {cfg.config_sha256}", "approver": "fixture", "date": "2026-01-01"}]}
        anchored_errs = PV.require_experimental_lineage(plan=lplan, cfg=cfg, store=STORE, records={}, register=fixture)
        out["with_fixture_anchors_errors"] = anchored_errs
        with_factory = PV.require_experimental_lineage(plan=lplan, cfg=cfg, store=STORE, records={}, register=fixture, main_factory=object())
        out["injected_mock_factory_refused"] = any("mock" in e for e in with_factory)
        mcfg = P.EvalConfig(VCFG_D)
        out["mock_config_refused"] = any("not designated experimental" in e or "mock" in e for e in
                                         PV.require_experimental_lineage(plan=P.build_plan(mcfg, P.synthetic_tasks("valuation", 1), VCAT),
                                                                         cfg=mcfg, store=STORE, records={}, register=fixture))
        d = STORE.root / "states" / laundered["FULL"]["state_id"] / "manifest.json"
        orig = d.read_bytes()
        d.write_bytes(orig.replace(b'"FULL"', b'"EMPTY"', 1))
        out["tampered_manifest_refused"] = any(laundered["FULL"]["state_id"] in e for e in
                                               PV.require_experimental_lineage(plan=lplan, cfg=cfg, store=STORE, records={}, register=fixture))
        d.write_bytes(orig)
        ok = (out["synthetic_states_real_register"] > 0 and m7a_guard_alone and len(lerr) >= len(laundered)
              and anchored_errs == [] and out["injected_mock_factory_refused"] and out["mock_config_refused"]
              and out["tampered_manifest_refused"])
        self.assertTrue(check("C04", "provenance laundering: relabelling synthetic states as experimental and re-finalising their "
                                     "hashes passes M7A's guard alone but is refused by the lineage guard (no human approval "
                                     "names those configuration hashes); only an approval anchor (shown with an in-memory TEST "
                                     "FIXTURE register, never written) removes that error; mock factories, mock configs and "
                                     "tampered manifests are refused", ok, out))

    def test_c05_native_ancestry(self):
        cfg = self._exp_cfg("heldout")
        tasks = self._real_tasks("held_out")
        fixture = {"approvals": [{"area": a, "decision": "x", "approver": "fixture", "date": "2026-01-01"} for a in PV.AREAS.values()]}
        out = {}
        plan = P.build_plan(cfg, tasks, HCAT, HRECS)
        errs = PV.require_experimental_lineage(plan=plan, cfg=cfg, store=STORE, records=HRECS, register=fixture)
        out["synthetic_stream_records"] = sorted({e.split(": ", 1)[1][:40] for e in errs if "stream" in e})
        rr = {k: json.loads(json.dumps(v)) for k, v in HRECS.items()}
        for v in rr.values():
            v["provenance"]["designation"] = "experimental"
        errs2 = PV.require_experimental_lineage(plan=plan, cfg=cfg, store=STORE, records=rr, register=fixture)
        out["relabelled_record_breaks_hash_link"] = any("stream record is missing" in e for e in errs2)
        rel = {}
        cat = dict(HCAT)
        for k, v in rr.items():
            v["provenance"]["pool_kind"] = "file"
            x = json.loads(json.dumps(man(LS.plan_native(CORPUS, SCFG, v), usage=v["usage_json"].encode(), commit=False)))
            x.update(designation="experimental", config={**x["config"], "status": "APPROVED"})
            x = SM.finalize(x)
            STORE.commit(STORE.new_staging(), x, v["usage_json"].encode())
            cat[k], rel[k] = x, v
        cat = {k: v for k, v in cat.items() if not k.startswith("RANDOM:")}
        plan3 = P.build_plan(cfg, tasks, cat, rel)
        errs3 = PV.require_experimental_lineage(plan=plan3, cfg=cfg, store=STORE, records=rel, register={"approvals": []})
        out["fully_relabelled_lineage_without_approvals"] = len(errs3)
        out["root_state_synthetic_caught"] = any("synthetic-validation" in e for e in errs3)
        ok = (any("designated" in e for e in out["synthetic_stream_records"]) and out["relabelled_record_breaks_hash_link"]
              and out["fully_relabelled_lineage_without_approvals"] > 0 and out["root_state_synthetic_caught"])
        self.assertTrue(check("C05", "NATIVE ancestry: synthetic stream records and pools are refused; relabelling a record breaks "
                                     "its hash link to the state; even a fully relabelled record + state is refused without "
                                     "approvals and through its synthetic root state", ok, out))

    def test_c06_heldout_gate(self):
        cfg = self._exp_cfg("heldout")
        plan = P.build_plan(cfg, self._real_tasks("held_out"), HCAT, HRECS)
        e0 = PV.heldout_gate(plan, PV.load_register(WS), None)
        fixture = {"approvals": [{"area": PV.AREAS["freeze"], "decision": "protocol " + "f" * 64, "approver": "fixture", "date": "2026-01-01"},
                                 {"area": PV.AREAS["a9"], "decision": f"plan {plan['plan_sha256']}", "approver": "fixture", "date": "2026-01-01"}]}
        e1 = PV.heldout_gate(plan, fixture, "f" * 64)
        syn = P.build_plan(P.EvalConfig(HCFG_D), P.synthetic_tasks("heldout", 1), HCAT, HRECS)
        ok = (len(e0) >= 2 and any("protocol-freeze" in e for e in e0) and any("A9" in e for e in e0)
              and e1 == ["M7C does not execute real held-out tasks (synthetic fixtures only)"] and PV.heldout_gate(syn, {}, None) == [])
        self.assertTrue(check("C06", "real held-out (valid_unseen) plans are refused without a recorded protocol-freeze approval "
                                     "and an A9 authorisation naming the plan; even with both M7C refuses to execute them; "
                                     "synthetic held-out fixtures pass the gate", ok, {"no_approvals": e0, "with_fixture": e1}))


class Export(unittest.TestCase):
    def test_c07_export_and_identity(self):
        import importlib.util
        plan = P.build_plan(P.EvalConfig(HCFG_D), P.synthetic_tasks("heldout", 1), HCAT, HRECS)
        u = plan["units"][0]
        rec = {**{k: u[k] for k in ("unit_id", "unit_key", "pair_id", "task_id", "family", "template", "floorplan", "seed",
                                    "condition_label", "order_in_pair", "state_id")}, "plan_id": plan["plan_id"], "plan_kind": "heldout",
               "condition": "FULL", "stream_id": None, "replicate": None, "draw": None, "matched_native_state_id": None,
               "final": {"y": 1, "outcome_class": "success", "termination_reason": "env_success", "missing": False, "missing_reason": None},
               "attempts": [{}], "library": {"available_count": 50}, "banner": P.BANNER,
               "provenance": {k: "x" for k in ("plan_sha256", "config_sha256", "model_identity_sha256", "engine_identity_sha256",
                                                "pilot_identity_sha256", "state_designation", "state_hash")}}
        ex = EX.rows(plan, {u["unit_key"]: rec})
        spec = importlib.util.spec_from_file_location("m7c_pkg", WS / "scripts/m7c/build_package_manifest.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        pkg = json.loads((WS / "manifests/M7C_PACKAGE.json").read_text(encoding="utf-8"))
        ok = (len(ex["rows"]) == 1 and len(ex["not_committed"]) == len(plan["units"]) - 1 and ex["rows"][0]["y"] == 1
              and ex["rows"][0]["schema"] == "rq2-eval-row-v1" and mod.current() == {"files": pkg["files"], "identity_sha256": pkg["identity_sha256"]})
        self.assertTrue(check("C07", "export emits one analysis row per COMMITTED unit (uncommitted units listed separately); the "
                                     "M7C package manifest matches the engine files", ok, {"row_keys": sorted(ex["rows"][0])}))


if __name__ == "__main__":
    unittest.main()
