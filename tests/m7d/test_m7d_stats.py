"""M7D statistical analysis: known-answer tests on small synthetic fixtures (pure; no Hermes).
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE."""
import hashlib, json, math, os, random, tempfile, unittest
from pathlib import Path

import m7d_fixtures as F
from analysis import rq2_analysis as RA
from analysis import rq2_stats as RS

WS = Path(os.environ["RQ2_WS"])
RESULTS = []
CFG = {"schema": "rq2-analysis-config-v1", "status": "PROPOSED", "designation": "synthetic-validation",
       "bootstrap": {"B": 400}, "sign_flip": {"n_mc": 2000}}


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def close(a, b, tol=1e-9):
    return a is not None and b is not None and abs(a - b) <= tol


# six V tasks in four templates; d = FULL - EMPTY = (1, 0 | 1 | 0 | -1, 1); families f1 = {T1,T2,T3}, f2 = {T4}, f3 = {T5,T6}
VT = [("T1", "look_at_object", "A", "fpX", 1), ("T2", "look_at_object", "A", "fpX", 0), ("T3", "look_at_object", "B", "fpX", 1),
      ("T4", "pick_and_place", "C", "fpY", 0), ("T5", "pick_two_and_place", "D", "fpY", -1), ("T6", "pick_two_and_place", "D", "fpY", 1)]
YMAP = {1: (1, 0), 0: (1, 1), -1: (0, 1)}


def vplan(seeds=(0,)):
    tasks = [{"task_id": t, "family": f, "template": f"{f}/{g}", "floorplan": fp} for t, f, g, fp, _ in VT]
    return F.make_plan("valuation", tasks, lambda t: ["FULL", "EMPTY", "BLANKED", f"FAMILY_REMOVED:{t['family']}"], seeds=seeds)


def vy(u):
    d = {t: dd for t, *_, dd in VT}[u["task_id"]]
    full, empty = YMAP[d]
    return {"FULL": full, "EMPTY": empty, "BLANKED": empty}.get(u["condition_label"], 0)


H_LABELS = ["FULL", "EMPTY", "NATIVE:r0", "NATIVE:r1", "RANDOM:r0:d0", "RANDOM:r0:d1", "RANDOM:r1:d0"]
HY = {"a": {"FULL": 1, "EMPTY": 0, "NATIVE:r0": 1, "NATIVE:r1": 0, "RANDOM:r0:d0": 1, "RANDOM:r0:d1": 0, "RANDOM:r1:d0": 0},
      "b": {"FULL": 1, "EMPTY": 0, "NATIVE:r0": 1, "NATIVE:r1": 1, "RANDOM:r0:d0": 0, "RANDOM:r0:d1": 0, "RANDOM:r1:d0": 1},
      "c": {"FULL": 0, "EMPTY": 0, "NATIVE:r0": 0, "NATIVE:r1": 0, "RANDOM:r0:d0": 1, "RANDOM:r0:d1": 1, "RANDOM:r1:d0": 0}}


def hplan():
    tasks = [{"task_id": t, "family": "heat_and_place", "template": f"heat_and_place/{t}", "floorplan": "fp0"} for t in HY]
    return F.make_plan("heldout", tasks, lambda t: H_LABELS)


class Stats(unittest.TestCase):
    def test_s01_cr1_known_answer(self):
        cfg = RA.AnalysisConfig(CFG)
        p = vplan()
        rows = F.rows(p, vy)
        c = RA.contrast(rows, "FULL-EMPTY:V", cfg)
        pr = c["primary"]
        var = 4 / 3 * (10 / 9) / 36
        q = RS.t_ppf(0.975, 3)
        ref = RS.cluster_robust_ci([(t, f"{f}/{g}", fp, d) for t, f, g, fp, d in VT])
        ok = (close(pr["estimate"], 1 / 3) and close(pr["se"], math.sqrt(var)) and pr["df"] == 3
              and close(pr["ci"][0], 1 / 3 - q * math.sqrt(var)) and close(ref["se"], pr["se"]) and close(ref["ci"][1], pr["ci"][1])
              and c["discordant_tasks"] == {"a_better": 3, "b_better": 1, "tied": 2} and c["tasks_complete"] == 6
              and c["templates"] == 4 and c["mcnemar_secondary"]["b"] == 3 and c["mcnemar_secondary"]["c"] == 1
              and close(c["completion_rates"]["FULL"]["estimate"], 5 / 6) and close(c["completion_rates"]["EMPTY"]["estimate"], 3 / 6))
        self.assertTrue(check("S01", "paired risk difference with CR1 over templates reproduces the hand-computed answer "
                                     "(Delta=1/3, Var=(4/3)(10/9)/36, t(3)) and equals the M5S reference estimator; completion "
                                     "rates, discordant tasks and the secondary McNemar counts are exact", ok,
                              {"primary": pr, "m5s": ref}))

    def test_s02_weights_estimators_and_seeds(self):
        cfg = RA.AnalysisConfig(CFG)
        rows = F.rows(vplan(), vy)
        ef = RA.contrast(rows, "FULL-EMPTY:V", cfg, weighting="equal-family", with_tests=False)["primary"]
        ex = RA.contrast(rows, "FULL-EMPTY:V", cfg, exclude_families=["pick_two_and_place"], with_tests=False)["primary"]
        tab = RA.Table(rows, "valuation")
        diffs, _ = RA.task_diffs(tab, "FULL", "EMPTY")
        k, w = RA.weights(diffs)
        cr2 = RA.cr(k, w, kind="CR2")
        st = RA.cr(k, w, strata=2)
        cr2_var = ((1 / 18) ** 2 / (2 / 3) + (1 / 9) ** 2 / (5 / 6) + (1 / 18) ** 2 / (5 / 6) + (1 / 9) ** 2 / (2 / 3))
        # two seeds: EMPTY for T1 succeeds on seed 1 only -> task mean 0.5 -> d(T1) = 0.5; tasks are still 6, not 12
        p2 = vplan(seeds=(0, 1))
        r2 = F.rows(p2, lambda u: 1 if (u["task_id"] == "T1" and u["condition_label"] == "EMPTY" and u["seed"] == 1) else vy(u))
        c2 = RA.contrast(r2, "FULL-EMPTY:V", cfg, with_tests=False)
        ok = (close(ef["estimate"], 2 / 9) and close(ex["estimate"], 0.5) and close(cr2["se"] ** 2, cr2_var)
              and close(st["se"] ** 2, 2 * (2 * (1 / 18) ** 2)) and st["df"] == 2 and len(st["flags"]) == 2
              and c2["tasks_complete"] == 6 and close(c2["primary"]["estimate"], (0.5 + 0 + 1 + 0 - 1 + 1) / 6))
        self.assertTrue(check("S02", "explicit weighting and alternative estimators: equal-family 2/9, family exclusion 1/2, "
                                     "CR2 and floorplan-stratified CR1 (df G-H=2, 2-cluster strata flagged) match hand values; "
                                     "repeated seeds are averaged within task (6 task observations, not 12)", ok,
                              {"equal_family": ef["estimate"], "cr2": cr2, "stratified": st}))

    def test_s03_nested_random_draws_and_replicates(self):
        cfg = RA.AnalysisConfig(CFG)
        p = hplan()
        rows = F.rows(p, lambda u: HY[u["task_id"]][u["condition_label"]])
        nr = RA.contrast(rows, "NATIVE-RANDOM_K:H", cfg, with_tests=False)
        nf = RA.contrast(rows, "NATIVE-FULL:H", cfg, with_tests=False)
        r0 = RA.contrast(rows, "NATIVE-RANDOM_K:H", cfg, replicates=[0], with_tests=False)["primary"]
        r1 = RA.contrast(rows, "NATIVE-RANDOM_K:H", cfg, replicates=[1], with_tests=False)["primary"]
        drop = F.rows(p, lambda u: HY[u["task_id"]][u["condition_label"]],
                      skip=lambda u: u["task_id"] == "a" and u["condition_label"] == "NATIVE:r1")
        strict = RA.contrast(RA.with_uncommitted(drop, [p]), "NATIVE-RANDOM_K:H", cfg, with_tests=False)
        avail = RA.contrast(RA.with_uncommitted(drop, [p]), "NATIVE-RANDOM_K:H",
                            RA.AnalysisConfig({**CFG, "replicate_completeness": "available"}), with_tests=False)
        ok = (close(nr["primary"]["estimate"], 0.25 / 3) and close(nf["primary"]["estimate"], -0.5 / 3)
              and nr["tasks_complete"] == 3 and nr["replicates"] == [0, 1] and nr["draws_per_replicate"] == {0: 2, 1: 1}
              and close(r0["estimate"], 0.5 / 3) and close(r1["estimate"], 0.0)
              and strict["tasks_complete"] == 2 and strict["tasks_dropped_incomplete"] == 1
              and avail["tasks_complete"] == 3 and close(avail["primary"]["estimate"], (0.5 + 0.5 - 0.5) / 3))
        self.assertTrue(check("S03", "RANDOM draws are averaged within their NATIVE replicate, replicates within task, and the "
                                     "task is the observation (3 tasks, not 21 rows): NATIVE-RANDOM_K = 0.25/3, NATIVE-FULL = "
                                     "-0.5/3, per replicate 0.5/3 and 0; strict completeness drops a task missing one "
                                     "replicate, the 'available' option keeps it", ok,
                              {"native_random": nr["primary"], "per_replicate": [r0, r1]}))

    def test_s04_h_dependence_structure(self):
        cfg = RA.AnalysisConfig(CFG)
        tasks = F.h_structure()
        p = F.make_plan("heldout", tasks, lambda t: ["FULL", "EMPTY"])
        rng = random.Random(5)
        tpl_eff = {t["template"]: rng.random() < 0.5 for t in tasks}
        rows = F.rows(p, lambda u: (1 if tpl_eff[u["template"]] else rng.randint(0, 1)) if u["condition_label"] == "FULL" else 0)
        c = RA.contrast(rows, "FULL-EMPTY:H", cfg, with_tests=False)
        tab = RA.Table(rows, "heldout")
        diffs, _ = RA.task_diffs(tab, "FULL", "EMPTY")
        k, w = RA.weights(diffs)
        st = RA.cr(k, w, strata=2)
        strata = {}
        for t in tasks:
            strata.setdefault(t["floorplan"], set()).add(t["template"])
        ok = (len(tasks) == 94 and c["templates"] == 39 and c["primary"]["df"] == 38 and st["df"] == 35
              and sorted(len(v) for v in strata.values()) == [2, 7, 7, 23]
              and any("fp3" in f and "1 df" in f for f in st["flags"]) and c["primary"]["design_effect"] is not None
              and sum(t["family"] == "pick_two_and_place" for t in tasks) == 2)
        self.assertTrue(check("S04", "on the H dependence structure (94 tasks, 39 templates, floorplans with 23/7/7/2 templates) "
                                     "the primary CR1 uses t(38); the fixed-strata sensitivity uses t(35) and flags the "
                                     "2-template floorplan (1 df); a design effect is reported", ok,
                              {"primary": c["primary"], "stratified": st}))

    def test_s05_missing_outcomes_and_bounds(self):
        cfg = RA.AnalysisConfig(CFG)
        tasks = [{"task_id": f"T{i}", "family": "heat_and_place", "template": f"heat_and_place/g{i}", "floorplan": "fp0"} for i in range(4)]
        p = F.make_plan("heldout", tasks, lambda t: ["FULL", "EMPTY"])
        y = {("T0", "FULL"): 1, ("T0", "EMPTY"): "infra", ("T1", "FULL"): 1, ("T1", "EMPTY"): 0,
             ("T2", "FULL"): 1, ("T2", "EMPTY"): 0, ("T3", "FULL"): 0, ("T3", "EMPTY"): 1}
        rows = F.rows(p, lambda u: y[(u["task_id"], u["condition_label"])],
                      skip=lambda u: u["task_id"] == "T1" and u["condition_label"] == "FULL")
        v = RA.validate(rows, [p], cfg)
        allr = RA.with_uncommitted(rows, [p])
        c = RA.contrast(allr, "FULL-EMPTY:H", cfg, with_tests=False)
        b = RA.bounds(allr, "heldout", "FULL", "EMPTY", cfg,
                      lambda r2: RA.contrast(r2, "FULL-EMPTY:H", cfg, with_tests=False)["primary"]["estimate"])
        miss = RA.missingness(allr, "heldout", cfg)
        cp0, cp5 = RA.clopper_pearson(0, 10), RA.clopper_pearson(5, 10)
        ok = (len(v["not_committed"]) == 1 and v["errors"] == [] and c["tasks_complete"] == 2
              and close(c["primary"]["estimate"], 0.0)                           # T2: +1, T3: -1
              and close(b["worst"], ((1 - 1) + (0 - 0) + (1 - 0) + (0 - 1)) / 4)  # T0 EMPTY->1; T1 FULL->0
              and close(b["best"], ((1 - 0) + (1 - 0) + (1 - 0) + (0 - 1)) / 4)
              and miss["EMPTY"]["counts"] == {"infrastructure": 1, "scientific_failure": 2, "success": 1}
              and miss["FULL"]["counts"].get("not_committed") == 1
              and close(cp0[1], 1 - 0.025 ** 0.1, 1e-6) and close(cp5[0], 0.187086, 1e-5) and close(cp5[1], 0.812914, 1e-5))
        self.assertTrue(check("S05", "missing outcomes: an uncommitted planned unit is reported and counted as missing (never "
                                     "silently dropped); complete-case uses pairwise-complete tasks only; worst/best bounds "
                                     "fill infrastructure AND uncommitted gaps exactly as hand-computed; Clopper-Pearson "
                                     "matches reference values", ok, {"bounds": b, "missing": miss}))

    def test_s06_multiplicity_hierarchy_equivalence(self):
        cfg = RA.AnalysisConfig(CFG)
        h = RA.holm({"Q2a": 0.01, "Q2b": 0.04, "Q1": 0.03}, 0.05)
        gate_fail = RA.hierarchy(cfg, {"G-H": 0.2, "Q2a": 0.001, "Q2b": 0.001, "Q1": 0.001})
        gate_ok = RA.hierarchy(cfg, {"G-H": 0.01, "Q2a": 0.01, "Q2b": 0.04, "Q1": 0.03})
        optb = RA.hierarchy(RA.AnalysisConfig({**CFG, "hierarchy": {"option": "B"}}), {"G-H": 0.01, "G-C": 0.3, "Q2a": 0.001})
        refused = []
        for eq in ({"enabled": True, "margin": 0.1, "justification": "x" * 50}, {"enabled": True, "margin": 0.1}):
            try:
                RA.AnalysisConfig({**CFG, "equivalence": eq})
                refused.append(False)
            except RA.AnalysisError:
                refused.append(True)
        c2 = {**CFG, "equivalence": {"enabled": True, "margin": 0.1, "justification": "fixture margin justification " * 3}}
        reg = {"approvals": [{"id": "TEST-FIXTURE", "area": "equivalence-margin", "approver": "fixture", "date": "2026-11-28",
                              "decision": RA._sha(c2)}]}                       # in-memory TEST FIXTURE, never written
        eqcfg = RA.AnalysisConfig(c2, reg)
        ok = (h["Q2a"]["reject"] and not h["Q1"]["reject"] and not h["Q2b"]["reject"] and close(h["Q2a"]["threshold"], 0.05 / 3)
              and close(h["Q1"]["adjusted_p"], 0.06) and not gate_fail["family_tested"]
              and not any(v["reject"] for v in gate_fail["holm"].values())
              and gate_ok["family_tested"] and gate_ok["status"].startswith("PROPOSED") and not optb["family_tested"]
              and all(refused) and eqcfg.equivalence["margin"] == 0.1)
        self.assertTrue(check("S06", "Holm reproduces the textbook example (reject only p=0.01; step-down stops at 0.03 > "
                                     "0.025); a failed gate blocks every confirmatory test; Option B adds G-C in fixed "
                                     "sequence; the hierarchy stays PROPOSED (descriptive) without a recorded approval; "
                                     "equivalence is refused without an approved, justified margin", ok,
                              {"holm": h, "option_b": optb["gates"]}))

    def test_s07_sign_flip_and_assumptions(self):
        cfg = RA.AnalysisConfig(CFG)
        diffs = [("t1", "g1", "fp", "f", 1.0), ("t2", "g2", "fp", "f", 2.0), ("t3", "g3", "fp", "f", 3.0)]
        sf = RA.sign_flip(diffs, [1 / 3] * 3, n_mc=100, seed=1, exact_max_clusters=16)
        p = vplan()
        rows = F.rows(p, vy)
        fixed = [{**r, "order_in_pair": 0 if r["condition_label"] == "FULL" else 1 + (r["order_in_pair"] % 3)} for r in rows]
        c = RA.contrast(fixed, "FULL-EMPTY:V", cfg)
        cr = RA.contrast(rows, "FULL-EMPTY:V", cfg)
        ok = (sf["method"] == "exact" and close(sf["p"], 0.25) and not c["sign_flip_assumptions"]["assumptions_supported"]
              and any("never varies" in f for f in c["sign_flip_assumptions"]["flags"])
              and any("smallest attainable" in f for f in cr["sign_flip_assumptions"]["flags"])
              and cr["sign_flip_assumptions"]["a_first"] + cr["sign_flip_assumptions"]["b_first"] == 6)
        self.assertTrue(check("S07", "studentised template sign-flip: exact p=2/8 for three positive cluster sums; its "
                                     "assumptions are checked, not assumed: a fixed condition order is flagged as breaking "
                                     "exchangeability by design, and too few non-zero clusters to reach alpha are flagged", ok,
                              {"exact": sf, "assumptions_fixed_order": c["sign_flip_assumptions"],
                               "assumptions_random_order": cr["sign_flip_assumptions"]}))

    def test_s08_validation_rejections(self):
        cfg = RA.AnalysisConfig(CFG)
        p = vplan()
        good = F.rows(p, vy)
        cases = {}
        cases["duplicate_unit"] = RA.validate(good + good[:1], [p], cfg)["errors"]
        cases["unit_not_in_plan"] = RA.validate(good + [{**good[0], "unit_id": "x:y"}], [p], cfg)["errors"]
        cases["plan_hash"] = RA.validate([{**good[0], "provenance": {**good[0]["provenance"], "plan_sha256": "0" * 64}}] + good[1:], [p], cfg)["errors"]
        cases["model_identity"] = RA.validate([{**good[0], "provenance": {**good[0]["provenance"], "model_identity_sha256": "0" * 64}}] + good[1:], [p], cfg)["errors"]
        cases["engine_identity_mixed"] = RA.validate(F.rows(p, vy, engine="1" * 64)[:3] + good[3:], [p], cfg)["errors"]
        cases["y_outcome_inconsistent"] = RA.validate([{**good[0], "outcome_class": "success", "y": 0}] + good[1:], [p], cfg)["errors"]
        p_other = F.make_plan("heldout", [{"task_id": "h1", "family": "heat_and_place", "template": "heat_and_place/h", "floorplan": "fp0"}],
                              lambda t: ["FULL", "EMPTY"], model={"kind": "other"})
        cases["inconsistent_model_across_plans"] = RA.validate(good + F.rows(p_other, lambda u: 1), [p, p_other], cfg)["errors"]
        reg = {"approvals": [{"id": "TEST-FIXTURE", "area": "analysis-config", "approver": "fixture", "date": "2026-11-28",
                              "decision": RA._sha({k: v for k, v in {**CFG, "status": "APPROVED", "designation": "experimental"}.items()})}]}
        ecfg = RA.AnalysisConfig({**CFG, "status": "APPROVED", "designation": "experimental"}, reg)
        cases["synthetic_in_scientific_mode"] = RA.validate(good, [p], ecfg, register=reg, lineage_errors=lambda pl: [])["errors"]
        cases["relabelled_rows_without_approvals"] = RA.validate(
            [{**r, "designation": "experimental", "banner": None, "provenance": {**r["provenance"], "state_designation": "experimental"}}
             for r in good], [{**p, "designation": "experimental"}], ecfg, register=reg, lineage_errors=lambda pl: ["ancestry: synthetic"])["errors"]
        try:
            RA.AnalysisConfig({**CFG, "status": "APPROVED", "designation": "experimental"})
            unapproved_cfg = False
        except RA.AnalysisError:
            unapproved_cfg = True
        with tempfile.TemporaryDirectory(dir=os.environ["RQ2_M7D_RUNTIME"]) as td:
            d = Path(td) / "eval-runs" / p["plan_id"]
            (d / "commits").mkdir(parents=True)
            (d / "units").mkdir()
            body = json.dumps({"unit_id": "u", "unit_key": "u-1"}).encode()
            (d / "units" / "u-1.json").write_bytes(body + b" ")
            (d / "commits" / "u-1.json").write_text(json.dumps({"result_sha256": hashlib.sha256(body).hexdigest()}))
            try:
                RA.load_committed(td, p)
                corrupted = False
            except RA.AnalysisError:
                corrupted = True
        clean = RA.validate(good, [p], cfg)["errors"]
        ok = all(v for v in cases.values()) and unapproved_cfg and corrupted and clean == []
        self.assertTrue(check("S08", "fail closed before any number: duplicate units, rows outside the plan, plan/model hash "
                                     "mismatches, mixed engine identities, inconsistent y/outcome, inconsistent model "
                                     "configurations across plans, synthetic provenance or broken ancestry in scientific "
                                     "mode, an unapproved scientific configuration and a corrupted committed result are "
                                     "refused; condition-specific state differences are NOT errors (clean set passes)", ok,
                              {k: v[:2] for k, v in cases.items()}))

    def test_s09_full_report_and_sensitivities(self):
        cfg = RA.AnalysisConfig({**CFG, "sensitivities": {"exclude_floorplans": ["fp3"]}})
        tasks = F.h_structure()
        hp = F.make_plan("heldout", tasks, lambda t: H_LABELS)
        rng = random.Random(9)
        hr = F.rows(hp, lambda u: rng.randint(0, 1) if u["condition_label"] != "EMPTY" else 0)
        vp = vplan()
        vr = F.rows(vp, vy)
        rep = RA.analyse(vr + hr, [vp, hp], cfg, q1_p=0.2)
        sens = rep["sensitivity"]["NATIVE-RANDOM_K:H"]
        fp = sens["exclude_floorplan:fp3"]
        ok = (rep["banner"] == RA.BANNER and rep["methodology_status"].startswith("PROPOSED")
              and rep["hierarchy"]["status"].startswith("PROPOSED") and isinstance(rep["equivalence"], str)
              and {"FULL-EMPTY:V", "FULL-BLANKED:V", "FULL-FAMILY_REMOVED:V", "FULL-EMPTY:H", "NATIVE-FULL:H",
                   "NATIVE-RANDOM_K:H", "RANDOM_K-FULL:H"} <= set(rep["contrasts"])
              and rep["per_family"]["NATIVE-RANDOM_K:H"]["pick_two_and_place"]["estimate"] is None
              and "pick_two_and_place" in fp["confounding_warning"]
              and {"floorplan_stratified_CR1", "CR2", "template_bootstrap_unstratified"} <= set(sens)
              and "policy-level" not in rep["contrasts"] and rep["policy_level"]["NATIVE-RANDOM_K:H"]["replicates"] == 2
              and "unseen floorplans" in rep["inference_scope"])
        (Path(os.environ["RQ2_M7D_OUT"]) / "example-analysis-report.json").write_text(
            json.dumps(rep, indent=1, default=str), encoding="utf-8", newline="\n")
        self.assertTrue(check("S09", "end-to-end report on synthetic V and H fixtures: every primary/secondary contrast, "
                                     "sensitivities (pick-two exclusion, equal-family, floorplan exclusion with a confounding "
                                     "warning naming the removed families, stratified CR1, CR2, bootstrap), per-family with "
                                     "held-out pick-two suppressed, per-replicate and a SEPARATE policy-level summary; "
                                     "labelled SYNTHETIC and PROPOSED; equivalence disabled", ok,
                              {"contrasts": sorted(rep["contrasts"]), "fp_warning": fp.get("confounding_warning")}))


if __name__ == "__main__":
    unittest.main()
