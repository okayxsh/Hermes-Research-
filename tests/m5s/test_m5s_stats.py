"""M5S tests: reference statistics on synthetic fixtures, and budget arithmetic reproduction (no real outcomes)."""
import math, os, random, unittest
from pathlib import Path

from analysis import rq2_stats as S
import budget_numbers as BN

WS = Path(os.environ["RQ2_WS"])
RESULTS = []


def check(tid, desc, ok, detail=None):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail})
    return ok


def synthetic(seed=7, n_templates=39, per=3, effect=0.15, strata=(23, 7, 7, 2)):
    """Synthetic paired binary outcomes with template-level random effects (fixture only)."""
    rng = random.Random(seed)
    rows, t = [], 0
    labels = [s for s, k in zip("ABCD", strata) for _ in range(k)]
    for c in range(n_templates):
        base = rng.random() * 0.8
        for j in range(per):
            t += 1
            ya = int(rng.random() < min(1, base + effect))
            yb = int(rng.random() < base)
            for cond, y in (("A", ya), ("B", yb)):
                rows.append({"task": f"t{t}", "template": f"c{c}", "stratum": labels[c], "condition": cond, "y": y})
    return rows


class Stats(unittest.TestCase):
    def test_t01_scoring_and_pairing(self):
        vio_over_success = S.score("protocol_violation_skill_mutation")
        rows = [{"task": "t1", "template": "a", "stratum": "s", "condition": "A", "y": 1},
                {"task": "t1", "template": "a", "stratum": "s", "condition": "B", "y": 0},
                {"task": "t2", "template": "a", "stratum": "s", "condition": "A", "y": None},   # infra -> missing
                {"task": "t2", "template": "a", "stratum": "s", "condition": "B", "y": 1},
                {"task": "t3", "template": "b", "stratum": "s", "condition": "A", "y": 1},
                {"task": "t3", "template": "b", "stratum": "s", "condition": "A", "y": 0},      # 2 seeds -> 0.5
                {"task": "t3", "template": "b", "stratum": "s", "condition": "B", "y": 0}]
        d = S.paired_diffs(rows, "A", "B")
        b = S.missing_bounds(rows, "A", "B")
        unknown = False
        try:
            S.score("made_up")
        except ValueError:
            unknown = True
        ok = (vio_over_success is None and S.score("model_transport_error") is None and S.score("env_success") == 1
              and S.score("agent_ended_incomplete") == 0 and [x[0] for x in d] == ["t1", "t3"]
              and abs(S.estimate(d) - 0.75) < 1e-12 and abs(b["worst"] - (1 + -1 + 0.5) / 3) < 1e-12
              and abs(b["best"] - (1 + 0 + 0.5) / 3) < 1e-12 and unknown)
        self.assertTrue(check("T01", "outcome scoring (violation/infra = missing, never success), seeds averaged within task, "
                                     "pairwise completeness and worst/best bounds", ok, {"diffs": d, "bounds": b}))

    def test_t02_intervals(self):
        rows = synthetic()
        d = S.paired_diffs(rows, "A", "B")
        cr = S.cluster_robust_ci(d)
        bs = S.cluster_bootstrap_ci(d, B=4000)
        bs_u = S.cluster_bootstrap_ci(d, B=4000, stratified=False)
        q = S.t_ppf(0.975, 10), S.t_ppf(0.975, 38)
        ok = (abs(q[0] - 2.228) < 0.002 and abs(q[1] - 2.024) < 0.002 and cr["clusters"] == 39 and cr["df"] == 38
              and cr["ci"][0] < cr["estimate"] < cr["ci"][1] and bs["degenerate_strata"] == ["D"] and bs["valid"] is False
              and bs_u["valid"] is True and bs_u["ci"][0] < bs_u["estimate"] < bs_u["ci"][1])
        self.assertTrue(check("T02", "template-cluster CR1/t(G-1) interval and bootstrap run; a stratum with 2 templates is "
                                     "flagged degenerate (stratified bootstrap invalid -> fallback)", ok,
                              {"t": q, "cr": cr, "bs_strat": {k: bs[k] for k in ("ci", "degenerate_strata")}, "bs": bs_u["ci"]}))

    def test_t03_coverage_simulation(self):
        hits = {"cr1_t": 0, "boot": 0}
        reps = 60
        for r in range(reps):
            d = S.paired_diffs(synthetic(seed=100 + r, effect=0.10), "A", "B")
            truth = 0.10 - 0.0                                           # effect on probability scale (approx; capped)
            cr = S.cluster_robust_ci(d)
            bs = S.cluster_bootstrap_ci(d, B=1000, stratified=False, seed=r)
            hits["cr1_t"] += cr["ci"][0] <= truth <= cr["ci"][1]
            hits["boot"] += bs["ci"][0] <= truth <= bs["ci"][1]
        ok = hits["cr1_t"] / reps >= 0.80 and hits["boot"] / reps >= 0.78
        self.assertTrue(check("T03", "synthetic-fixture coverage sanity check (60 replicates; not a validation of real data)",
                              ok, {k: v / reps for k, v in hits.items()}))

    def test_t04_exact_tests(self):
        pos = [(f"t{i}", f"c{i}", "s", 1.0) for i in range(5)]
        sf = S.sign_flip_test(pos, studentized=False)
        zero = S.sign_flip_test([(f"t{i}", f"c{i}", "s", 0.0) for i in range(5)])
        big = S.sign_flip_test([(f"t{i}", f"c{i}", "s", (1.0 if i % 3 else -1.0)) for i in range(30)], n_mc=5000)
        ok = (abs(sf["p"] - 2 / 32) < 1e-12 and sf["method"] == "exact" and zero["p"] == 1.0
              and big["method"] == "monte-carlo" and 0 < big["p"] <= 1
              and abs(S.exact_mcnemar(0, 6) - 0.03125) < 1e-12 and S.exact_mcnemar(3, 3) == 1.0)
        self.assertTrue(check("T04", "sign-flip exact enumeration (5 positive clusters: p = 2/32), Monte-Carlo path, exact "
                                     "McNemar (0 vs 6: p = 0.03125)", ok, {"sf": sf, "big": big}))

    def test_t05_random_k_null(self):
        N, k = 50, 20
        skills = [f"s{i}" for i in range(N)]
        units = {"heat": skills[:15], "cool": skills[15:18], "look": skills[18:22], "u1": skills[22:23]}
        exact = {u: S.wipeout_prob(N, k, len(m)) for u, m in units.items()}
        sim = S.random_k_null(skills, units, k, draws=20000, seed=3)
        mc_mean = sum(sim["wiped_counts"]) / len(sim["wiped_counts"])
        exp = S.expected_wipeouts(N, k, [len(m) for m in units.values()])
        se = math.sqrt(sum((x - mc_mean) ** 2 for x in sim["wiped_counts"]) / (len(sim["wiped_counts"]) - 1) / 20000)
        ok = (abs(exact["u1"] - k / N) < 1e-12 and abs(exact["cool"] - math.comb(47, 17) / math.comb(50, 20)) < 1e-15
              and abs(mc_mean - exp) < 4 * se + 1e-9 and S.wipeout_prob(N, k, 21) == 0.0
              and S.upper_tail_p(3, sim["wiped_counts"]) < 0.05)
        self.assertTrue(check("T05", "closed-form unit wipe-out probabilities and expected counts agree with the conditional "
                                     "randomization simulation; ratios/value sums use the simulation", ok,
                              {"exact": exact, "expected": exp, "mc_mean": mc_mean}))

    def test_t06_budget(self):
        r = BN.compute()
        h = r["headline_lambda_1"]
        a = r["program_S_addons_by_cluster_cut"]["cut_0.90"]
        ok = (r["pools"]["nV"] == 134 and r["pools"]["nH"] == 94 and r["pools"]["families_in_H"] == 6
              and r["pools"]["H_families"]["pick_two_and_place"] == 2
              and r["program_M"]["1.0"]["V_stage"] == 536 and r["program_M"]["1.0"]["H_stage"] == 752
              and h["N_M"] == 1558 and h["N_M_formula_constant"] == 1288
              and a["unit_loo_within_family"] == 771 and a["archived_set_on_V"] == 804 and a["cross_family_unit_check"] == 132
              and a["second_random_draw_on_H"] == 282 and h["N_S_cut090"] == 3547 and h["N_S_formula_constant"] == 3277
              and r["individual_skill_loo_within_family"]["episodes"] == 1137)
        self.assertTrue(check("T06", "episode counts reproduce from the pool and cluster files: N_M = 1288 + 270*lambda, "
                                     "N_S = 3277 + 270*lambda (0.90 cut); individual-skill LOO = 1137", ok,
                              {"headline": h, "addons_090": a}))


if __name__ == "__main__":
    unittest.main()
