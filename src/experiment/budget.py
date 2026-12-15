"""RQ2 M7D resource and deadline planner (PROPOSED rules from protocol/RQ2_EXPERIMENT_BUDGET.md §5; nothing approved).

Episode counts (re-derived from the pools, as in M5S budget_numbers):
  V stage   4 * n_V * s                       (FULL, EMPTY, BLANKED, own FAMILY_REMOVED)
  streams   R * lambda * T                    (R replicates, each SEQUENTIAL: lambda*T episodes one after another)
  H stage   (2 + R(1+D)) * n_H * s            (FULL, EMPTY, NATIVE x R, RANDOM x R*D)
  S add-ons (priority order) archived-set value on V R(1+D_V) n_V s; D=2 on H R n_H s; cluster LOO sum_f U_f n_V,f s;
            cross-family 4 U s.
Throughput is either MEASURED (pilot G4/G6 wall seconds; t_plan = upper-80% bootstrap bound of the mean x 1.25, rho =
observed infrastructure rate) or HYPOTHETICAL (labelled; never mixed with measured values). Elapsed time is computed
from the reserved GPU windows that are actually recorded (never from GPUs that merely look idle), with the
critical path: V stage (parallel across workers) -> streams (each replicate sequential; replicates in parallel on
distinct workers) -> H stage (parallel), plus human-review gaps. No perfect scaling is assumed: each worker serves
one request at a time and a per-worker efficiency factor applies. M is never cut; add-ons are deferred in reverse
priority by the predeclared rule; if M itself does not fit before the deadline, the planner says so.
"""
from __future__ import annotations

import json, math, random
from datetime import datetime, timezone
from pathlib import Path

T_DAYS = 90
ADDONS = ("archived_set_value_V", "second_random_draw_H", "cluster_loo", "cross_family_check")


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def pools(ws: Path) -> dict:
    p = json.loads((Path(ws) / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]
    dr = json.loads((Path(ws) / "results/m5p/design-review-numbers.json").read_text(encoding="utf-8"))["clusters"]
    return {"n_V": p["skill_value"]["n"], "n_H": p["held_out"]["n"], "V_families": p["skill_value"]["families"],
            "units_per_family": dr["cut_0.90"]["units_per_family"], "U": dr["cut_0.90"]["units"]}


def episodes(pl: dict, *, lam: float, R: int, D: int, s: int, addons=()) -> dict:
    nV, nH = pl["n_V"], pl["n_H"]
    out = {"V": 4 * nV * s, "streams": R * lam * T_DAYS, "stream_length": lam * T_DAYS, "H": (2 + R * (1 + D)) * nH * s}
    add = {"archived_set_value_V": R * (1 + D) * nV * s, "second_random_draw_H": R * nH * s,
           "cluster_loo": sum(pl["units_per_family"][f] * pl["V_families"][f] for f in pl["V_families"]) * s,
           "cross_family_check": 4 * pl["U"] * s}
    out["addons"] = {a: add[a] for a in addons}
    out["total"] = out["V"] + out["streams"] + out["H"] + sum(out["addons"].values())
    return out


def measured_throughput(wall_seconds: list, infra_rate: float, *, B=4000, seed=20261128) -> dict:
    """t_plan = upper 80% bootstrap bound of the mean episode time x 1.25 (budget §5.1). Needs >= 5 measurements."""
    if len(wall_seconds) < 5:
        return {"source": "insufficient-measurements", "n": len(wall_seconds)}
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(wall_seconds) for _ in wall_seconds) / len(wall_seconds) for _ in range(B))
    up80 = means[int(0.8 * B)]
    return {"source": "measured", "n": len(wall_seconds), "mean": sum(wall_seconds) / len(wall_seconds),
            "upper80": up80, "t_plan": up80 * 1.25, "rho": infra_rate}


def hypothetical_throughput(seconds: float, rho: float = 0.05) -> dict:
    return {"source": "HYPOTHETICAL", "t_plan": float(seconds), "rho": rho,
            "note": "assumed, not measured: replace with G4/G6 measurements before any approval"}


def reserved_hours(reservations: list, start: datetime, end: datetime) -> dict:
    """Recorded reservations only: [{gpu_uuid, start_utc, end_utc, efficiency}] -> per-GPU usable hours in [start, end]."""
    per = {}
    for r in reservations:
        a, b = max(_dt(r["start_utc"]), start), min(_dt(r["end_utc"]), end)
        if b > a:
            per.setdefault(r["gpu_uuid"], 0.0)
            per[r["gpu_uuid"]] += (b - a).total_seconds() / 3600 * float(r.get("efficiency", 0.85))
    return per


def schedule(ep: dict, tp: dict, gpus: dict, *, review_gap_hours: float, concurrent: bool) -> dict:
    """Stage-level list schedule on the reserved GPUs (hours of usable time each). Returns elapsed hours by stage."""
    t = tp["t_plan"] * (1 + tp["rho"]) / 3600                 # GPU-hours per episode incl. retry overhead
    W = len(gpus)
    if W == 0:
        return {"feasible": False, "reason": "no recorded GPU reservation"}
    cap = sorted(gpus.values(), reverse=True)
    v = (ep["V"] + ep["addons"].get("archived_set_value_V", 0) + ep["addons"].get("cluster_loo", 0)
         + ep["addons"].get("cross_family_check", 0)) * t
    stream_len = ep["stream_length"] * t                     # one replicate, strictly sequential
    R = round(ep["streams"] / ep["stream_length"]) if ep["stream_length"] else 0
    h = (ep["H"] + ep["addons"].get("second_random_draw_H", 0)) * t
    waves = math.ceil(R / W) if R else 0
    stream_elapsed = waves * stream_len
    if concurrent and W > R:                                  # spare workers run V while streams run
        spare = W - R
        v_elapsed = v / spare
        first = max(v_elapsed, stream_elapsed)
    else:
        v_elapsed = v / W
        first = v_elapsed + review_gap_hours + stream_elapsed
    h_elapsed = h / W
    elapsed = first + review_gap_hours + h_elapsed + review_gap_hours
    gpu_hours = v + R * stream_len + h
    return {"workers": W, "gpu_hours": gpu_hours, "elapsed_hours": elapsed,
            "critical_path_hours": {"V": v_elapsed, "streams": stream_elapsed, "H": h_elapsed,
                                    "review_gaps": review_gap_hours * (2 if concurrent and W > R else 3)},
            "stream_waves": waves, "single_stream_hours": stream_len, "capacity_hours": sum(cap),
            "fits_capacity": gpu_hours <= 0.7 * sum(cap)}


def plan(ws, *, now_utc: str, deadline_utc: str, analysis_reserve_hours: float, reservations: list, throughput: dict,
         R=3, D=1, s=1, lambdas=(0.5, 1.0, 2.0), review_gap_hours=12.0, concurrent=False, program="minimum") -> dict:
    pl = pools(ws)
    now, deadline = _dt(now_utc), _dt(deadline_utc)
    cutoff = datetime.fromtimestamp(deadline.timestamp() - analysis_reserve_hours * 3600, timezone.utc)
    gpus = reserved_hours(reservations, now, cutoff)
    H_res = sum(gpus.values())
    t = throughput["t_plan"] * (1 + throughput["rho"]) / 3600
    window_h = max(0.0, (cutoff - now).total_seconds() / 3600)
    out = {"schema": "rq2-budget-plan-v1", "throughput": throughput, "now_utc": now_utc, "deadline_utc": deadline_utc,
           "analysis_cutoff_utc": cutoff.isoformat(), "hours_until_cutoff": window_h, "reserved_gpu_hours": H_res,
           "reservations_by_gpu": gpus, "program": program, "R": R, "D": D, "s": s,
           "status": "PROPOSED — no experiment size is approved by this calculation", "lambda_rule": {}}
    chosen = None
    for lam in sorted(lambdas):
        ep = episodes(pl, lam=lam, R=R, D=D, s=s)
        sch = schedule(ep, throughput, gpus, review_gap_hours=review_gap_hours, concurrent=concurrent)
        fits = ep["total"] * t <= 0.7 * H_res and sch.get("elapsed_hours", math.inf) <= window_h
        out["lambda_rule"][str(lam)] = {"episodes": ep, "schedule": sch, "fits": fits}
        if fits:
            chosen = lam
    out["chosen_lambda"] = chosen
    if chosen is None:
        out["verdict"] = ("MINIMUM PROGRAM DOES NOT FIT: even lambda=0.5 exceeds 0.7 x reserved GPU-hours or the time "
                          "before the analysis cutoff. Re-scope with the researcher (fewer replicates is a design change "
                          "that needs approval); nothing was cut automatically.")
        return out
    out["verdict"] = f"minimum program fits at lambda={chosen}"
    if program == "stronger":
        included = []
        for a in ADDONS:                                       # predeclared priority order (budget §5.4)
            ep = episodes(pl, lam=chosen, R=R, D=D, s=s, addons=tuple(included + [a]))
            sch = schedule(ep, throughput, gpus, review_gap_hours=review_gap_hours, concurrent=concurrent)
            if ep["total"] * t <= 0.7 * H_res and sch["elapsed_hours"] <= window_h:
                included.append(a)
        out["addons_included"] = included
        out["addons_deferred"] = [a for a in ADDONS if a not in included]
        out["final"] = {"episodes": episodes(pl, lam=chosen, R=R, D=D, s=s, addons=tuple(included)),
                        "schedule": schedule(episodes(pl, lam=chosen, R=R, D=D, s=s, addons=tuple(included)), throughput,
                                             gpus, review_gap_hours=review_gap_hours, concurrent=concurrent)}
    return out
