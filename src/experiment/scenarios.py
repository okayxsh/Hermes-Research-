"""M7E deadline scenarios: GPU-hours vs calendar time for 1-4 GPUs under daily access patterns. PROPOSED planning only.

Episode counts come from experiment.budget.episodes() (M5S design numbers, unchanged). Per scenario:
  t_ep        = seconds_per_episode x (1 + rho) / 3600        GPU-hours per episode on one worker (rho = retry/recovery)
  V, H        independent units, split over W workers (no perfect-scaling claim beyond "one request per server")
  streams     R sequential replicates, ceil(R / W) waves of one full stream each (episodes inside a stream never overlap)
  usable      access_hours_per_day x availability x efficiency  (worker-hours each worker gets per calendar day)
  calendar    worker-elapsed hours / usable x 24  +  human gaps (pilot, approvals, freeze/A9 review) in calendar hours
The deadline cutoff for experiments = final completion date minus the reserve for analysis, manuscript and co-author
review. "fits" never cuts a mandatory condition: if lambda=0.5 does not fit, the scenario says DOES NOT FIT.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from experiment import budget as B

ACCESS = {"8h/day": 8.0, "16h/day (overnight)": 16.0, "continuous": 24.0}


def scenario(pl: dict, *, gpus: int, access_h: float, availability: float, seconds: float, rho: float, R=3, D=1, s=1,
             efficiency=0.85, start: datetime, cutoff: datetime, gaps_h: dict, lambdas=(0.5, 1.0, 2.0)) -> dict:
    t_ep = seconds * (1 + rho) / 3600
    usable = access_h * availability * efficiency
    gap = sum(gaps_h.values())
    best = None
    rows = {}
    for lam in sorted(lambdas):
        ep = B.episodes(pl, lam=lam, R=R, D=D, s=s)
        v_h, h_h = ep["V"] * t_ep / gpus, ep["H"] * t_ep / gpus
        stream_h = ep["stream_length"] * t_ep
        waves = math.ceil(R / gpus)
        worker_elapsed = v_h + waves * stream_h + h_h
        cal_h = worker_elapsed / usable * 24 + gap
        finish = start + timedelta(hours=cal_h)
        fits = finish <= cutoff
        rows[str(lam)] = {"episodes_total": ep["total"], "gpu_hours": round(ep["total"] * t_ep, 1),
                          "worker_elapsed_hours": round(worker_elapsed, 1),
                          "critical_path_worker_hours": {"V": round(v_h, 1), "streams": round(waves * stream_h, 1),
                                                         "H": round(h_h, 1)},
                          "single_stream_calendar_days": round(stream_h / usable, 2),
                          "calendar_days": round(cal_h / 24, 2), "finish_utc": finish.strftime("%Y-%m-%d %H:%M"),
                          "fits": fits}
        if fits:
            best = lam
    return {"gpus": gpus, "access_hours_per_day": access_h, "availability": availability, "seconds_per_episode": seconds,
            "rho": rho, "chosen_lambda": best,
            "verdict": f"fits at lambda={best}" if best else "MINIMUM PROGRAM DOES NOT FIT", "by_lambda": rows}


def table(ws, *, start_utc="2026-12-05T08:00:00+00:00", final_utc="2026-12-19T23:59:00+00:00", reserve_hours=96.0,
          seconds=(150, 300, 600, 900), rhos=(0.05, 0.15), gpus=(1, 2, 3, 4), measured=None, R=3, D=1, s=1) -> dict:
    pl = B.pools(ws)
    start = datetime.fromisoformat(start_utc)
    final = datetime.fromisoformat(final_utc)
    cutoff = final - timedelta(hours=reserve_hours)
    gaps = {"m6_pilot_and_throughput_hours": 24.0, "approval_after_pilot_hours": 12.0,
            "review_after_valuation_hours": 12.0, "protocol_freeze_and_a9_hours": 12.0}
    secs = [("HYPOTHETICAL", x) for x in seconds] + ([("MEASURED", measured["t_plan"])] if measured else [])
    out = []
    for src, sec in secs:
        for rho in rhos:
            for g in gpus:
                for name, h in ACCESS.items():
                    for avail in (1.0, 0.5):
                        r = scenario(pl, gpus=g, access_h=h, availability=avail, seconds=sec, rho=rho, R=R, D=D, s=s,
                                     start=start, cutoff=cutoff, gaps_h=gaps)
                        out.append({"source": src, "access": name, **r})
    return {"schema": "rq2-deadline-scenarios-v1", "status": "PROPOSED — planning arithmetic, not an approval",
            "start_utc": start_utc, "final_completion_utc": final_utc,
            "experiment_cutoff_utc": cutoff.isoformat(), "reserve_hours_for_analysis_manuscript_review": reserve_hours,
            "human_gaps_hours": gaps, "R": R, "D": D, "s": s, "efficiency": 0.85,
            "throughput_source": "MEASURED + HYPOTHETICAL" if measured else "HYPOTHETICAL ONLY (no M6 measurement exists)",
            "availability_note": "availability 0.5 = the GPUs are usable only half of the access hours (partial access)",
            "scenarios": out}
