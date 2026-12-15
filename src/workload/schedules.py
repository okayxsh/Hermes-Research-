"""RQ2 M3 — seeded synthetic workload schedules for native-vs-reference parity (pure, deterministic).

A schedule is a dict:
  seed, kind, stale_days, archive_days,
  skills: [{name, role}]   role in {managed, unmanaged, pinned, cron}
  timeline: [[t_seconds, op, name_or_null], ...] sorted; op in {view, use, patch, restore_archived, pass}
Ordering at equal timestamps: events before 'restore_archived' before 'pass' (fixed, documented).
Events targeting a skill that is not in the live tree at that moment are DROPPED by both executors
(each decides from its own state). Times are whole seconds after the virtual epoch.
"""
from __future__ import annotations

import random

DAY = 86_400
SKILLS = [f"fx-{i:02d}" for i in range(8)]
CRON_SKILL = "fx-07"
OP_ORDER = {"view": 0, "use": 0, "patch": 0, "restore_archived": 1, "pass": 2}


def _sorted(tl):
    return sorted(tl, key=lambda e: (e[0], OP_ORDER[e[1]], e[2] or ""))


def _roles(rng):
    roles = {}
    for n in SKILLS:
        if n == CRON_SKILL:
            roles[n] = "cron"
        else:
            r = rng.random()
            roles[n] = "managed" if r < 0.70 else ("pinned" if r < 0.85 else "unmanaged")
    return roles


def make_schedule(seed: int, stale_days: int = 14, archive_days: int = 30) -> dict:
    rng = random.Random(seed)
    kind = ["all_idle", "all_busy", "boundary", "random", "random", "random", "random", "random"][seed % 8]
    S, A = stale_days * DAY, archive_days * DAY
    roles = _roles(rng)
    tl = []
    if kind == "all_idle":
        roles = {n: ("cron" if n == CRON_SKILL else "managed") for n in SKILLS}
        for t in (S - 1, S, A - 1, A, A + 5 * DAY):
            tl.append([t, "pass", None])
    elif kind == "all_busy":
        roles = {n: ("cron" if n == CRON_SKILL else "managed") for n in SKILLS}
        for n in SKILLS:
            t = rng.randint(0, DAY)
            while t < 120 * DAY:
                tl.append([t, rng.choice(["view", "use", "patch"]), n])
                t += rng.randint(DAY, 5 * DAY)
        for k in range(1, 5):
            tl.append([k * 25 * DAY + rng.randint(0, DAY), "pass", None])
    elif kind == "boundary":
        # Staggered single activities; passes land exactly at, 1s before and 1s after S and A for chosen skills.
        last = {}
        for i, n in enumerate(SKILLS):
            if roles[n] in ("managed",) and i % 3 != 2:
                t = (i + 1) * 3 * DAY + rng.randint(0, 3600)
                tl.append([t, rng.choice(["view", "use", "patch"]), n])
                last[n] = t
        targets = sorted(last.items(), key=lambda kv: kv[1])[:2] or [("epoch", 0)]
        for _, t0 in targets:
            for d in (S - 1, S, S + 1, A - 1, A, A + 1):
                tl.append([t0 + d, "pass", None])
        for d in (S - 1, S, A - 1, A):                       # never-used skills anchored on created (epoch)
            tl.append([d, "pass", None])
    else:  # random mixed frequencies, long gaps, optional restore
        horizon = rng.randint(60, 150) * DAY
        for n in SKILLS:
            rate = rng.choice(["none", "rare", "rare", "frequent"])
            if rate == "none":
                continue
            k = rng.randint(1, 3) if rate == "rare" else rng.randint(6, 18)
            for _ in range(k):
                tl.append([rng.randint(0, horizon), rng.choice(["view", "view", "use", "patch"]), n])
        passes = sorted(rng.sample(range(DAY, horizon + 40 * DAY), 4))
        for p in passes:
            tl.append([p, "pass", None])
        if rng.random() < 0.5:
            tl.append([passes[1] + rng.randint(1, DAY), "restore_archived", None])
    return {"seed": seed, "kind": kind, "stale_days": stale_days, "archive_days": archive_days,
            "skills": [{"name": n, "role": roles[n]} for n in SKILLS], "timeline": _sorted(tl)}
