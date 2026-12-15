"""RQ2 M7D archival-effectiveness analysis (Q1 and descriptive state diagnostics). PROPOSED methodology, NOT FROZEN.

Inputs are M7A state manifests (FULL, NATIVE(r), RANDOM-k(r, d)), corpus family membership, optional text-cluster
units, M7B terminal stream records, and V-stage rows (for family values). Rules enforced here:
  * a group (family or cluster) is COMPLETELY LOST only when every member is unavailable;
  * coverage loss is reported as coverage, never as demonstrated functional loss; family membership is not proof of
    applicability;
  * marginal values are never summed into a "total value at risk"; no individual archived skill is labelled important;
  * exact hypergeometric quantities (per-group wipe-out probability, expected wiped counts) are separated from
    quantities that need simulation (ratios, value-classified error counts, joint events);
  * final-state comparisons (terminal libraries) are reported separately from trajectory/policy descriptions.
Q1 test (conditional randomisation, SAP §4): T = number of NATIVE coverage-loss errors summed over replicates; null =
independent uniform k(r)-subsets of the same eligible set. The value classification used for T and for every null draw
is the SAME (fixed: lower 95% bound of v_f > 0). Value uncertainty is propagated as a sensitivity: for each bootstrap
draw b of the family values the classification S_b is recomputed and applied to BOTH T and its null; the distribution of
the resulting p-values is reported. (Mixing a fixed-rule T with a draw-rule null would make the test invalid.)
"""
from __future__ import annotations

import math, random
from collections import defaultdict

from analysis import rq2_analysis as RA
from analysis import rq2_stats as RS


def counts(m: dict) -> dict:
    return {"state_id": m["state_id"], "condition": m["condition"], "available": len(m["available"]),
            "archived": m["archived_count"], "eligible": len(m["eligible"]), "protected": len(m["protected"])}


def coverage(m: dict, groups: dict) -> dict:
    """groups: name -> member slugs. A group is lost only if NO member is available."""
    avail = set(m["available"])
    out = {}
    for g, mem in sorted(groups.items()):
        live = sorted(set(mem) & avail)
        out[g] = {"members": len(mem), "available": len(live), "completely_lost": not live,
                  "surviving_possible_substitutes": len(live)}
    return out


def wipe_probability(N: int, k: int, members: list, eligible: set) -> float:
    """Exact P(all members archived) under uniform k-of-N archival of the eligible set; a non-eligible (protected)
    member can never be archived, so the group cannot be wiped."""
    if any(s not in eligible for s in members):
        return 0.0
    return RS.wipeout_prob(N, k, len(members))


def exact_expectations(native: dict, groups: dict) -> dict:
    el = set(native["eligible"])
    N, k = len(el), native["archived_count"]
    per = {g: wipe_probability(N, k, mem, el) for g, mem in sorted(groups.items())}
    return {"N": N, "k": k, "p_wiped": per, "expected_wiped_groups": sum(per.values()), "method": "exact hypergeometric"}


def simulate_random_k(native: dict, groups: dict, *, draws: int, seed: int, valuable=None) -> dict:
    """Monte Carlo null for quantities WITHOUT a closed form: distribution of wiped counts, the wiped fraction and (if
    a valuable set is given) value-classified error counts."""
    el = sorted(native["eligible"])
    k = native["archived_count"]
    rng = random.Random(seed)
    wiped, frac, err = [], [], []
    for _ in range(draws):
        arch = set(rng.sample(el, k))
        w = [g for g, mem in groups.items() if set(mem) <= arch]   # non-eligible members are never archived
        wiped.append(len(w))
        frac.append(len(w) / len(groups) if groups else 0.0)
        if valuable is not None:
            err.append(sum(1 for g in w if g in valuable))
    return {"draws": draws, "seed": seed, "wiped_counts": wiped, "wiped_fraction_mean": sum(frac) / draws,
            "errors": err or None, "method": "simulation (no closed form for ratios / value-classified counts)"}


def family_values(v_rows: list, families: list, cfg, *, B: int, seed: int) -> dict:
    """v_f = Delta_{V_f}(FULL - FAMILY_REMOVED(f)) with a template-cluster CI and B template-bootstrap draws (for
    uncertainty propagation). Independently measured on V; never derived from archival or stream activity."""
    tab = RA.Table([r for r in v_rows if r.get("plan_kind") == "valuation"], "valuation")
    diffs, dropped = RA.task_diffs(tab, "FULL", "FAMILY_REMOVED")
    out = {}
    for f in families:
        fd = [x for x in diffs if x[3] == f]
        if not fd:
            out[f] = {"estimate": None, "ci": None, "lower95": None, "draws": None, "tasks": 0}
            continue
        res = RA.cr(fd, [1 / len(fd)] * len(fd), alpha=0.05)
        cl = defaultdict(list)
        for x in fd:
            cl[x[1]].append(x[4])
        cs = list(cl.values())
        rng = random.Random(f"{seed}|{f}")
        draws = []
        for _ in range(B):
            pick = [cs[rng.randrange(len(cs))] for _ in cs]
            draws.append(sum(map(sum, pick)) / sum(map(len, pick)))
        out[f] = {**{k: res.get(k) for k in ("estimate", "ci", "se", "df", "clusters", "tasks")},
                  "lower95": res["ci"][0] if res.get("ci") else None, "draws": draws}
    return out


def _errors(state_avail: set, groups: dict, valuable: set) -> int:
    return sum(1 for g, mem in groups.items() if g in valuable and not (set(mem) & state_avail))


def q1_test(natives: dict, groups: dict, values: dict, *, draws: int, seed: int) -> dict:
    """natives: replicate -> NATIVE manifest. Degenerate replicates (k = 0 or k = N) are reported and excluded."""
    use = {r: m for r, m in sorted(natives.items()) if 0 < m["archived_count"] < len(m["eligible"])}
    degenerate = sorted(set(natives) - set(use))
    fixed = {f for f, v in values.items() if v.get("lower95") is not None and v["lower95"] > 0}

    def run(valuable, rng):
        T = sum(_errors(set(m["available"]), groups, valuable) for m in use.values())
        null = []
        for _ in range(draws):
            tot = 0
            for m in use.values():
                el = sorted(m["eligible"])
                arch = set(rng.sample(el, m["archived_count"]))
                library = set(m["available"]) | set(m["archived"])      # = the FULL library of this replicate
                tot += _errors(library - arch, groups, valuable)
            null.append(tot)
        return T, null, RS.upper_tail_p(T, null)
    T, null, p = run(fixed, random.Random(seed))
    prop = []
    nb = min(len(v["draws"]) for v in values.values() if v.get("draws")) if any(v.get("draws") for v in values.values()) else 0
    for b in range(min(nb, 200)):
        valuable = {f for f, v in values.items() if v.get("draws") and v["draws"][b] > 0}
        prop.append(run(valuable, random.Random(f"{seed}|{b}"))[2])
    prop.sort()
    return {"statistic": "T = coverage-loss errors summed over replicates (family wiped AND valuable)",
            "valuable_rule_primary": "lower 95% bound of v_f > 0 (same rule for T and its null)",
            "valuable_families": sorted(fixed), "T": T, "p": p, "null_draws": draws, "replicates_used": sorted(use),
            "degenerate_replicates_excluded": degenerate, "conditional_on": "k(r) and the eligible set of each replicate",
            "value_uncertainty_propagation": {"bootstrap_draws": len(prop), "p_median": prop[len(prop) // 2] if prop else None,
                                              "p_5th": prop[int(0.05 * len(prop))] if prop else None,
                                              "p_95th": prop[min(len(prop) - 1, int(0.95 * len(prop)))] if prop else None}}


def demand_vs_activity(record: dict, family_of: dict) -> dict:
    """Stream demand per family vs observed native skill-view activity per family (descriptive; usefulness is NOT
    measured in streams)."""
    p = record["provenance"]
    act = defaultdict(int)
    for s, n in (p.get("native_view_events_by_skill") or {}).items():
        act[family_of.get(s, "unknown")] += n
    fams = sorted(set(p.get("demand_by_family") or {}) | set(act))
    return {f: {"demand_events": (p.get("demand_by_family") or {}).get(f, 0), "observed_view_events": act.get(f, 0)}
            for f in fams}


def trajectory(record: dict) -> dict:
    """Archival timeline from the curator passes (descriptive trajectory; NOT a final-state comparison)."""
    passes = record["provenance"].get("passes") or []
    cum, line = 0, []
    for ps in passes:
        cum += len(ps.get("archived") or [])
        line.append({"t": ps.get("t"), "archived_this_pass": len(ps.get("archived") or []), "cumulative": cum,
                     "reactivated": len(ps.get("reactivated") or [])})
    return {"passes": len(passes), "timeline": line, "final_archived": len(record.get("archived") or [])}


def report(*, full: dict, natives: dict, randoms: dict, groups: dict, family_groups: dict, values: dict | None,
           records: dict, family_of: dict, draws: int, seed: int) -> dict:
    """natives: r -> manifest; randoms: (r, d) -> manifest; groups: name -> members (families and/or clusters)."""
    out = {"schema": "rq2-archival-report-v1", "final_state": {}, "trajectory": {}, "notes": [
        "coverage loss is not demonstrated functional loss; family membership is not proof of applicability",
        "marginal values are not summed into a total value at risk; no individual archived skill is labelled important"]}
    for r, m in sorted(natives.items()):
        rnd = {d: mm for (rr, d), mm in randoms.items() if rr == r}
        fam_cov = coverage(m, family_groups)
        out["final_state"][f"r{r}"] = {
            "native": counts(m), "full": counts(full),
            "family_coverage": fam_cov, "group_coverage": coverage(m, groups),
            "families_completely_lost": sorted(f for f, v in fam_cov.items() if v["completely_lost"]),
            "random_k": {f"d{d}": {"counts": counts(mm),
                                   "families_completely_lost": sorted(f for f, v in coverage(mm, family_groups).items() if v["completely_lost"])}
                         for d, mm in sorted(rnd.items())},
            "exact_random_k_expectation": exact_expectations(m, family_groups),
            "simulated_random_k": {k: v for k, v in simulate_random_k(m, family_groups, draws=draws, seed=seed).items()
                                   if k != "wiped_counts"},
            "retention_native_vs_random": {
                "native_families_retained": sum(not v["completely_lost"] for v in fam_cov.values()),
                "random_draws_families_retained": [sum(not v["completely_lost"] for v in coverage(mm, family_groups).values())
                                                   for _, mm in sorted(rnd.items())],
                "expected_retained_under_random_k": len(family_groups) - exact_expectations(m, family_groups)["expected_wiped_groups"]}}
    for r, rec in sorted(records.items()):
        out["trajectory"][r] = {**trajectory(rec), "demand_vs_activity": demand_vs_activity(rec, family_of)}
    if values is not None:
        out["family_values"] = {f: {k: v.get(k) for k in ("estimate", "ci", "lower95", "tasks", "clusters")} for f, v in values.items()}
        out["q1"] = q1_test(natives, family_groups, values, draws=draws, seed=seed)
        out["coverage_loss_errors"] = {f"r{r}": sorted(f for f in out["q1"]["valuable_families"]
                                                       if out["final_state"][f"r{r}"]["family_coverage"][f]["completely_lost"])
                                       for r in natives}
    return out
