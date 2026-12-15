#!/usr/bin/env python3
"""RQ2 program-tier calculator (stdlib only; read-only). Copies the formulas of src/experiment/budget.py
(episodes, measured_throughput, schedule); it does not import the project. All numbers are PROPOSED planning aids.

  select : python3 tools/tier_select.py select --pilot-dir results/pilot/<run_id> --gpus W --start 2026-12-14T08:00:00+00:00 --uplift U
           (or --wall-seconds 310,420,...  instead of --pilot-dir). The uplift for EMPTY/RANDOM held-out arms has no default:
           it is an author decision (rules draft O1). The tier is chosen once, by throughput and GPU access only, never by results.
  table  : python3 tools/tier_select.py table --lead-hours 42     (latest RQ1-finish matrix, markdown)
Tiers: A (R=3, lam=1, V 4 arms) | R1 (lam=0.5) | R2 (R1, V=FULL+EMPTY; needs config support, UNVERIFIED) | R3 (R2, R=2) | P (partial study:
V=FULL+EMPTY + streams R=2 lam=0.5, no held-out, no confirmatory test).
"""
import argparse, glob, json, math, os, random
from datetime import datetime, timedelta, timezone

NV, NH, T = 134, 94, 90
GAP, EFF = 12.0, 0.85          # review gap hours per stage boundary (budget.plan default) and reservation efficiency
TIERS = {   # name: (V arms, R, lam, includes_H)
    "A": (4, 3, 1.0, True), "R1": (4, 3, 0.5, True), "R2": (2, 3, 0.5, True), "R3": (2, 2, 0.5, True), "P": (2, 2, 0.5, False)}


def episodes(arms, R, lam, with_h, D=1):
    return {"V": arms * NV, "SL": lam * T, "R": R, "S": R * lam * T, "H": (2 + R * (1 + D)) * NH if with_h else 0}


def usable_hours(e, sec, W, conc, rho=0.05):
    t = sec * (1 + rho) / 3600
    v, sl, h = e["V"] * t, e["SL"] * t, e["H"] * t
    se = math.ceil(e["R"] / W) * sl
    if conc and W > e["R"]:
        first, gaps = max(v / (W - e["R"]), se), 1
    else:
        first, gaps = v / W + GAP + se, 2
    el = first + (GAP + h / W + GAP if e["H"] else GAP)
    return v + e["R"] * sl + h, el


def elapsed_days(e, sec, W, daily_hours=24.0, rho=0.05):
    best = min(usable_hours(e, sec, W, c, rho)[1] for c in (False, True))
    return best / EFF * (24.0 / daily_hours) / 24.0


def t_plan(per_task_means, seed=20261128, B=4000):
    """budget.measured_throughput: upper-80% bootstrap bound of the mean x 1.25 (needs >= 5 values)."""
    if len(per_task_means) < 5:
        raise SystemExit(f"need at least 5 per-task means, got {len(per_task_means)}")
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(per_task_means) for _ in per_task_means) / len(per_task_means) for _ in range(B))
    return means[int(0.8 * B)] * 1.25


def load_walls(pilot_dir):
    rows = []
    for f in glob.glob(os.path.join(pilot_dir, "G[46]", "**", "*nonhashed-realtime.json"), recursive=True):
        d = json.load(open(f, encoding="utf-8"))
        if isinstance(d.get("wall_seconds"), (int, float)):
            rows.append((d.get("env_task_id") or d.get("task_id") or d.get("episode_id") or os.path.basename(f), float(d["wall_seconds"])))
    return rows


def cmd_select(a):
    if a.wall_seconds:
        rows = [(f"x{i}", float(x)) for i, x in enumerate(a.wall_seconds.split(","))]
    else:
        rows = load_walls(a.pilot_dir)
    if not rows:
        raise SystemExit("no wall_seconds found under G4/G6; pass --wall-seconds or check the pilot directory")
    by = {}
    for k, s in rows:
        by.setdefault(k, []).append(s)
    means = [sum(v) / len(v) for v in by.values()]
    note = f"{len(rows)} timings grouped into {len(by)} keys (expect 18 timings and 6 per-task keys; verify the grouping key)"
    tp = t_plan(means) * a.uplift
    start = datetime.fromisoformat(a.start)
    end = datetime.fromisoformat(a.end)
    avail_days = (end - start).total_seconds() / 86400
    print(f"{note}\nt_plan = {tp:.0f} s (per-task means x bootstrap x1.25) after uplift {a.uplift}; GPUs {a.gpus}; daily hours {a.daily_hours}; "
          f"window {avail_days:.2f} d from {start:%d %b %H:%M} to {end:%d %b %H:%M}")
    chosen, out = None, []
    for name, (arms, R, lam, wh) in TIERS.items():
        if name == "P":
            continue
        d = elapsed_days(episodes(arms, R, lam, wh), tp, a.gpus, a.daily_hours, a.rho)
        fits = d <= avail_days
        out.append({"tier": name, "elapsed_days": round(d, 2), "fits": fits})
        print(f"  {name:<3} episodes {episodes(arms, R, lam, wh)['V'] + episodes(arms, R, lam, wh)['S'] + episodes(arms, R, lam, wh)['H']:>5.0f}  elapsed {d:5.2f} d  {'FITS' if fits else 'does not fit'}")
        if fits and chosen is None:
            chosen = name
    d = elapsed_days(episodes(*[TIERS['P'][i] for i in (0, 1, 2, 3)]), tp, a.gpus, a.daily_hours, a.rho)
    print(f"  P   (partial study, no held-out)       elapsed {d:5.2f} d  {'fits' if d <= avail_days else 'does not fit'}")
    print("CHOSEN TIER:", chosen or ("none of A/R1/R2/R3: " + ("partial study P" if d <= avail_days else "no tier fits: design-only or later submission (author decision)")))
    print("Record the inputs and this output; do not re-run to change the tier after any outcome is seen.")
    if a.json:
        json.dump({"t_plan": tp, "gpus": a.gpus, "tiers": out, "chosen": chosen, "inputs": {"uplift": a.uplift, "start": a.start, "end": a.end}}, open(a.json, "w"), indent=1)


def cmd_table(a):
    final = datetime(2026, 12, 16, tzinfo=timezone.utc)
    lead = timedelta(hours=a.lead_hours)
    print(f"Latest RQ1 finish X (UTC, continuous access, eff {EFF}); execution must end 16 Dec 00:00; lead time after X = {a.lead_hours:.0f} h (setup + M6 + decisions)")
    print("| min/ep | GPUs | " + " | ".join(TIERS) + " |")
    print("|---|---|" + "---|" * len(TIERS))
    for mins in (3, 5, 8, 12):
        for W in (1, 2, 4):
            cells = []
            for name, (arms, R, lam, wh) in TIERS.items():
                d = elapsed_days(episodes(arms, R, lam, wh), mins * 60, W)
                x = final - timedelta(days=d) - lead
                cells.append(f"{x:%d %b %H:%M}")
            print(f"| {mins} | {W} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("select")
    s.add_argument("--pilot-dir")
    s.add_argument("--wall-seconds")
    s.add_argument("--gpus", type=int, required=True)
    s.add_argument("--start", required=True)
    s.add_argument("--end", default="2026-12-16T00:00:00+00:00")
    s.add_argument("--uplift", type=float, required=True)
    s.add_argument("--daily-hours", type=float, default=24.0)
    s.add_argument("--rho", type=float, default=0.05)
    s.add_argument("--json")
    s.set_defaults(fn=cmd_select)
    t = sp.add_parser("table")
    t.add_argument("--lead-hours", type=float, default=42.0)
    t.set_defaults(fn=cmd_table)
    a = ap.parse_args()
    a.fn(a)
