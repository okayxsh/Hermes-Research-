"""M7D archival-effectiveness analysis: coverage, exact vs simulated RANDOM-k nulls, family values, Q1 (pure; no Hermes).
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE."""
import json, os, random, unittest

import m7d_fixtures as F
from analysis import archival as AR
from analysis import rq2_analysis as RA
from analysis import rq2_stats as RS

RESULTS = []
CFG = RA.AnalysisConfig({"schema": "rq2-analysis-config-v1", "status": "PROPOSED", "designation": "synthetic-validation"})
FAMS = {"fa": [f"a{i}" for i in range(3)], "fb": [f"b{i}" for i in range(15)], "fc": [f"c{i}" for i in range(32)]}
LIB = sorted(s for m in FAMS.values() for s in m)                     # N = 50


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def state(archived, protected=(), cond="NATIVE", sid="s"):
    el = sorted(set(LIB) - set(protected))
    return {"state_id": sid, "condition": cond, "available": sorted(set(LIB) - set(archived)), "archived": sorted(archived),
            "archived_count": len(archived), "eligible": el, "protected": sorted(protected)}


class Archival(unittest.TestCase):
    def test_a01_coverage(self):
        m = state(["a0", "a1", "a2", "b0"])
        cov = AR.coverage(m, FAMS)
        m2 = state(["a0", "a1"])
        ok = (cov["fa"]["completely_lost"] and not cov["fb"]["completely_lost"] and cov["fb"]["available"] == 14
              and not AR.coverage(m2, FAMS)["fa"]["completely_lost"] and AR.coverage(m2, FAMS)["fa"]["surviving_possible_substitutes"] == 1
              and AR.counts(m) == {"state_id": "s", "condition": "NATIVE", "available": 46, "archived": 4, "eligible": 50, "protected": 0})
        self.assertTrue(check("A01", "a group counts as completely lost only when EVERY member is unavailable; a family with one "
                                     "surviving member is not lost (survivors reported as possible substitutes, not as "
                                     "demonstrated applicability); available/archived/eligible/protected counts", ok, cov))

    def test_a02_exact_vs_simulation(self):
        m = state(list(LIB[:20]))
        ex = AR.exact_expectations(m, FAMS)
        sim = AR.simulate_random_k(m, FAMS, draws=20000, seed=3)
        emp = sum(1 for c in sim["wiped_counts"] if c) / 20000
        prot = state(list(LIB[3:23]), protected=["a0"])
        p_prot = AR.wipe_probability(len(prot["eligible"]), 20, FAMS["fa"], set(prot["eligible"]))
        mean_sim = sum(sim["wiped_counts"]) / 20000
        ok = (abs(ex["p_wiped"]["fa"] - 0.0582) < 5e-4 and ex["p_wiped"]["fb"] < 1e-8 and ex["p_wiped"]["fc"] == 0.0
              and abs(mean_sim - ex["expected_wiped_groups"]) < 0.01 and p_prot == 0.0
              and ex["method"].startswith("exact") and sim["method"].startswith("simulation") and abs(emp - ex["p_wiped"]["fa"]) < 0.01)
        self.assertTrue(check("A02", "exact hypergeometric quantities (P(wipe) = C(N-m,k-m)/C(N,k): 0.058 for 3 of 50 at k=20; "
                                     "6.9e-9 for 15; 0 when a member is protected) are separated from simulated ones; the "
                                     "simulation agrees with the exact expectation", ok,
                              {"exact": ex["p_wiped"], "simulated_mean": mean_sim}))

    def test_a03_family_values_and_q1(self):
        tasks = []
        for f in ("look_at_object", "pick_and_place", "heat_and_place"):
            for g in range(4):
                tasks.append({"task_id": f"v-{f}-{g}", "family": f, "template": f"{f}/g{g}", "floorplan": "fp0"})
        vp = F.make_plan("valuation", tasks, lambda t: ["FULL", "EMPTY", "BLANKED", f"FAMILY_REMOVED:{t['family']}"])
        # look_at_object: removing it hurts on every task (clearly valuable); pick_and_place: no effect; heat: mixed
        val = {"look_at_object": [1, 1, 1, 1], "pick_and_place": [0, 0, 0, 0], "heat_and_place": [1, 0, 0, 0]}
        vr = F.rows(vp, lambda u: 1 if u["condition_label"] == "FULL" else
                    (0 if val[u["family"]][int(u["task_id"][-1])] else 1) if u["condition_label"].startswith("FAMILY_REMOVED") else 0)
        fams = {"look_at_object": [f"l{i}" for i in range(4)], "pick_and_place": [f"p{i}" for i in range(11)],
                "heat_and_place": [f"h{i}" for i in range(15)]}
        lib = sorted(s for m in fams.values() for s in m)
        values = AR.family_values(vr, sorted(fams), CFG, B=300, seed=4)

        def nat(arch, r):
            return {"state_id": f"n{r}", "condition": "NATIVE", "available": sorted(set(lib) - set(arch)), "archived": sorted(arch),
                    "archived_count": len(arch), "eligible": lib, "protected": []}
        natives = {0: nat(fams["look_at_object"] + ["p0"], 0), 1: nat(fams["look_at_object"] + ["h1", "h2"], 1),
                   2: nat([], 2)}
        q = AR.q1_test(natives, fams, values, draws=4000, seed=5)
        rep = AR.report(full=nat([], 9) | {"condition": "FULL"}, natives={0: natives[0], 1: natives[1]}, randoms={}, groups=fams,
                        family_groups=fams, values=values, records={}, family_of={}, draws=500, seed=6)
        txt = json.dumps(rep)
        ok = (values["look_at_object"]["estimate"] == 1.0 and values["pick_and_place"]["estimate"] == 0.0
              and abs(values["heat_and_place"]["estimate"] - 0.25) < 1e-12 and len(values["heat_and_place"]["draws"]) == 300
              and q["valuable_families"] == ["look_at_object"]
              and q["T"] == 2 and q["p"] < 0.01 and q["degenerate_replicates_excluded"] == [2]
            and q["valuable_families"] == sorted(f for f, v in values.items() if v["lower95"] is not None and v["lower95"] > 0)
            and q["value_uncertainty_propagation"]["bootstrap_draws"] > 0
            and rep["coverage_loss_errors"]["r0"] == q["valuable_families"] and "value_at_risk" not in txt
            and "importance" not in txt.replace("no individual archived skill is labelled important", ""))
        self.assertTrue(check("A03", "independently measured family values v_f = Delta_V_f(FULL - FAMILY_REMOVED) with template "
                                     "CIs and bootstrap draws; Q1 conditional randomisation uses the SAME value rule for T and "
                                     "its null (T=2 wiped valuable families, p<0.01), excludes the degenerate k=0 replicate, "
                                     "propagates value uncertainty as a p-value distribution; no value-at-risk sum and no "
                                     "per-skill importance appear anywhere", ok,
                              {"values": {f: {k: v[k] for k in ("estimate", "lower95", "tasks")} for f, v in values.items()},
                               "q1": {k: q[k] for k in ("T", "p", "valuable_families", "degenerate_replicates_excluded",
                                                        "value_uncertainty_propagation")}}))

    def test_a04_streams_descriptive(self):
        rec = {"archived": ["a0", "a1"], "provenance": {
            "demand_by_family": {"fa": 3, "fb": 1}, "native_view_events_by_skill": {"a0": 2, "b3": 5},
            "passes": [{"t": "2026-01-08", "archived": [], "reactivated": []},
                       {"t": "2026-01-15", "archived": ["a0"], "reactivated": []},
                       {"t": "2026-01-22", "archived": ["a1"], "reactivated": ["a0"]}]}}
        fam_of = {s: f for f, m in FAMS.items() for s in m}
        d = AR.demand_vs_activity(rec, fam_of)
        t = AR.trajectory(rec)
        ok = (d == {"fa": {"demand_events": 3, "observed_view_events": 2}, "fb": {"demand_events": 1, "observed_view_events": 5}}
              and [x["cumulative"] for x in t["timeline"]] == [0, 1, 2] and t["timeline"][2]["reactivated"] == 1
              and t["final_archived"] == 2)
        self.assertTrue(check("A04", "stream diagnostics are descriptive and kept apart from final-state comparisons: demand vs "
                                     "observed native view activity per family, and the archival trajectory from curator "
                                     "passes (cumulative archived, reactivations)", ok, {"demand_vs_activity": d, "trajectory": t}))


if __name__ == "__main__":
    unittest.main()
