"""M5S experiment-budget arithmetic (design arithmetic only: no outcomes, no measured runtime).
Recomputes the M5Q program counts from the PROPOSED pools (results/m5a/task-pool-analysis.json) and the text-only
cluster tables (results/m5p/design-review-numbers.json). Runtimes are HYPOTHETICAL scenarios, never measurements.
Usage: python -E scripts/m5s/budget_numbers.py <out.json>     (refuses to overwrite)"""
import json, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
FAMS = ("look_at_object", "pick_and_place", "clean_and_place", "cool_and_place", "heat_and_place", "pick_two_and_place")
HYPOTHETICAL_SECONDS = (150, 300, 600, 900)
T_DAYS = 90


def inputs():
    pools = json.loads((WS / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]
    dr = json.loads((WS / "results/m5p/design-review-numbers.json").read_text(encoding="utf-8"))
    return pools["skill_value"]["families"], pools["held_out"]["families"], dr["clusters"]


def program_m(nV, nH, *, R=3, D=1, s=1, lam=1.0, T=T_DAYS):
    v = s * 4 * nV                       # FULL, EMPTY, BLANKED, FAMILY-REMOVED (own family) on every V task
    streams = R * lam * T
    h = s * (2 + R * (1 + D)) * nH       # FULL, EMPTY, NATIVE(r), RANDOM(r,d) on every H task
    return {"V_stage": v, "streams": streams, "H_stage": h, "total": v + streams + h,
            "formula": "s*[4*nV + (2+R(1+D))*nH] + R*lambda*T"}


def program_s_addons(nV, nH, Vf, units_f, *, R=3, D_V=1, D_H_extra=1, s=1, U=None):
    unit_loo = s * sum(units_f[f] * Vf[f] for f in FAMS)
    set_V = s * R * (1 + D_V) * nV
    cross = s * 4 * (U if U is not None else sum(units_f.values()))
    extra_draw_H = s * R * D_H_extra * nH
    return {"unit_loo_within_family": unit_loo, "archived_set_on_V": set_V, "cross_family_unit_check": cross,
            "second_random_draw_on_H": extra_draw_H, "total_addons": unit_loo + set_V + cross + extra_draw_H}


def compute():
    Vf, Hf, cl = inputs()
    nV, nH = sum(Vf.values()), sum(Hf.values())
    out = {"schema": "rq2-m5s-budget-numbers-v1", "data_class": "design arithmetic (no outcomes; runtimes hypothetical)",
           "pools": {"V_families": Vf, "H_families": Hf, "nV": nV, "nH": nH, "families_in_H": len(Hf)}}
    m = {lam: program_m(nV, nH, lam=lam) for lam in (0.5, 1.0, 2.0)}
    units = {cut: cl[cut]["units_per_family"] for cut in ("title_only", "cut_0.95", "cut_0.90", "cut_0.85")}
    skills_f = cl["cut_0.90"]["skills_per_family"]
    addons = {cut: program_s_addons(nV, nH, Vf, u) for cut, u in units.items()}
    indiv = sum(skills_f[f] * Vf[f] for f in FAMS)
    out["program_M"] = {str(k): v for k, v in m.items()}
    out["program_S_addons_by_cluster_cut"] = addons
    out["individual_skill_loo_within_family"] = {"episodes": indiv, "formula": "sum_f skills_f * |V_f|", "skills_per_family": skills_f}
    m1 = m[1.0]["total"]
    s1 = m1 + addons["cut_0.90"]["total_addons"]
    out["headline_lambda_1"] = {"N_M": m1, "N_S_cut090": s1,
                                "N_M_formula_constant": m1 - 270, "N_S_formula_constant": s1 - 270}
    out["hypothetical_gpu_hours"] = {
        str(sec): {"M": round(m1 * sec / 3600, 1), "S": round(s1 * sec / 3600, 1),
                   "M_serial_days_at_100pct_utilisation": round(m1 * sec / 86400, 1),
                   "S_serial_days_at_100pct_utilisation": round(s1 * sec / 86400, 1)}
        for sec in HYPOTHETICAL_SECONDS}
    out["notes"] = ["Runtimes are scenarios, NOT measurements; G6 measures Hermes-native episode time.",
                    "GPU-hours = N * mean_seconds * (1 + infrastructure re-run fraction) / 3600 (re-run fraction 0 here).",
                    "Elapsed wall-clock >= GPU-hours on one serial GPU (OLLAMA_NUM_PARALLEL=1) plus gaps, reviews and "
                    "CPU-side environment time; no parallel speed-up is assumed before it is measured."]
    return out


if __name__ == "__main__":
    p = Path(sys.argv[1]).resolve()
    p.relative_to(WS)
    if p.exists():
        sys.exit(f"REFUSING: {p} exists")
    res = compute()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(res["headline_lambda_1"]))
